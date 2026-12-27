//! The same exclusive lease guards a store's writable home across launches,
//! parked sessions, manual operations and the final post-exit backup.

use crate::config::RuntimeBackend;
use crate::runtime::control::Client;
use crate::runtime::local_apps::ProfileBusy;
use crate::runtime::workload::{guest_home, sanitize_title};
use crate::server::{auth, state::AppState};
use anyhow::{ensure, Context, Result};
use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    Json,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs::{File, OpenOptions, TryLockError};
use std::io::Write;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Arc;
use uuid::Uuid;

#[derive(Clone, Copy, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Action {
    Status,
    Settings,
    Backup,
    Preview,
    Restore,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Game {
    title: String,
    #[serde(default)]
    folders: Vec<String>,
    emulator: Option<String>,
    store: Option<String>,
    steam_id: Option<u32>,
    #[serde(default)]
    ge_proton: bool,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Request {
    action: Action,
    game: Uuid,
    app: String,
    target: Game,
    keep: Option<u8>,
    automatic: Option<bool>,
    version: Option<String>,
    revision: Option<String>,
    confirmed: Option<bool>,
}

pub(super) struct Lease {
    _lock: File,
    directory: PathBuf,
    owner: Uuid,
    app: String,
}

fn state_dir() -> PathBuf {
    std::env::var_os("COORDINATOR_STATE_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/state/coordinator"))
}

fn profile(owner: Uuid, app: &str) -> Option<String> {
    let name = app.strip_prefix(&format!("{owner}-"))?;
    if name.is_empty()
        || app.len() > 192
        || !name
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-_.".contains(&c))
    {
        return None;
    }
    Some(sanitize_title(app))
}

impl Lease {
    fn acquire(root: &Path, owner: Uuid, app: String) -> Result<Self> {
        let mut directory = root.to_path_buf();
        for part in ["player-saves", &owner.to_string(), &app] {
            directory.push(part);
            match std::fs::DirBuilder::new().mode(0o700).create(&directory) {
                Ok(()) => {}
                Err(err) if err.kind() == std::io::ErrorKind::AlreadyExists => {}
                Err(err) => return Err(err.into()),
            }
            ensure!(
                directory.symlink_metadata()?.is_dir(),
                "Unsafe save directory"
            );
        }
        let lock = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW)
            .open(directory.join(".play.lock"))?;
        match lock.try_lock() {
            Ok(()) => Ok(Self {
                _lock: lock,
                directory,
                owner,
                app,
            }),
            Err(TryLockError::WouldBlock) => Err(ProfileBusy.into()),
            Err(TryLockError::Error(err)) => Err(err.into()),
        }
    }

    pub(super) async fn for_launch(owner: &str, app: Option<&str>) -> Result<Option<Self>> {
        let (Ok(owner), Some(name)) = (Uuid::parse_str(owner), app.filter(|id| !guest_home(id)))
        else {
            return Ok(None);
        };
        let Some(app) = profile(owner, name) else {
            return Ok(None);
        };
        tokio::task::spawn_blocking(move || Self::acquire(&state_dir(), owner, app).map(Some))
            .await?
    }

    pub(super) async fn after_exit(self, game: Option<&str>) {
        let Some(game) = game.and_then(|id| Uuid::parse_str(id).ok()) else {
            return;
        };
        // Most games have not opted in. Skip even starting Python for them.
        if !self
            .directory
            .join(game.to_string())
            .join("settings.json")
            .is_file()
        {
            return;
        }
        let request = json!({"action":"after_exit","owner":self.owner,"app":self.app,"game":game});
        if !matches!(run(request, Some(self)).await, Ok(data) if data.get("error").is_none()) {
            log::warn!("Player save backup could not be completed after game exit");
        }
    }
}

/// Keep the lease until the helper finishes, even if the request disconnects.
/// The helper uses fixed, separately time-limited offline Ludusavi commands.
async fn run(data: Value, lease: Option<Lease>) -> Result<Value> {
    tokio::task::spawn_blocking(move || {
        let _guard = lease;
        let mut child = Command::new("/usr/bin/python3")
            .args(["-I", "-B", "-S", "/usr/local/lib/streamarr-saves"])
            .env_clear()
            .env("COORDINATOR_STATE_DIR", state_dir())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()?;
        let sent = child
            .stdin
            .take()
            .context("Missing save input")?
            .write_all(&serde_json::to_vec(&data)?);
        let output = child.wait_with_output()?;
        sent?;
        ensure!(
            output.status.success() && output.stdout.len() <= 256 * 1024,
            "Invalid save reply"
        );
        Ok(serde_json::from_slice(&output.stdout)?)
    })
    .await?
}

pub(super) async fn handle(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(req): Json<Request>,
) -> Result<Json<Value>, StatusCode> {
    let cfg = &state.config;
    let principal = auth::verify_bearer(&headers, &cfg.jwt_secret, &cfg.jwt_audience)
        .map_err(|(code, _)| code)?;
    if cfg.jwt_secret.is_empty() || !principal.has_scope(&format!("coordinator:saves:{}", req.game))
    {
        return Err(StatusCode::FORBIDDEN);
    }
    let owner = Uuid::parse_str(&principal.subject).map_err(|_| StatusCode::FORBIDDEN)?;
    let app = profile(owner, &req.app).ok_or(StatusCode::FORBIDDEN)?;
    if req.target.title.is_empty()
        || req.target.title.len() > 1024
        || req.target.title.contains('\0')
        || req.target.store.as_ref().is_some_and(|s| s.len() > 48)
        || req.target.folders.len() > 8
        || req
            .target
            .folders
            .iter()
            .any(|p| p.is_empty() || p.len() > 240)
        || req
            .target
            .emulator
            .as_deref()
            .is_some_and(|e| !matches!(e, "libretro" | "emulator"))
        || ((!req.target.folders.is_empty() || req.target.emulator.is_some())
            && (req.target.store.is_some()
                || !req
                    .app
                    .strip_prefix(&format!("{owner}-"))
                    .is_some_and(|suffix| Uuid::parse_str(suffix).is_ok())))
        || req.revision.as_ref().is_some_and(|s| s.len() != 64)
        || req.version.as_ref().is_some_and(|s| s.len() != 19)
    {
        return Err(StatusCode::BAD_REQUEST);
    }
    if cfg.runtime_backend != RuntimeBackend::Docker {
        return Ok(Json(json!({"error":"unsupported_host"})));
    }
    let read = matches!(req.action, Action::Settings | Action::Status);
    let mut data = serde_json::to_value(&req).map_err(|_| StatusCode::BAD_REQUEST)?;
    data["owner"] = json!(owner);
    data["app"] = json!(app);
    // A session can be on another Docker host that shares this storage.
    // Probe the same lease for status, but never block play on reading metadata.
    let lease = match Lease::for_launch(&principal.subject, Some(&req.app)).await {
        Ok(Some(guard)) if !read => Some(guard),
        Ok(Some(_)) => None,
        Err(err) if err.is::<ProfileBusy>() && read => {
            data["busy"] = json!(true);
            None
        }
        Err(err) if err.is::<ProfileBusy>() => return Ok(Json(json!({"error":"busy"}))),
        _ => return Err(StatusCode::SERVICE_UNAVAILABLE),
    };
    match Client::check_home(owner, &req.app).await {
        Ok(false) => return Ok(Json(json!({"error":"host_managed"}))),
        Ok(true) => {}
        Err(err) if err.is::<ProfileBusy>() && read => data["busy"] = json!(true),
        Err(err) if err.is::<ProfileBusy>() => return Ok(Json(json!({"error":"busy"}))),
        Err(_) => return Err(StatusCode::SERVICE_UNAVAILABLE),
    }
    Ok(Json(
        run(data, lease)
            .await
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn one_owner_cannot_supply_a_different_profile_or_run_exit_hook() {
        let user = Uuid::new_v4();
        assert!(profile(user, &format!("{}-steam", Uuid::new_v4())).is_none());
        assert!(profile(user, &format!("{user}-../other")).is_none());
        assert_eq!(
            profile(user, &format!("{user}-game.one")).unwrap(),
            format!("{user}-game_one")
        );
        assert!(serde_json::from_str::<Action>(r#""after_exit""#).is_err());
    }
    #[test]
    fn parking_keeps_the_profile_locked_but_does_not_block_another_player() {
        let path = std::env::temp_dir().join(Uuid::new_v4().to_string());
        std::fs::create_dir(&path).unwrap();
        let owner = Uuid::new_v4();
        let other = Uuid::new_v4();
        let app = format!("{owner}-steam");
        let game = Lease::acquire(&path, owner, app.clone()).unwrap();
        let second = Lease::acquire(&path, other, format!("{other}-steam")).unwrap();
        assert!(
            matches!(Lease::acquire(&path, owner, app.clone()), Err(e) if e.is::<ProfileBusy>())
        );
        drop(game);
        assert!(Lease::acquire(&path, owner, app).is_ok());
        drop(second);
        std::fs::remove_dir_all(path).unwrap();
    }
}
