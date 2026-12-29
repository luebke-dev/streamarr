//! Typed mounts for the application-managed PC library. The request names a
//! version by UUID. Only the socket owner's inspected bind supplies a host path.

use super::{control::game::repository, launch::LaunchRequest, workload::guest_home};
use anyhow::{ensure, Context, Result};
use serde::{Deserialize, Serialize};
use std::path::Path;
use uuid::Uuid;

pub(super) const ROOT: &str = "/game-installations";

/// Old runners do not enforce package policy, even when the image name matches.
#[derive(Debug)]
pub(crate) struct IncompatibleRunner;

impl std::fmt::Display for IncompatibleRunner {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("select a runner that supports managed installations")
    }
}

impl std::error::Error for IncompatibleRunner {}

fn supports(image: &bollard::models::ImageInspect, key: &str) -> bool {
    image
        .config
        .as_ref()
        .and_then(|c| c.labels.as_ref())
        .and_then(|values| values.get(key))
        .is_some_and(|v| v == "1")
}

pub(super) fn casc_runner(image: bollard::models::ImageInspect) -> Result<String> {
    ensure!(
        supports(&image, "dev.streamarr.installations.casc"),
        IncompatibleRunner
    );
    image
        .id
        .filter(|s| super::docker::valid_digest(s))
        .context("Missing image identity")
}

fn require_contract(
    image: &bollard::models::ImageInspect,
    proton: bool,
    private_data: bool,
) -> Result<()> {
    ensure!(
        supports(image, "dev.streamarr.installations.version")
            && (!proton || supports(image, "dev.streamarr.installations.proton"))
            && (!private_data || supports(image, "dev.streamarr.installations.private-data")),
        IncompatibleRunner
    );
    Ok(())
}

fn checked_proton(env: &std::collections::HashMap<String, String>) -> bool {
    let digest = |key: &str| env.get(key).is_some_and(|v| super::packages::valid_key(v));
    let numeric = |s: &str| (1..=4).contains(&s.len()) && s.bytes().all(|c| c.is_ascii_digit());
    env.get("STREAMARR_GE_PROTON").is_some_and(|v| v == "1")
        && env
            .get("STREAMARR_PROTON_VERSION")
            .and_then(|v| v.split_once('-'))
            .is_some_and(|(a, b)| numeric(a) && numeric(b))
        && digest("STREAMARR_PROTON_PACKAGE")
        && digest("STREAMARR_RUNTIME_PACKAGE")
        && env["STREAMARR_PROTON_PACKAGE"] != env["STREAMARR_RUNTIME_PACKAGE"]
        && env
            .get("GAME_EXE")
            .is_some_and(|v| v.to_ascii_lowercase().ends_with(".exe"))
}

/// Recover actual bind users after losing a launch acknowledgement or restarting
/// the compositor. Setup/test owners never have access to player profiles.
#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct MountedBuild {
    pub session_id: String,
    pub user_id: String,
    pub build_attempt: Uuid,
}

impl MountedBuild {
    pub fn from_workload(build: &Build, session_id: &str, user: &str) -> Self {
        Self {
            session_id: session_id.to_string(),
            user_id: user.to_string(),
            build_attempt: build.attempt,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub(crate) enum Phase {
    Setup,
    Test,
    Play,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Build {
    pub attempt: Uuid,
    pub phase: Phase,
    pub stamp: String,
    pub runner_pin: Option<String>,
    pub grant: Option<Uuid>,
    #[serde(default)]
    pub seconds: u32,
    #[serde(default)]
    pub private_data: bool,
}

impl Build {
    pub fn private(&self) -> bool {
        self.phase != Phase::Play
    }

    pub fn scope(&self) -> String {
        format!("coordinator:build:{}", self.attempt)
    }

    pub fn check(&self, req: &LaunchRequest) -> Result<()> {
        ensure!(
            self.stamp.len() == 64 && self.stamp.bytes().all(|c| c.is_ascii_hexdigit()),
            "Invalid version"
        );
        ensure!(
            req.fresh && req.app_mounts.as_ref().is_none_or(Vec::is_empty),
            "A managed build cannot add binds or replace a session"
        );
        let target = req.docker_image.as_deref().context("Missing runner")?;
        self.runner_reference(target)?;
        ensure!(
            matches!(
                repository(target),
                "ghcr.io/luebke-dev/streamarr-runner-linux"
                    | "ghcr.io/luebke-dev/streamarr-runner-wine"
            ),
            "Managed builds need a built-in PC runner"
        );
        ensure!(
            req.runtime_profile.as_deref() == Some("gow-app"),
            "Invalid managed profile"
        );
        let guest = req.app_id.as_deref().is_some_and(guest_home);
        ensure!(
            self.phase != Phase::Setup || !self.private_data,
            "Private data is scoped to a player profile"
        );
        ensure!(
            self.grant.is_none() && self.seconds == 0
                || self.phase == Phase::Setup
                    && self.grant.is_some()
                    && (1..=10800).contains(&self.seconds),
            "Invalid setup grant"
        );
        if self.private() {
            ensure!(
                guest && req.controllers.unwrap_or(1) == 1,
                "Setup and verification require a disposable restricted profile"
            );
        }
        let env = req.app_env.as_ref().context("Missing game target")?;
        // A temporary test profile has an owner bound to this exact build.
        // A disposable Couch Play profile does not receive the Valve policy.
        let proton = req.valve_apparmor;
        let wine = env.contains_key("STREAMARR_WINE_VERSION");
        ensure!(
            super::packages::valid_wine(Some(target), env),
            "Invalid managed Wine package"
        );
        ensure!(
            !proton
                || (repository(target) == "ghcr.io/luebke-dev/streamarr-runner-linux"
                    && (self.private() || !guest)
                    && checked_proton(env)),
            "Invalid managed GE-Proton sandbox"
        );
        // A verified draft cannot bootstrap launchers or see their inventories.
        ensure!(
            env.iter().all(|(k, v)| match k.as_str() {
                "GAME_EXE" | "GAME_WORKING_DIR" => true,
                "STREAMARR_GE_PROTON" | "STREAMARR_PROTON_VERSION" | "STREAMARR_PROTON_PACKAGE" =>
                    proton,
                "STREAMARR_WINE_VERSION" => wine,
                "STREAMARR_RUNTIME_PACKAGE" => proton || wine,
                "GAME_ARGS" => v.len() <= 4096,
                "DXVK_FRAME_RATE" =>
                    self.phase != Phase::Setup && v.parse::<u16>().is_ok_and(|n| n <= 500),
                "DXVK_ENABLE_NVAPI" | "WINEESYNC" | "WINEFSYNC" =>
                    self.phase != Phase::Setup && matches!(v.as_str(), "0" | "1"),
                "STREAMARR_MOD_GENERATION" =>
                    self.phase == Phase::Play && !guest && v.parse::<Uuid>().is_ok(),
                _ => false,
            }),
            "Invalid managed profile environment"
        );
        let root = if self.phase == Phase::Setup {
            "/streamarr/package/".to_owned()
        } else {
            format!("/streamarr/builds/{}/", self.attempt)
        };
        let cwd = env
            .get("GAME_WORKING_DIR")
            .context("Missing working directory")?;
        ensure!(
            cwd == root.trim_end_matches('/')
                || cwd
                    .strip_prefix(&root)
                    .is_some_and(|s| s.split('/').all(|c| !matches!(c, "" | "." | ".."))),
            "Invalid managed working directory"
        );
        let exe = env.get("GAME_EXE").context("Missing executable")?;
        let relative = exe
            .strip_prefix(&root)
            .context("Executable outside the managed application")?;
        ensure!(
            !relative.is_empty() && relative.split('/').all(|c| !matches!(c, "" | "." | "..")),
            "Unsafe executable"
        );
        Ok(())
    }

    fn runner_reference(&self, image: &str) -> Result<String> {
        use super::docker::valid_digest;
        let Some(pin) = self.runner_pin.as_deref() else {
            ensure!(self.private(), "Missing tested runner");
            return Ok(image.to_owned());
        };
        if let Some(digest) = pin.strip_prefix("local-") {
            ensure!(
                valid_digest(digest) && !image.contains('@'),
                "Invalid local runner pin"
            );
            return Ok(image.to_owned());
        }
        ensure!(valid_digest(pin), "Invalid registry runner pin");
        if let Some((_, current)) = image.split_once('@') {
            ensure!(pin == current, "Configured runner digest changed");
        }
        Ok(format!("{}@{pin}", repository(image)))
    }

    /// Keep a test and its subsequent launches on exactly the same runtime.
    /// A tag may move between inspect and create. Always create by local ID.
    pub(super) async fn resolve_runner(
        &self,
        docker: &bollard::Docker,
        image: &str,
        proton: bool,
    ) -> Result<(String, String)> {
        use super::docker::{ensure_image, valid_digest};
        let reference = self.runner_reference(image)?;
        let local = self
            .runner_pin
            .as_deref()
            .is_some_and(|s| s.starts_with("local-"));
        ensure_image(docker, &reference, !local).await?;
        let info = docker.inspect_image(&reference).await?;
        require_contract(&info, proton, self.private_data)?;
        let id = info
            .id
            .filter(|s| valid_digest(s))
            .context("Missing image identity")?;
        let pin = if let Some((_, digest)) = reference.split_once('@') {
            ensure!(valid_digest(digest), "Missing manifest digest");
            digest.to_owned()
        } else if local {
            ensure!(
                self.runner_pin == Some(format!("local-{id}")),
                "Local runner has changed"
            );
            format!("local-{id}")
        } else {
            info.repo_digests
                .iter()
                .flatten()
                .filter_map(|s| s.split_once('@'))
                .filter(|(name, digest)| *name == repository(image) && valid_digest(digest))
                .map(|(_, digest)| digest.to_owned())
                .min()
                .unwrap_or_else(|| format!("local-{id}"))
        };
        Ok((id, pin))
    }

    pub fn check_owner(&self, owner: &str) -> Result<()> {
        if self.private() {
            ensure!(
                owner == format!("setup-{}", self.attempt.simple()),
                "Installer sessions have a dedicated owner"
            );
        } else {
            ensure!(
                owner.parse::<Uuid>().is_ok(),
                "A managed game requires a player"
            );
        }
        Ok(())
    }

    pub fn binds(&self, local: &Path, host: &str) -> Result<Vec<String>> {
        let subdir = if self.phase == Phase::Setup {
            "jobs"
        } else {
            "versions"
        };
        let base = format!("{subdir}/{}", self.attempt);
        let path = local.join(&base);
        let check = |p: &Path| -> Result<()> {
            ensure!(
                p.symlink_metadata()?.is_dir() && p.canonicalize()? == p,
                "Invalid managed directory"
            );
            Ok(())
        };
        check(&path)?;
        let marker = path.join("ready");
        let info = marker.symlink_metadata()?;
        ensure!(
            info.is_file() && info.len() == 64 && std::fs::read_to_string(marker)? == self.stamp,
            "Build not present on this host"
        );
        let mut binds = Vec::new();
        let mut mount = |folder: &str, dest: &str, mode: &str| -> Result<()> {
            check(&path.join(folder))?;
            binds.push(format!("{host}/{base}/{folder}:{dest}:{mode}"));
            Ok(())
        };
        let setup = self.phase == Phase::Setup;
        if setup {
            mount("input", "/streamarr/package", "ro")?;
            mount("reports", "/streamarr/reports", "rw")?;
        }
        mount("control", "/streamarr/control", "ro")?;
        mount(
            "files",
            &format!("/streamarr/builds/{}", self.attempt),
            if setup { "rw" } else { "ro" },
        )?;
        Ok(binds)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, os::unix::fs::symlink};

    #[test]
    fn an_old_runner_must_not_silently_run_the_installer_as_a_regular_game() {
        for version in [None, Some("0"), Some("1"), Some("future")] {
            let info = serde_json::from_value(serde_json::json!({
                "Config": {"Labels": version.map(|v|serde_json::json!({"dev.streamarr.installations.version":v}))}
            })).unwrap();
            assert_eq!(
                require_contract(&info, false, false).is_ok(),
                version == Some("1")
            );
            assert!(require_contract(&info, true, false).is_err());
            assert!(require_contract(&info, false, true).is_err());
        }
    }

    #[test]
    fn casc_needs_its_own_contract_and_an_immutable_image_id() {
        let id = format!("sha256:{}", "a".repeat(64));
        let inspect = |id: &str, version: &str| {
            serde_json::from_value(serde_json::json!({
                "Id": id, "Config": {"Labels": {"dev.streamarr.installations.casc": version}}
            }))
            .unwrap()
        };
        assert!(casc_runner(inspect(&id, "0")).is_err());
        assert!(casc_runner(inspect("latest", "1")).is_err());
        assert_eq!(casc_runner(inspect(&id, "1")).unwrap(), id);
    }

    #[test]
    fn private_data_capability_does_not_imply_proton_support() {
        let info = serde_json::from_value(serde_json::json!({
            "Config": {"Labels": {
                "dev.streamarr.installations.version": "1",
                "dev.streamarr.installations.private-data": "1"
            }}
        }))
        .unwrap();
        require_contract(&info, false, true).unwrap();
        assert!(require_contract(&info, true, true).is_err());
    }

    #[test]
    fn only_digest_pins_of_the_selected_runner_can_follow_a_successful_test() {
        let mut b = Build {
            attempt: Uuid::new_v4(),
            phase: Phase::Play,
            stamp: "f".repeat(64),
            runner_pin: None,
            grant: None,
            seconds: 0,
            private_data: false,
        };
        let repo = "ghcr.io/luebke-dev/streamarr-runner-linux";
        let tag = format!("{repo}:main");
        assert!(b.runner_reference(&tag).is_err());
        let approved = format!("sha256:{}", "d".repeat(64));
        b.runner_pin = Some(approved.clone());
        assert_eq!(
            b.runner_reference(&tag).unwrap(),
            format!("{repo}@{approved}")
        );
        assert!(b
            .runner_reference(&format!("{repo}@sha256:{}", "e".repeat(64)))
            .is_err());
        b.runner_pin = Some(format!("local-{approved}"));
        assert_eq!(b.runner_reference(&tag).unwrap(), tag);
        b.runner_pin = Some("unrelated:main".into());
        assert!(b.runner_reference(&tag).is_err());
    }

    #[test]
    fn only_a_matching_staged_build_can_write_and_versions_cannot_see_input() {
        let attempt = Uuid::new_v4();
        let root = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(attempt.to_string());
        let job = root.join(format!("jobs/{attempt}"));
        let version = root.join(format!("versions/{attempt}"));
        let mut request = Build {
            attempt,
            phase: Phase::Setup,
            stamp: "a".repeat(64),
            runner_pin: None,
            grant: None,
            seconds: 0,
            private_data: false,
        };
        for dir in ["input", "control", "files", "reports"] {
            fs::create_dir_all(job.join(dir)).unwrap();
        }
        assert!(request.binds(&root, "/host").is_err());
        fs::write(job.join("ready"), &request.stamp).unwrap();
        let list = request.binds(&root, "/host").unwrap();
        assert_eq!(list.len(), 4);
        assert!(
            list[0].ends_with("package:ro")
                && list[1].ends_with("reports:rw")
                && list[2].ends_with("control:ro")
                && list[3].ends_with(":rw")
        );
        assert!(request.check_owner(&attempt.to_string()).is_err());
        assert!(request
            .check_owner(&format!("setup-{}", attempt.simple()))
            .is_ok());
        request.phase = Phase::Test;
        assert!(request.binds(&root, "/host").is_err());
        fs::create_dir_all(version.join("control")).unwrap();
        fs::write(version.join("ready"), &request.stamp).unwrap();
        symlink(&job, version.join("files")).unwrap();
        assert!(request.binds(&root, "/host").is_err());
        fs::remove_file(version.join("files")).unwrap();
        fs::create_dir(version.join("files")).unwrap();
        for phase in [Phase::Test, Phase::Play] {
            request.phase = phase;
            let list = request.binds(&root, "/host").unwrap();
            assert_eq!(list.len(), 2);
            assert!(list.iter().all(|bind| bind.ends_with(":ro")));
        }
        request.stamp = "b".repeat(64);
        assert!(request.binds(&root, "/host").is_err());
        fs::remove_dir_all(&root).unwrap();
    }
}
