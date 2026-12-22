//! Internal media operations. The Python API owns authorization and playback
//! tokens. Only this process resolves devices, opens files and starts encoders.
mod executor;
mod files;
pub(crate) mod gpu;
mod jobs;
mod recipe;

use crate::runtime::Connection;
use crate::{server::auth, server::state::AppState};
use axum::{
    extract::{DefaultBodyLimit, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use executor::{Capture, Executor, Source, Work};
use parking_lot::Mutex;
use serde::Deserialize;
use std::{
    collections::{HashMap, HashSet},
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::sync::Semaphore;

type Runner = Arc<Media>;
struct Media {
    state: Arc<AppState>,
    grants: Mutex<HashMap<String, files::Grant>>,
    jobs: Mutex<HashMap<String, jobs::Job>>,
    analysis: Semaphore,
    gpu_probes: gpu::Probes,
    executor: Option<Arc<Executor>>,
}

pub(crate) fn enabled() -> bool {
    std::env::var("LIGHTRAYS_MEDIA_ENABLED").as_deref() == Ok("1")
}

pub async fn routes(
    state: &Arc<AppState>,
    connection: Option<Connection>,
) -> anyhow::Result<Router<Arc<AppState>>> {
    if state.config.jwt_secret.is_empty() {
        return Ok(Router::new());
    }
    let executor = match connection {
        Some(client) => Some(Executor::connect(client).await?),
        None => None,
    };
    let runner = Arc::new(Media {
        state: state.clone(),
        grants: Default::default(),
        jobs: Default::default(),
        analysis: Semaphore::new(4),
        gpu_probes: Default::default(),
        executor,
    });
    let mut router = Router::new().route("/api/media/capabilities", get(capabilities));
    if let Some(executor) = runner.executor.clone() {
        // Pulling the first image must never block HTTP startup or Direct Play.
        let warm = runner.clone();
        tokio::spawn(async move {
            loop {
                if let Ok(bytes) = executor.encoders().await {
                    let encoders = encoder_names(&bytes);
                    if !encoders.is_empty() {
                        let _ = warm.state.media_encoders.set(encoders);
                        warm.devices().await;
                        break;
                    }
                }
                log::warn!("No container encoders available yet; retrying the media worker in 30s");
                tokio::time::sleep(Duration::from_secs(30)).await;
            }
        });
        let weak = Arc::downgrade(&runner);
        tokio::spawn(async move {
            let interval = Duration::from_secs(30 * 60);
            let mut sweep = tokio::time::Instant::now();
            loop {
                tokio::time::sleep(Duration::from_secs(15)).await;
                let Some(runner) = weak.upgrade() else {
                    break;
                };
                runner.expire_grants();
                runner.jobs.lock().retain(|_, j| !j.expired());
                if tokio::time::Instant::now() >= sweep {
                    let _ = tokio::task::spawn_blocking(move || {
                        jobs::reap_abandoned(Path::new("/temp"), interval)
                    })
                    .await;
                    sweep = tokio::time::Instant::now() + interval;
                }
            }
        });
        router = router
            .route("/api/media/files", post(files::register))
            .route("/api/media/read", get(files::read))
            .route("/api/media/analyze", post(analyze))
            .route("/api/media/jobs", get(jobs::list).post(jobs::start))
            .route("/api/media/jobs/:id", get(jobs::get).delete(jobs::cancel));
    }
    Ok(router
        .layer(DefaultBodyLimit::max(16 * 1024))
        .with_state(runner))
}

impl Media {
    fn authorize(&self, headers: &HeaderMap) -> Result<(), StatusCode> {
        let config = &self.state.config;
        if config.jwt_secret.is_empty() {
            return Err(StatusCode::UNAUTHORIZED);
        }
        let principal = auth::verify_bearer(headers, &config.jwt_secret, &config.jwt_audience)
            .map_err(|e| e.0)?;
        if !principal.has_scope("lightrays:media") {
            return Err(StatusCode::FORBIDDEN);
        }
        Ok(())
    }

    async fn devices(&self) -> Vec<gpu::Gpu> {
        let mut devices = tokio::task::spawn_blocking(move || gpu::discover(Path::new("/")))
            .await
            .unwrap_or_default();
        if let (Some(executor), Some(encoders)) = (&self.executor, self.state.media_encoders.get())
        {
            self.gpu_probes
                .populate(&mut devices, |card| {
                    gpu::Probes::start(card, encoders, executor.clone())
                })
                .await;
        }
        devices
    }

    fn executor(&self) -> Result<&Arc<Executor>, StatusCode> {
        self.executor
            .as_ref()
            .ok_or(StatusCode::SERVICE_UNAVAILABLE)
    }
}

fn encoder_names(data: &[u8]) -> HashSet<String> {
    String::from_utf8_lossy(data)
        .lines()
        .filter_map(|line| {
            let mut fields = line.split_whitespace();
            let kind = fields.next()?;
            let name = fields.next()?;
            (kind.starts_with('V') && name != "=").then(|| name.to_string())
        })
        .collect()
}

async fn capabilities(
    State(runner): State<Runner>,
    headers: HeaderMap,
) -> Result<impl IntoResponse, StatusCode> {
    runner.authorize(&headers)?;
    let config = runner.state.config.runner.get();
    let devices = runner.devices().await;
    let games = runner.state.sessions.lock().await.len();
    let (active, previews) = runner.job_counts();
    let mut roles = Vec::new();
    if runner.executor.is_some() {
        roles.push("files");
    }
    if runner.state.media_encoders.get().is_some() {
        roles.extend(["analysis", "video"]);
    }
    if runner.state.runtime.is_some() {
        roles.push("gaming");
    }
    Ok(Json(serde_json::json!({
        "protocol":1, "hostname":config.hostname(), "roles":roles, "devices":devices,
        "games":games, "game_limit":config.max_sessions_global,
        "transcodes":active, "analysis":previews + 4-runner.analysis.available_permits(),
        "encoders": runner.state.media_encoders.get().into_iter().flatten().filter(|s| matches!(s.as_str(),"libx264"|"libx265"|"libsvtav1"|"libvpx-vp9"|"libaom-av1")).collect::<Vec<_>>(),
        "runtime": match runner.state.config.runtime_backend {
            crate::config::RuntimeBackend::Docker => "docker",
            crate::config::RuntimeBackend::Kubernetes => "kubernetes",
        },
    })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Analysis {
    input_path: String,
    operation: recipe::Analyze,
}

async fn analyze(
    State(runner): State<Runner>,
    headers: HeaderMap,
    Json(spec): Json<Analysis>,
) -> Result<Response, StatusCode> {
    runner.authorize(&headers)?;
    let _slot = tokio::time::timeout(Duration::from_secs(1), runner.analysis.acquire())
        .await
        .map_err(|_| StatusCode::TOO_MANY_REQUESTS)?
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let source = tokio::task::spawn_blocking(move || Source::open(spec.input_path))
        .await
        .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)??;
    let (tool, args, limit) = spec
        .operation
        .command()
        .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    let cover = matches!(spec.operation, recipe::Analyze::Cover { .. });
    let capture = if matches!(spec.operation, recipe::Analyze::Blackdetect { .. }) {
        Capture::Stderr
    } else {
        Capture::Stdout
    };
    let work = Work::analysis(tool, args, source, capture, limit);
    let bytes = runner.executor()?.capture(work).await?;
    Ok((
        [
            (
                axum::http::header::CONTENT_TYPE,
                if cover {
                    "application/octet-stream"
                } else {
                    "text/plain"
                },
            ),
            (axum::http::header::CACHE_CONTROL, "no-store"),
        ],
        bytes,
    )
        .into_response())
}
