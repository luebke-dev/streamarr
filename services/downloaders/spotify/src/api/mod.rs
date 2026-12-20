pub mod files;
pub mod health;
pub mod jobs;

use crate::db::Database;
use crate::queue::priority_queue::PriorityQueue;
use axum::routing::{get, post};
use axum::Router;
use librespot_core::session::Session;
use std::path::PathBuf;
use std::sync::Arc;
use tokio::sync::RwLock;

#[derive(Clone)]
pub struct AppState {
    pub db: Arc<Database>,
    pub queue: Arc<PriorityQueue>,
    pub output_dir: Arc<PathBuf>,
    pub session: Arc<RwLock<Option<Session>>>,
}

pub fn router(state: AppState, enable_webui: bool) -> Router {
    let mut app = Router::new()
        .route("/api/health", get(health::health))
        .route("/api/jobs", post(jobs::create_job))
        .route("/api/jobs", get(jobs::list_jobs))
        .route("/api/jobs/:id", get(jobs::get_job).delete(jobs::delete_job))
        .route("/api/files/:track_id", get(files::serve_file))
        .with_state(state);

    if enable_webui {
        app = app.route("/", get(jobs::index));
    }

    app
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::StatusCode;
    use serde_json::json;

    #[tokio::test]
    async fn missing_session_blocks_downloads_but_preserves_cached_audio() {
        let dir = std::env::temp_dir().join(format!("spotify-test-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir(&dir).unwrap();
        let track = "A".repeat(22);
        let fixture = b"OggS-local-cache-test";
        std::fs::write(dir.join(format!("{track}.ogg")), fixture).unwrap();
        let state = AppState {
            db: Arc::new(Database::open(std::path::Path::new(":memory:")).unwrap()),
            queue: Arc::new(PriorityQueue::new()),
            output_dir: Arc::new(dir.clone()),
            session: Arc::new(RwLock::new(None)),
        };
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}/api", listener.local_addr().unwrap());
        let server = tokio::spawn(async move {
            axum::serve(listener, router(state, false)).await.unwrap();
        });
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        let health = client.get(format!("{url}/health")).send().await.unwrap();
        assert_eq!(health.status(), StatusCode::SERVICE_UNAVAILABLE);
        assert_eq!(
            health.json::<serde_json::Value>().await.unwrap()["spotify"],
            "absent"
        );
        let job = client
            .post(format!("{url}/jobs"))
            .json(&json!({"track_id": track}))
            .send()
            .await
            .unwrap();
        assert_eq!(job.status(), StatusCode::SERVICE_UNAVAILABLE);
        // An invalid UUID must reach the path extractor, not fall through to a 404.
        for method in [reqwest::Method::GET, reqwest::Method::DELETE] {
            let response = client
                .request(method, format!("{url}/jobs/invalid"))
                .send()
                .await
                .unwrap();
            assert_eq!(response.status(), StatusCode::BAD_REQUEST);
        }
        let cached = client
            .get(format!("{url}/files/{track}"))
            .send()
            .await
            .unwrap();
        assert_eq!(cached.status(), StatusCode::OK);
        assert_eq!(cached.headers()["content-type"], "audio/ogg");
        assert_eq!(cached.bytes().await.unwrap().as_ref(), fixture);
        server.abort();
        std::fs::remove_dir_all(dir).unwrap();
    }
}
