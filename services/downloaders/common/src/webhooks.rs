use crate::{
    auth::ServiceAuth,
    config::{env_or, env_parse},
    outbox::Outbox,
};
use chrono::{DateTime, Utc};
use serde::Serialize;
use std::sync::{Arc, Mutex};

use std::time::Duration;
use tracing::{error, info, warn};
use uuid::Uuid;

/// Cap on redelivery attempts before we stop actively retrying an outbox entry.
/// The row is kept (never silently dropped) and logged so it can be inspected.
const MAX_OUTBOX_ATTEMPTS: i64 = 24;

#[derive(Debug, Serialize)]
pub struct ArchiveSource {
    pub title: String,
    pub size: u64,
}

#[derive(Debug, Serialize)]
pub struct WebhookPayload {
    /// Job UUID — sent as "id" for backend compatibility
    pub id: Uuid,
    /// Terminal status: "completed" or "failed"
    pub status: &'static str,
    pub name: String,
    pub category: Option<String>,
    pub destination: Option<String>,
    pub path: Option<String>,
    pub error: Option<String>,
    /// On failure: whether the fault was infrastructure/local IO (disk full,
    /// write error, bad mount) rather than the release itself. The backend
    /// uses this to decide whether to blacklist the release — a retriable
    /// infra fault must NOT poison the release pool. Always false on success.
    pub retriable: bool,
    pub timestamp: DateTime<Utc>,
    /// Basenames of the files that ended up in the destination directory
    /// after extraction. The importer uses this as a whitelist so a stale
    /// rclone listing that leaks in files from neighbouring directories
    /// cannot cause a cross-release import.
    #[serde(default)]
    pub files: Vec<String>,
    /// Present only when the NZB identifies the sole output of one archive.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub archive: Option<ArchiveSource>,
}

#[derive(Debug, Clone, Copy)]
pub enum WebhookEvent {
    JobCompleted,
    JobFailed,
}

impl WebhookEvent {
    pub fn status_str(self) -> &'static str {
        match self {
            WebhookEvent::JobCompleted => "completed",
            WebhookEvent::JobFailed => "failed",
        }
    }
}

pub struct WebhookClient {
    http_client: reqwest::Client,
    config: WebhookConfig,
    db: Outbox,
    auth: ServiceAuth,
}

impl WebhookClient {
    pub fn start(
        config: WebhookConfig,
        conn: Arc<Mutex<rusqlite::Connection>>,
        auth: &ServiceAuth,
    ) -> Result<Arc<Self>, reqwest::Error> {
        let client = Arc::new(Self::new(config, Outbox::new(conn), auth.clone())?);
        tokio::spawn(client.clone().redelivery_loop());
        Ok(client)
    }

    async fn redelivery_loop(self: Arc<Self>) {
        loop {
            self.redeliver_pending().await;
            tokio::time::sleep(Duration::from_secs(60)).await;
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn send_terminal(
        &self,
        event: WebhookEvent,
        job_id: Uuid,
        name: &str,
        category: &Option<String>,
        destination: &Option<String>,
        path: Option<String>,
        files: Vec<String>,
        error: Option<String>,
    ) -> bool {
        self.send(&WebhookPayload {
            id: job_id,
            status: event.status_str(),
            name: name.to_string(),
            category: category.clone(),
            destination: destination.clone(),
            path,
            error,
            retriable: false,
            timestamp: Utc::now(),
            files,
            archive: None,
        })
        .await
    }

    fn new(config: WebhookConfig, db: Outbox, auth: ServiceAuth) -> Result<Self, reqwest::Error> {
        let http_client = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(config.timeout_secs))
            .build()?;

        Ok(Self {
            http_client,
            config,
            db,
            auth,
        })
    }

    /// Perform a single POST of an already-serialized JSON body. Returns true on
    /// a 2xx response, false on any transport error or non-success status.
    async fn post_once(&self, body: &str, job_id: &str) -> bool {
        let (header, signature) = self.auth.sign_webhook(body.as_bytes());
        let req = self
            .http_client
            .post(&self.config.url)
            .header(header, signature)
            .header(reqwest::header::CONTENT_TYPE, "application/json")
            .body(body.to_string());
        match req.send().await {
            Ok(response) => {
                if response.status().is_success() {
                    true
                } else {
                    warn!("Webhook returned {} for job {}", response.status(), job_id);
                    false
                }
            }
            Err(e) => {
                warn!(
                    "Webhook request failed for job {}: {}",
                    job_id,
                    e.without_url()
                );
                false
            }
        }
    }

    /// Send a terminal webhook notification. Retries with exponential backoff;
    /// if all live attempts fail the event is persisted to the outbox so it can
    /// be redelivered after backend downtime rather than being lost.
    /// Reports whether the receiver or the durable retry queue accepted it.
    pub async fn send(&self, payload: &WebhookPayload) -> bool {
        // Standalone downloaders and tests may intentionally have no receiver.
        // Never block a download slot or fill the retry outbox with empty URLs.
        if self.config.url.is_empty() {
            return false;
        }
        let body = match serde_json::to_string(payload) {
            Ok(b) => b,
            Err(e) => {
                error!(
                    "Failed to serialize webhook payload for job {}: {}",
                    payload.id, e
                );
                return false;
            }
        };
        let job_id = payload.id.to_string();

        for attempt in 0..=self.config.max_retries {
            if self.post_once(&body, &job_id).await {
                info!("Webhook sent successfully for job {}", job_id);
                return true;
            }
            if attempt < self.config.max_retries {
                let delay = Duration::from_secs(1 << attempt.min(6)); // 1s, 2s, 4s
                tokio::time::sleep(delay).await;
            }
        }

        error!(
            "Webhook exhausted all retries for job {}. Persisting to outbox",
            job_id
        );
        self.db
            .insert_pending_webhook(&self.config.url, payload.status, &body, &job_id)
    }

    /// Attempt to redeliver every persisted webhook event. On success the entry
    /// is removed; on failure its attempt counter is bumped and it is retried on
    /// the next cycle. Entries past the attempt cap are kept and logged.
    pub async fn redeliver_pending(&self) {
        // Old databases may contain destinations supplied by individual jobs.
        // Never consult a stored destination, even after a receiver change.
        if self.config.url.is_empty() {
            return;
        }
        let pending = self.db.get_pending_webhooks();
        if pending.is_empty() {
            return;
        }
        info!(
            "Redelivering {} pending webhook(s) from outbox",
            pending.len()
        );

        for pw in pending {
            if pw.attempts >= MAX_OUTBOX_ATTEMPTS {
                warn!(
                    "Pending webhook {} for job {} exceeded {} attempts; keeping for inspection",
                    pw.id, pw.job_id, MAX_OUTBOX_ATTEMPTS
                );
                continue;
            }
            if self.post_once(&pw.payload, &pw.job_id).await {
                self.db.delete_pending_webhook(&pw.id);
                info!(
                    "Redelivered pending webhook {} ({}) for job {}",
                    pw.id, pw.event_type, pw.job_id
                );
            } else {
                self.db.increment_webhook_attempts(&pw.id);
                warn!(
                    "Redelivery failed for pending webhook {} (job {}); attempts now {}",
                    pw.id,
                    pw.job_id,
                    pw.attempts + 1
                );
            }
        }
    }
}

#[derive(Debug, Clone)]
pub struct WebhookConfig {
    pub url: String,
    pub timeout_secs: u64,
    pub max_retries: u32,
}

impl WebhookConfig {
    pub fn new(url: String) -> Self {
        Self {
            url,
            timeout_secs: 10,
            max_retries: 3,
        }
    }

    pub fn from_env() -> Result<Self, String> {
        let mut config = Self::new(env_or("WEBHOOK_URL", ""));
        config.timeout_secs = env_parse("WEBHOOK_TIMEOUT_SECS", config.timeout_secs)?;
        config.max_retries = env_parse("WEBHOOK_MAX_RETRIES", config.max_retries)?;
        Ok(config)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{http::StatusCode, routing::post, Router};
    use std::{
        path::Path,
        sync::{Arc, Mutex},
    };

    #[tokio::test]
    async fn stored_targets_and_redirects_never_select_a_callback_receiver() {
        let conn = Arc::new(Mutex::new(
            crate::database::open(Path::new(":memory:")).unwrap(),
        ));
        let db = Outbox::new(conn.clone());
        let addr = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", addr.local_addr().unwrap());
        let (sent, mut seen) = tokio::sync::mpsc::unbounded_channel();
        let app = Router::new()
            .route(
                "/receiver",
                post({
                    let sent = sent.clone();
                    move |headers: axum::http::HeaderMap, body: String| async move {
                        assert!(headers.get("X-Webhook-Secret").is_none());
                        assert!(headers.contains_key("X-Streamarr-Signature"));
                        assert_eq!(body, "{}");
                        sent.send("configured").unwrap();
                        (StatusCode::TEMPORARY_REDIRECT, [("location", "/old")])
                    }
                }),
            )
            .route(
                "/old",
                post(move || async move {
                    sent.send("old").unwrap();
                    StatusCode::NO_CONTENT
                }),
            );
        let server = tokio::spawn(async move { axum::serve(addr, app).await.unwrap() });
        let config = WebhookConfig {
            url: format!("{base}/receiver"),
            timeout_secs: 2,
            max_retries: 0,
        };
        db.insert_pending_webhook(&format!("{base}/old"), "completed", "{}", "job");
        let auth = ServiceAuth::new("torrent", "fixture").unwrap();
        let client = WebhookClient::new(config, Outbox::new(conn), auth).unwrap();
        client.redeliver_pending().await;
        assert_eq!(seen.try_recv().unwrap(), "configured");
        assert!(seen.try_recv().is_err());
        assert_eq!(db.get_pending_webhooks()[0].attempts, 1);
        server.abort();
    }
}
