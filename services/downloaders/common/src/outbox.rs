use chrono::Utc;
use rusqlite::{params, Connection};
use std::sync::{Arc, Mutex};
use uuid::Uuid;

pub struct Outbox {
    conn: Arc<Mutex<Connection>>,
}
impl Outbox {
    pub fn new(conn: Arc<Mutex<Connection>>) -> Self {
        Self { conn }
    }
    // ---- Webhook outbox ----------------------------------------------------

    /// Persist a terminal webhook event that could not be delivered live so it
    /// can be redelivered later. Errors are logged, never silently dropped.
    pub fn insert_pending_webhook(
        &self,
        url: &str,
        event_type: &str,
        payload: &str,
        job_id: &str,
    ) -> bool {
        let Ok(conn) = crate::database::lock(&self.conn) else {
            tracing::error!("Webhook outbox lock unavailable");
            return false;
        };
        if let Err(e) = conn.execute(
            "INSERT INTO pending_webhooks (id, url, event_type, payload, job_id, created_at, attempts)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, 0)",
            params![
                Uuid::new_v4().to_string(),
                url,
                event_type,
                payload,
                job_id,
                Utc::now().to_rfc3339(),
            ],
        ) {
            tracing::error!("Failed to persist pending webhook for job {}: {}", job_id, e);
            return false;
        }
        true
    }

    pub fn get_pending_webhooks(&self) -> Vec<PendingWebhook> {
        let Ok(conn) = crate::database::lock(&self.conn) else {
            tracing::error!("Webhook outbox lock unavailable");
            return Vec::new();
        };
        let mut stmt = match conn.prepare(
            "SELECT id, event_type, payload, job_id, attempts
             FROM pending_webhooks ORDER BY created_at ASC",
        ) {
            Ok(s) => s,
            Err(e) => {
                tracing::error!("Failed to prepare pending_webhooks query: {}", e);
                return Vec::new();
            }
        };

        let rows = match stmt.query_map([], |row| {
            Ok(PendingWebhook {
                id: row.get(0)?,
                event_type: row.get(1)?,
                payload: row.get(2)?,
                job_id: row.get(3)?,
                attempts: row.get(4)?,
            })
        }) {
            Ok(rows) => rows,
            Err(e) => {
                tracing::error!("Failed to query pending_webhooks: {}", e);
                return Vec::new();
            }
        };
        rows.filter_map(|row| {
            row.map_err(|error| tracing::error!("Invalid webhook record: {error}"))
                .ok()
        })
        .collect()
    }

    pub fn delete_pending_webhook(&self, id: &str) {
        let Ok(conn) = crate::database::lock(&self.conn) else {
            tracing::error!("Webhook outbox lock unavailable");
            return;
        };
        if let Err(e) = conn.execute("DELETE FROM pending_webhooks WHERE id = ?1", params![id]) {
            tracing::error!("Failed to delete pending webhook {}: {}", id, e);
        }
    }

    pub fn increment_webhook_attempts(&self, id: &str) {
        let Ok(conn) = crate::database::lock(&self.conn) else {
            tracing::error!("Webhook outbox lock unavailable");
            return;
        };
        if let Err(e) = conn.execute(
            "UPDATE pending_webhooks SET attempts = attempts + 1 WHERE id = ?1",
            params![id],
        ) {
            tracing::error!(
                "Failed to increment attempts for pending webhook {}: {}",
                id,
                e
            );
        }
    }
}

/// A persisted, not-yet-delivered terminal webhook event.
#[derive(Debug, Clone)]
pub struct PendingWebhook {
    pub id: String,
    pub event_type: String,
    pub payload: String,
    pub job_id: String,
    pub attempts: i64,
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn retry_survives_client_recreation_until_acknowledged() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch("CREATE TABLE pending_webhooks(id TEXT, url TEXT, event_type TEXT, payload TEXT, job_id TEXT, created_at TEXT, attempts INTEGER);").unwrap();
        let db = Arc::new(Mutex::new(conn));
        Outbox::new(db.clone()).insert_pending_webhook(
            "https://example.invalid",
            "complete",
            "{}",
            "job",
        );
        let outbox = Outbox::new(db);
        let id = outbox.get_pending_webhooks().remove(0).id;
        outbox.increment_webhook_attempts(&id);
        assert_eq!(outbox.get_pending_webhooks()[0].attempts, 1);
        outbox.delete_pending_webhook(&id);
        assert!(outbox.get_pending_webhooks().is_empty());
    }
}
