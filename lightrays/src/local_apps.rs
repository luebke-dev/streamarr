//! Optional host-managed application homes. Only the operator's read-only
//! manifest can grant these binds, never a request or library metadata.
use crate::docker::ContainerConfig;
use anyhow::{ensure, Result};
use serde::Deserialize;
use std::collections::HashMap;

#[derive(Deserialize)]
pub struct LocalApp {
    owner: String,
    image: String,
    pub home: String,
    pub binds: Vec<String>,
    pub group: String,
}

fn select(
    mut apps: HashMap<String, LocalApp>,
    subject: &str,
    app_id: &str,
    image: &str,
) -> Result<Option<LocalApp>> {
    let Some(key) = app_id
        .strip_prefix(subject)
        .and_then(|s| s.strip_prefix('-'))
    else {
        return Ok(None);
    };
    let Some(profile) = apps.remove(key) else {
        return Ok(None);
    };
    ensure!(
        subject == profile.owner && image == profile.image,
        "private application"
    );
    Ok(Some(profile))
}

pub fn resolve(app: &ContainerConfig) -> Result<Option<LocalApp>> {
    let Some(path) = std::env::var_os("LIGHTRAYS_LOCAL_APPS") else {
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
}
