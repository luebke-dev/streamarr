//! A launcher may write a small report for its own owner and profile. Mount
//! only this directory, independent of any host-managed private game home.

use super::workload::ContainerConfig;
use anyhow::{ensure, Context, Result};
use std::fs;
use std::os::unix::fs::{chown, PermissionsExt};
use std::path::Path;
use uuid::Uuid;

pub(super) const MOUNT: &str = "/run/streamarr-launcher";
// Only the Kubernetes launcher pod, runner and API share this report group.
// In particular a game never receives the API's own group or CAP_CHOWN.
pub(super) const REPORT_GROUP: u32 = 61004;
const REPORTS: &str = "apps_state/.launcher_inventory";

pub(super) fn keys(app: &ContainerConfig) -> Result<Option<(Uuid, Uuid)>> {
    if app.temporary() {
        return Ok(None);
    }
    let Some(binding) = app
        .env
        .iter()
        .find_map(|s| s.strip_prefix("STREAMARR_LAUNCHER_BINDING="))
    else {
        return Ok(None);
    };
    let owner = app.owner_sub.parse().context("missing launcher owner")?;
    let binding = binding.parse().context("invalid launcher binding")?;
    Ok(Some((owner, binding)))
}

fn prepare_directory(state: &Path, owner: Uuid, binding: Uuid, pod: bool) -> Result<()> {
    // All parents stay runner-controlled. The in-game user can only change
    // files in its own leaf. setgid gives the API group read access to new
    // reports without granting access to the actual launcher home.
    let profiles = state.join("apps_state");
    fs::create_dir_all(&profiles)?;
    ensure!(
        fs::symlink_metadata(&profiles)?.is_dir(),
        "invalid game state root"
    );
    let mut folder = state.join(REPORTS);
    for (part, uid, mode) in [
        (None, 0, 0o750),
        (Some(owner), 0, 0o750),
        (Some(binding), 1000, if pod { 0o2770 } else { 0o2750 }),
    ] {
        if let Some(id) = part {
            folder.push(id.to_string());
        }
        match fs::create_dir(&folder) {
            Ok(()) => (),
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => (),
            Err(e) => return Err(e.into()),
        }
        ensure!(
            fs::symlink_metadata(&folder)?.is_dir(),
            "invalid launcher directory"
        );
        if pod {
            chown(&folder, None, Some(REPORT_GROUP))?;
        } else {
            chown(&folder, Some(uid), Some(1001))?;
        }
        fs::set_permissions(&folder, fs::Permissions::from_mode(mode))?;
    }
    Ok(())
}

pub(super) async fn prepare(
    app: &ContainerConfig,
    host: &str,
    pod: bool,
) -> Result<Option<String>> {
    let Some((owner, binding)) = keys(app)? else {
        return Ok(None);
    };
    let state =
        std::env::var("COORDINATOR_STATE_DIR").unwrap_or_else(|_| "/etc/coordinator".to_owned());
    tokio::task::spawn_blocking(move || prepare_directory(Path::new(&state), owner, binding, pod))
        .await??;
    Ok(Some(format!("{host}/{REPORTS}/{owner}/{binding}")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_uuid_scoped_reports_can_be_mounted() {
        let owner = Uuid::new_v4();
        let binding = Uuid::new_v4();
        let mut app = ContainerConfig {
            gpu: None,
            runner_limits: Default::default(),
            build: None,
            valve_apparmor: false,
            title: "Test".into(),
            image: "local/test".into(),
            env: vec![],
            mounts: vec![],
            app_id: None,
            owner_sub: owner.to_string(),
        };
        assert_eq!(keys(&app).unwrap(), None);
        app.env = vec!["STREAMARR_LAUNCHER_BINDING=../other".into()];
        assert!(keys(&app).is_err());
        app.env = vec![format!("STREAMARR_LAUNCHER_BINDING={binding}")];
        assert_eq!(keys(&app).unwrap(), Some((owner, binding)));
        app.owner_sub = "anonymous".into();
        assert!(keys(&app).is_err());
    }
}
