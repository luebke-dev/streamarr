//! Optional host-managed application homes. Only the operator's read-only
//! manifest can grant these binds, never a request or library metadata.
use crate::runtime::workload::ContainerConfig;
use anyhow::{ensure, Result};
use serde::Deserialize;
use std::{
    collections::HashMap,
    path::{Component, Path},
};

/// More than one game can point to the same host-managed writable home.
#[derive(Debug)]
pub(crate) struct ProfileBusy;

impl std::fmt::Display for ProfileBusy {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("private application data in use")
    }
}

impl std::error::Error for ProfileBusy {}

#[derive(Clone, Copy, PartialEq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub(super) enum Casc {
    Play,
    Update,
}

#[derive(Deserialize)]
pub struct LocalApp {
    owner: String,
    image: String,
    pub home: Option<String>,
    #[serde(default)]
    pub binds: Vec<String>,
    /// Operator-owned data directory only. Never taken from a request.
    installation: Option<String>,
    /// Opt in per owner and profile. The live store is always read-only.
    pub(super) casc: Option<Casc>,
    pub group: String,
}

fn binding(mut apps: HashMap<String, LocalApp>, subject: &str, app_id: &str) -> Option<LocalApp> {
    let key = app_id.strip_prefix(subject)?.strip_prefix('-')?;
    // Unscoped operator settings take precedence over a user-specific home.
    apps.remove(key)
        .or_else(|| apps.remove(&format!("user/{subject}/{key}")))
}

pub(super) fn host_managed(subject: &str, app_id: &str) -> Result<bool> {
    let Some(path) = std::env::var_os("COORDINATOR_LOCAL_APPS") else {
        return Ok(false);
    };
    let apps = serde_json::from_slice(&std::fs::read(path)?)?;
    Ok(binding(apps, subject, app_id).is_some_and(|app| app.home.is_some()))
}

fn select(
    apps: HashMap<String, LocalApp>,
    subject: &str,
    app_id: &str,
    image: &str,
) -> Result<Option<LocalApp>> {
    let Some(mut profile) = binding(apps, subject, app_id) else {
        return Ok(None);
    };
    ensure!(subject == profile.owner, "private application");
    if let Some(source) = &profile.installation {
        // An installation does not replace the per-user home or grant custom
        // mounts. Only an official PC runner may see this fixed read-only path.
        let repo = super::control::game::repository(image);
        ensure!(
            matches!(
                repo,
                "ghcr.io/luebke-dev/streamarr-runner-linux"
                    | "ghcr.io/luebke-dev/streamarr-runner-wine"
            ) && (profile.image == image || profile.image == repo)
                && profile.home.is_none()
                && profile.binds.is_empty(),
            "Invalid game installation binding"
        );
        let path = Path::new(source);
        ensure!(
            path.is_absolute()
                && path.components().count() > 2
                && path
                    .components()
                    .skip(1)
                    .all(|c| matches!(c, Component::Normal(_)))
                && !source.contains(':')
                && !source.chars().any(char::is_control),
            "Invalid installation directory"
        );
        if let Some(role) = profile.casc {
            ensure!(
                repo == "ghcr.io/luebke-dev/streamarr-runner-wine",
                "Battle.net needs the Wine runner"
            );
            // Both variants see the same stable directory for flock. Only
            // the operator's maintenance profile may see the scratch tree.
            profile
                .binds
                .push(format!("{source}/live:/run/streamarr-casc:ro"));
            let mount = match role {
                Casc::Play => format!("{source}/live:/opt/game:ro"),
                Casc::Update => format!("{source}/update:/opt/game:rw"),
            };
            profile.binds.push(mount);
        } else {
            profile.binds.push(format!("{source}:/opt/game:ro"));
        }
    } else {
        ensure!(
            profile.casc.is_none()
                && profile.home.as_ref().is_some_and(|home| !home.is_empty())
                && image == profile.image,
            "private application"
        );
    }
    Ok(Some(profile))
}

pub fn resolve(app: &ContainerConfig) -> Result<Option<LocalApp>> {
    let Some(path) = std::env::var_os("COORDINATOR_LOCAL_APPS") else {
        return Ok(None);
    };
    let data = std::fs::read(path)?;
    let profile = select(
        serde_json::from_slice(&data)?,
        &app.owner_sub,
        app.app_id.as_deref().unwrap_or_default(),
        &app.image,
    )?;
    ensure!(
        profile.is_none() || app.mounts.is_empty(),
        "unexpected extra mounts"
    );
    Ok(profile)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_bound_wine_updater_can_access_staging() {
        let wine = "ghcr.io/luebke-dev/streamarr-runner-wine";
        let linux = "ghcr.io/luebke-dev/streamarr-runner-linux";
        let entry = |role: &str, repo: &str| {
            serde_json::json!({
                "user/alice/game": {"owner":"alice", "image":repo, "group":"wow",
                                    "installation":"/srv/store", "casc":role}
            })
        };
        let resolve = |role, repo| {
            let apps = serde_json::from_value(entry(role, repo)).unwrap();
            select(apps, "alice", "alice-game", &format!("{repo}:main"))
        };
        let active = "/srv/store/live:/run/streamarr-casc:ro";
        assert_eq!(
            resolve("play", wine).unwrap().unwrap().binds,
            [active, "/srv/store/live:/opt/game:ro"]
        );
        assert_eq!(
            resolve("update", wine).unwrap().unwrap().binds,
            [active, "/srv/store/update:/opt/game:rw"]
        );
        assert!(resolve("update", linux).is_err());
        let apps = serde_json::from_value(entry("update", wine)).unwrap();
        assert!(select(apps, "bob", "bob-game", wine).unwrap().is_none());
        assert!(serde_json::from_value::<HashMap<String, LocalApp>>(entry("rw", wine)).is_err());
        for (role, reads) in [("play", 2), ("update", 1)] {
            let app: LocalApp =
                serde_json::from_value(entry(role, wine)["user/alice/game"].clone()).unwrap();
            let info = summary("user/alice/game", &app);
            assert_eq!(info["read_only"], reads);
            assert_eq!(info["mount_count"], 2);
            assert!(!info.to_string().contains("/srv/"));
        }
    }

    #[test]
    fn private_home_requires_owner_and_image() {
        let profiles = || {
            serde_json::from_str(r#"{"game":{"owner":"alice","image":"steam","home":"/srv/home","binds":[],"group":"steam"}}"#).unwrap()
        };
        assert!(select(profiles(), "alice", "alice-game", "steam")
            .unwrap()
            .is_some());
        assert!(select(profiles(), "bob", "bob-game", "steam").is_err());
        assert!(select(profiles(), "bob", "alice-game", "steam")
            .unwrap()
            .is_none());
        assert!(select(profiles(), "alice", "alice-game", "other").is_err());
    }

    #[test]
    fn scoped_launcher_only_reuses_the_matching_owners_home() {
        let profiles = || {
            serde_json::from_str(r#"{"user/alice/steam":{"owner":"alice","image":"steam","home":"/private","binds":[],"group":"steam"}}"#).unwrap()
        };
        let alice = select(profiles(), "alice", "alice-steam", "steam")
            .unwrap()
            .unwrap();
        assert_eq!(alice.home.as_deref(), Some("/private"));
        assert!(select(profiles(), "alice", "alice-steam", "other").is_err());
        assert!(select(profiles(), "bob", "bob-steam", "steam")
            .unwrap()
            .is_none());
        assert!(select(profiles(), "bob", "bob-user/alice/steam", "steam").is_err());
        let info = super::summary("user/alice/steam", &alice);
        assert_eq!(info["key"], "user/steam");
        assert!(!info.to_string().contains("alice"));
    }
}

/// Only expose binding identifiers and diagnostics. The runner is the sole
/// authority for private host directories, owners and mount definitions.
pub fn inventory() -> Result<Vec<serde_json::Value>> {
    let Some(path) = std::env::var_os("COORDINATOR_LOCAL_APPS") else {
        return Ok(Vec::new());
    };
    let apps: std::collections::BTreeMap<String, LocalApp> =
        serde_json::from_slice(&std::fs::read(path)?)?;
    Ok(apps
        .into_iter()
        .map(|(key, app)| summary(&key, &app))
        .collect())
}

fn summary(key: &str, app: &LocalApp) -> serde_json::Value {
    let key = key
        .strip_prefix("user/")
        .and_then(|rest| rest.split_once('/'))
        .map_or_else(|| key.to_string(), |(_, slug)| format!("user/{slug}"));
    serde_json::json!({
        "key": key, "group": app.group, "image": app.image,
        "mount_count": app.binds.len() + usize::from(app.installation.is_some()) + usize::from(app.casc.is_some()),
        "read_only": app.binds.iter().filter(|bind| bind.ends_with(":ro")).count() + usize::from(app.installation.is_some()) + usize::from(app.casc == Some(Casc::Play))
    })
}

#[test]
fn inventory_hides_private_paths_and_owner() {
    let app: LocalApp = serde_json::from_str(r#"{"owner":"private","image":"steam","home":"/private","binds":["/private:/games:ro"],"group":"games"}"#).unwrap();
    let data = summary("steam", &app);
    assert_eq!(data["read_only"], 1);
    assert!(!data.to_string().contains("private"));
}

#[test]
fn read_only_installations_keep_the_private_home_and_limit_the_mount() {
    let base = "ghcr.io/luebke-dev/streamarr-runner-linux";
    let image = format!("{base}:current");
    let config = serde_json::json!({
        "owner":"alice", "image":base, "group":"games", "installation":"/srv/games/example"
    });
    let profiles = |data: &serde_json::Value| {
        serde_json::from_value(serde_json::json!({"game":data})).unwrap()
    };
    let choice = select(profiles(&config), "alice", "alice-game", &image)
        .unwrap()
        .unwrap();
    assert!(choice.home.is_none());
    assert_eq!(choice.binds, ["/srv/games/example:/opt/game:ro"]);
    let entry = binding(profiles(&config), "alice", "alice-game").unwrap();
    let info = summary("game", &entry);
    assert_eq!(info["read_only"], 1);
    assert_eq!(info["mount_count"], 1);
    assert!(!info.to_string().contains("/srv/"));
    assert!(select(profiles(&config), "bob", "bob-game", &image).is_err());
    assert!(select(
        profiles(&config),
        "alice",
        "alice-game",
        &format!("{base}-fake:test")
    )
    .is_err());
    for (key, value) in [
        ("installation", serde_json::json!("/srv/games/../other")),
        (
            "installation",
            serde_json::json!("/srv/games:/elsewhere:rw"),
        ),
        ("installation", serde_json::json!("relative/path")),
        ("installation", serde_json::json!("/")),
        ("home", serde_json::json!("/srv/other")),
        ("binds", serde_json::json!(["/srv/other:/test:rw"])),
    ] {
        let mut bad = config.clone();
        bad[key] = value;
        assert!(select(profiles(&bad), "alice", "alice-game", &image).is_err());
    }
}
