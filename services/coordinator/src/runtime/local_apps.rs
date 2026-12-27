//! Optional host-managed application homes. Only the operator's read-only
//! manifest can grant these binds, never a request or library metadata.
use crate::runtime::workload::ContainerConfig;
use anyhow::{ensure, Result};
use serde::Deserialize;
use std::collections::HashMap;

/// More than one game can point to the same host-managed writable home.
#[derive(Debug)]
pub(crate) struct ProfileBusy;

impl std::fmt::Display for ProfileBusy {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("private application data in use")
    }
}

impl std::error::Error for ProfileBusy {}

#[derive(Deserialize)]
pub struct LocalApp {
    owner: String,
    image: String,
    pub home: String,
    pub binds: Vec<String>,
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
    Ok(binding(apps, subject, app_id).is_some())
}

fn select(
    apps: HashMap<String, LocalApp>,
    subject: &str,
    app_id: &str,
    image: &str,
) -> Result<Option<LocalApp>> {
    let Some(profile) = binding(apps, subject, app_id) else {
        return Ok(None);
    };
    ensure!(
        subject == profile.owner && image == profile.image,
        "private application"
    );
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
        assert_eq!(alice.home, "/private");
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
        "mount_count": app.binds.len(),
        "read_only": app.binds.iter().filter(|bind| bind.ends_with(":ro")).count()
    })
}

#[test]
fn inventory_hides_private_paths_and_owner() {
    let app: LocalApp = serde_json::from_str(r#"{"owner":"private","image":"steam","home":"/private","binds":["/private:/games:ro"],"group":"games"}"#).unwrap();
    let data = summary("steam", &app);
    assert_eq!(data["read_only"], 1);
    assert!(!data.to_string().contains("private"));
}
