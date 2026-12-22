//! Internal media operations. The Python API owns authorization and playback
//! tokens. Only this process resolves devices, opens files and starts encoders.
mod files;
pub(crate) mod gpu;
mod jobs;
mod recipe;
mod sibling;

use crate::{server::auth, server::state::AppState};
use axum::{
    extract::{DefaultBodyLimit, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use parking_lot::Mutex;
use serde::Deserialize;
use std::{
    collections::{HashMap, HashSet},
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::{io::AsyncReadExt, process::Command, sync::Semaphore};

type Runner = Arc<Media>;
struct Media {
    state: Arc<AppState>,
    enabled: bool,
    grants: Mutex<HashMap<String, files::Grant>>,
    jobs: Mutex<HashMap<String, jobs::Job>>,
    analysis: Semaphore,
    encoders: HashSet<String>,
    gpu_probes: gpu::Probes,
    docker: Option<sibling::DockerMedia>,
}

pub async fn routes(state: &Arc<AppState>) -> Router<Arc<AppState>> {
    // No implicit access to media, even in a development runner with auth disabled.
    if state.config.jwt_secret.is_empty() {
        return Router::new();
    }
    let enabled = std::env::var("LIGHTRAYS_MEDIA_ENABLED").as_deref() == Ok("1");
    let docker = if enabled {
        sibling::DockerMedia::configured(state).await
    } else {
        None
    };
    let runner = Arc::new(Media {
        state: state.clone(),
        enabled,
        grants: Default::default(),
        jobs: Default::default(),
        analysis: Semaphore::new(4),
        gpu_probes: Default::default(),
        docker,
        encoders: if enabled {
            detect_encoders().await
        } else {
            Default::default()
        },
    });
    let mut router = Router::new().route("/api/media/capabilities", get(capabilities));
    if enabled {
        // Warm the device checks before the setup wizard asks for inventory.
        let warm = runner.clone();
        tokio::spawn(async move {
            warm.devices().await;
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
    router
        .layer(DefaultBodyLimit::max(16 * 1024))
        .with_state(runner)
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
        if self.enabled {
            self.gpu_probes.populate(&mut devices, &self.encoders).await;
        }
        devices
    }
}

async fn detect_encoders() -> HashSet<String> {
    let output = tokio::time::timeout(
        Duration::from_secs(5),
        Command::new("ffmpeg")
            .kill_on_drop(true)
            .args(["-hide_banner", "-encoders"])
            .output(),
    )
    .await;
    match output {
        Ok(Ok(out)) if out.status.success() => String::from_utf8_lossy(&out.stdout)
            .lines()
            .filter_map(|s| s.split_whitespace().nth(1).map(|name| name.to_owned()))
            .collect(),
        _ => {
            log::warn!("No FFmpeg encoders available on this runner");
            HashSet::new()
        }
    }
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
    let encoding = runner.enabled && !runner.encoders.is_empty();
    let mut roles = Vec::new();
    if runner.enabled {
        roles.push("files");
    }
    if encoding {
        roles.push("analysis");
        if !sibling::required() || runner.docker.is_some() {
            roles.push("video");
        }
    }
    if runner.state.runtime.is_some() {
        roles.push("gaming");
    }
    Ok(Json(serde_json::json!({
        "protocol":1, "hostname":config.hostname(), "roles":roles, "devices":devices,
        "games":games, "game_limit":config.max_sessions_global,
        "transcodes":active, "analysis":previews + 4-runner.analysis.available_permits(),
        "encoders": runner.encoders.iter().filter(|s| matches!(s.as_str(),"libx264"|"libx265"|"libsvtav1"|"libvpx-vp9"|"libaom-av1")).collect::<Vec<_>>(),
        "containers":runner.docker.is_some(),
    })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Analysis {
    input_path: String,
    operation: recipe::Analyze,
}

/// Drop the service's root identity for untrusted codecs. Commands receive
/// one pinned file descriptor, no signing key and no configurable environment.
fn process(tool: &str, input: std::fs::File, args: &[String]) -> Command {
    let mut command = tool_command(tool, args);
    command.stdin(input);
    command
}

fn tool_command(tool: &str, args: &[String]) -> Command {
    let mut command = Command::new(tool);
    command
        .args(args)
        .kill_on_drop(true)
        .env_clear()
        .env("PATH", "/usr/local/bin:/usr/bin:/bin")
        .env("HOME", "/tmp")
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped());
    // NVIDIA runtime libraries are mounted in a driver-specific search path.
    if let Some(paths) = std::env::var_os("LD_LIBRARY_PATH") {
        command.env("LD_LIBRARY_PATH", paths);
    }
    if unsafe { libc::geteuid() } == 0 {
        command.gid(1001).uid(1001);
    }
    command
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
    let input =
        tokio::task::spawn_blocking(move || files::open_input(Path::new(&spec.input_path), false))
            .await
            .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)??;
    let (name, args, limit) = spec
        .operation
        .command()
        .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    let cover = matches!(spec.operation, recipe::Analyze::Cover { .. });
    let stderr = matches!(spec.operation, recipe::Analyze::Blackdetect { .. });
    let mut command = process(name, input, &args);
    if stderr {
        command.stdout(std::process::Stdio::null());
    } else {
        command.stderr(std::process::Stdio::null());
    }
    let mut child = command
        .spawn()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut bytes = Vec::new();
    const MAX: u64 = 8 * 1024 * 1024;
    let status = tokio::time::timeout(Duration::from_secs(limit), async {
        if stderr {
            child
                .stderr
                .take()
                .unwrap()
                .take(MAX + 1)
                .read_to_end(&mut bytes)
                .await?;
        } else {
            child
                .stdout
                .take()
                .unwrap()
                .take(MAX + 1)
                .read_to_end(&mut bytes)
                .await?;
        }
        if bytes.len() > MAX as usize {
            return Err(std::io::Error::other("Output too large"));
        }
        child.wait().await
    })
    .await
    .map_err(|_| StatusCode::GATEWAY_TIMEOUT)?
    .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if !status.success() {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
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
