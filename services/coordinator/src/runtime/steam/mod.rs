//! Optional Docker policy for Valve's nested pressure-vessel sandbox.
//! seccomp.json is adapted from Moby v26.1.5 profiles/seccomp/default.json
//! (Apache-2.0, see LICENSE). Additional rules are the final three entries.
//! The operator opts in for managed Steam and per-game GE-Proton launches. Neither request
//! data nor the game image can supply a profile, file name or policy value.

use super::{control::game::repository, inventory, workload::ContainerConfig};
use anyhow::{ensure, Result};
use bollard::models::{HostConfig, SystemInfo};

const LINUX_RUNNER: &str = "ghcr.io/luebke-dev/streamarr-runner-linux";

pub(super) fn permitted() -> bool {
    std::env::var("COORDINATOR_VALVE_SANDBOX").as_deref() == Ok("apparmor")
}

pub(super) fn requested(app: &ContainerConfig, allowed: bool) -> Result<bool> {
    if !app.valve_apparmor {
        return Ok(false);
    }
    ensure!(allowed, "The host has not enabled the Valve sandbox");
    let setup = app
        .build
        .as_ref()
        .is_some_and(|b| b.private() && b.check_owner(&app.owner_sub).is_ok());
    ensure!(
        repository(&app.image) == LINUX_RUNNER && (!app.temporary() || setup),
        "Unsupported Valve sandbox target"
    );
    let binding = inventory::keys(app)?;
    let value = |key: &str| {
        app.env
            .iter()
            .filter_map(|s| s.split_once('='))
            .find_map(|(k, v)| (k == key).then_some(v))
    };
    match value("STREAMARR_LAUNCHER") {
        Some("steam") if binding.is_some() && app.build.is_none() && !app.temporary() => Ok(true),
        None if binding.is_none() && value("STREAMARR_GE_PROTON") == Some("1") => {
            // A standalone program must have a per-game home and both server packages.
            let game = app
                .app_id
                .as_deref()
                .and_then(|id| id.strip_prefix(app.owner_sub.as_str()))
                .and_then(|id| id.strip_prefix('-'));
            let packages = super::packages::requested(&app.env)?;
            ensure!(
                ((setup && app.temporary() && app.mounts.is_empty())
                    || (!app.temporary()
                        && app.owner_sub.parse::<uuid::Uuid>().is_ok()
                        && game.is_some_and(|id| id.parse::<uuid::Uuid>().is_ok())))
                    && value("GAME_EXE").is_some_and(
                        |v| v.starts_with('/') && v.to_ascii_lowercase().ends_with(".exe")
                    )
                    && packages.iter().any(|p| p.slot == "proton")
                    && packages.iter().any(|p| p.slot == "runtime"),
                "Invalid standalone GE-Proton configuration"
            );
            Ok(true)
        }
        _ => anyhow::bail!("The Valve sandbox requires a managed Steam or GE-Proton game"),
    }
}

pub(super) fn supported(engine: &SystemInfo) -> bool {
    ["name=apparmor", "name=seccomp"].iter().all(|name| {
        engine
            .security_options
            .as_ref()
            .is_some_and(|options| options.iter().any(|s| s.split(',').next() == Some(*name)))
    })
}

pub(super) fn confine(host: &mut HostConfig, engine: Option<&SystemInfo>) -> Result<()> {
    ensure!(
        engine.is_some_and(supported),
        "Valve sandbox needs AppArmor and seccomp"
    );
    // No capabilities in the parent user namespace. Mounts are possible
    // only in the nested namespace and remain filtered by AppArmor there.
    host.cap_drop = Some(vec!["ALL".into()]);
    let options = host.security_opt.get_or_insert_default();
    options.push("apparmor=streamarr-steam".into());
    options.push(format!("seccomp={}", include_str!("seccomp.json")));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use uuid::Uuid;

    #[test]
    fn only_a_managed_official_steam_binding_can_select_the_policy() {
        let binding = format!("STREAMARR_LAUNCHER_BINDING={}", Uuid::new_v4());
        let mut app = ContainerConfig {
            gpu: None,
            runner_limits: Default::default(),
            build: None,
            valve_apparmor: false,
            title: "Steam".into(),
            image: format!("{LINUX_RUNNER}:dev"),
            env: vec!["STREAMARR_LAUNCHER=steam".to_owned(), binding],
            mounts: vec![],
            app_id: None,
            owner_sub: Uuid::new_v4().to_string(),
        };
        assert!(!requested(&app, true).unwrap());
        app.valve_apparmor = true;
        assert!(requested(&app, false).is_err());
        assert!(requested(&app, true).unwrap());
        app.app_id = Some(format!("guest:{}", Uuid::new_v4().simple()));
        assert!(requested(&app, true).is_err());
        app.app_id = None;
        app.image = format!("{LINUX_RUNNER}-other:dev");
        assert!(requested(&app, true).is_err());
        app.image = format!("{LINUX_RUNNER}@sha256:{}", "a".repeat(64));
        app.env[0] = "STREAMARR_LAUNCHER=itchio".into();
        assert!(requested(&app, true).is_err());
        app.env = vec!["STREAMARR_LAUNCHER=steam".into()];
        assert!(requested(&app, true).is_err());

        app.env = vec![
            "STREAMARR_GE_PROTON=1".into(),
            "GAME_EXE=/games/demo.EXE".into(),
            format!("STREAMARR_PROTON_PACKAGE={}", "b".repeat(64)),
            format!("STREAMARR_RUNTIME_PACKAGE={}", "c".repeat(64)),
        ];
        assert!(requested(&app, true).is_err());
        app.app_id = Some(format!("{}-{}", app.owner_sub, Uuid::new_v4()));
        assert!(requested(&app, true).unwrap());
        assert!(requested(&app, false).is_err());
        app.env.pop();
        assert!(requested(&app, true).is_err());
    }

    #[test]
    fn steam_keeps_mandatory_controls_and_drops_all_capabilities() {
        let mut host = HostConfig {
            security_opt: Some(vec!["no-new-privileges".into()]),
            ..Default::default()
        };
        assert!(confine(&mut host, None).is_err());
        let mut engine = SystemInfo {
            security_options: Some(vec!["name=seccomp,profile=builtin".into()]),
            ..Default::default()
        };
        assert!(confine(&mut host, Some(&engine)).is_err());
        engine
            .security_options
            .as_mut()
            .unwrap()
            .push("name=apparmor".into());
        confine(&mut host, Some(&engine)).unwrap();
        assert!(host.cap_add.is_none());
        assert_eq!(host.cap_drop.unwrap(), ["ALL"]);
        let options = host.security_opt.unwrap();
        assert_eq!(
            options[..2],
            ["no-new-privileges", "apparmor=streamarr-steam"]
        );
        let policy: serde_json::Value =
            serde_json::from_str(options[2].strip_prefix("seccomp=").unwrap()).unwrap();
        assert_eq!(policy["defaultAction"], "SCMP_ACT_ERRNO");
    }
}
