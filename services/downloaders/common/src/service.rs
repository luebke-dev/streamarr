//! Shared downloader state. Workers, job handlers and status reports all use
//! the same queue, pause state and network policy for this service.
use crate::{
    auth::ServiceAuth,
    control::{DownloadControl, RatePolicy},
    queue::{PriorityQueue, Slot, SlotState},
    status,
    vpn::{Network, Resources},
};
use axum::{routing::MethodRouter, Json, Router};
use rusqlite::Connection;
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};

pub struct Downloader<R = ()> {
    pub queue: Arc<PriorityQueue>,
    pub control: Arc<DownloadControl>,
    pub network: Network<R>,
    auth: ServiceAuth,
}

impl<R: Resources> Downloader<R> {
    /// Call after the service has created its jobs table.
    pub async fn open(
        db: &Arc<Mutex<Connection>>,
        auth: &ServiceAuth,
        policy: RatePolicy,
    ) -> Result<Arc<Self>, Box<dyn std::error::Error>> {
        Ok(Arc::new(Self {
            queue: Arc::new(PriorityQueue::new()),
            control: Arc::new(DownloadControl::open(db.clone(), policy)?),
            network: Network::open(db.clone(), auth).await?,
            auth: auth.clone(),
        }))
    }

    /// Combine the global pause with the slot's own scheduling decision.
    /// A revoked slot must release its resources even during a global pause.
    pub async fn wait_while(&self, slot: &Slot, previous: SlotState) -> SlotState {
        loop {
            let paused = self.control.is_paused();
            let local = slot.state();
            let effective = match local {
                SlotState::Running if paused => SlotState::Preempted,
                state => state,
            };
            if effective != previous || effective == SlotState::Revoked {
                return effective;
            }
            tokio::select! {
                _ = slot.wait_until(|state| state != local) => {}
                _ = self.control.wait_if_paused(), if paused => {}
                _ = self.control.wait_for_pause(), if !paused => {}
            }
        }
    }

    /// Mount every private route before adding the public health probe.
    pub fn router(self: &Arc<Self>, jobs: Router, health: MethodRouter) -> Router {
        let private = jobs
            .merge(self.network.private_routes())
            .merge(status::routes(self.clone()));
        self.auth.protect(private).route("/api/health", health)
    }
}

pub async fn health() -> Json<Value> {
    Json(json!({ "status": "ok" }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{
        body::Body,
        http::{Request, StatusCode},
        routing::get,
    };
    use tower::ServiceExt;

    async fn test_service() -> Arc<Downloader> {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch("CREATE TABLE jobs (id TEXT, status TEXT);")
            .unwrap();
        let db = Arc::new(Mutex::new(db));
        let auth = ServiceAuth::new("torrent", "fixture").unwrap();
        Downloader::<()>::open(&db, &auth, RatePolicy::Torrent)
            .await
            .unwrap()
    }

    #[tokio::test]
    async fn priority_and_global_pauses_never_revive_a_revoked_slot() {
        use crate::queue::{JobAction, QueueEntry, PLAY_NOW};
        use tokio::time::{timeout, Duration};
        let service = test_service().await;
        let queue = &service.queue;
        let entry = QueueEntry {
            job_id: uuid::Uuid::new_v4(),
            priority: 5,
            created_at: chrono::Utc::now(),
        };
        queue.push(entry.clone());
        let slot = queue.next(1, true).unwrap();
        queue.push(QueueEntry {
            job_id: uuid::Uuid::new_v4(),
            priority: PLAY_NOW,
            ..entry.clone()
        });
        let play = queue.next(1, true).unwrap();
        let change =
            |previous| timeout(Duration::from_secs(1), service.wait_while(&slot, previous));
        assert_eq!(
            change(SlotState::Running).await.unwrap(),
            SlotState::Preempted
        );
        service.control.set_paused(true);
        drop(play);
        queue.next(1, false);
        assert_eq!(slot.state(), SlotState::Running);
        // The global pause still applies even though Play finished.
        let (state, ()) = tokio::join!(change(SlotState::Preempted), async {
            tokio::task::yield_now().await;
            queue.reschedule(entry.clone(), JobAction::Pause);
        });
        assert_eq!(state.unwrap(), SlotState::Revoked);
        queue.reschedule(entry, JobAction::Resume);
        service.control.set_paused(false);
        assert!(queue.next(1, true).is_none());
        assert_eq!(slot.state(), SlotState::Revoked);
        drop(slot);
        let replacement = queue.next(1, true).unwrap();
        assert_eq!(replacement.state(), SlotState::Running);
        assert!(queue.is_empty());
    }

    #[tokio::test]
    async fn only_health_is_public() {
        let service = test_service().await;
        let jobs = Router::new().route("/api/jobs", get(|| async {}));
        let router = service.router(jobs, get(health));
        for (method, path, expected) in [
            ("GET", "/api/health", StatusCode::OK),
            ("GET", "/api/jobs", StatusCode::UNAUTHORIZED),
            ("GET", "/api/status", StatusCode::UNAUTHORIZED),
            ("GET", "/api/status/jobs", StatusCode::UNAUTHORIZED),
            ("GET", "/api/control", StatusCode::UNAUTHORIZED),
            ("POST", "/api/control/pause", StatusCode::UNAUTHORIZED),
            ("POST", "/api/control/resume", StatusCode::UNAUTHORIZED),
            ("POST", "/api/control/speedlimit", StatusCode::UNAUTHORIZED),
            ("GET", "/api/wireguard", StatusCode::UNAUTHORIZED),
            ("PUT", "/api/wireguard", StatusCode::UNAUTHORIZED),
        ] {
            let req = Request::builder()
                .method(method)
                .uri(path)
                .body(Body::empty())
                .unwrap();
            let response = router.clone().oneshot(req).await.unwrap();
            assert_eq!(response.status(), expected, "{method} {path}");
        }
        assert!(!service.control.is_paused());
    }
}
