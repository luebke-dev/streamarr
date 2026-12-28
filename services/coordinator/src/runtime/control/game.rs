//! Resolve every guest resource again on the Docker side of the boundary.
//! The caller can identify a session, never supply Docker's HostConfig.
use super::assigned_gpu;
use crate::{
    config::{runner::RunnerSettings, runtime_policy},
    input::virtual_pad::pad_name,
    runtime::{
        docker::validate_directory,
        launch::{
            build_container_config, validate_image_registry, validate_launch_request, LaunchRequest,
        },
        sockets::{check_display, check_session_id, session_socket_dir},
        workload::{ContainerConfig, ContainerSession},
    },
    stream::pulse::sink_name,
};
use anyhow::{ensure, Context, Result};
use bollard::models::{ContainerInspectResponse, MountPoint, MountPointTypeEnum};
use serde::{Deserialize, Serialize};
use std::{fs, os::unix::fs::FileTypeExt, path::Path};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct GameLaunch {
    id: String,
    owner: String,
    display: Option<String>,
    pads: Vec<String>,
    gpu: Option<String>,
    sway: bool,
    request: LaunchRequest,
}

impl GameLaunch {
    pub(super) fn new(
        app: &ContainerConfig,
        session: &ContainerSession,
        request: &LaunchRequest,
    ) -> Self {
        let mut request = request.clone();
        request.docker_image = Some(app.image.clone());
        Self {
            id: session.session_id.clone(),
            owner: app.owner_sub.clone(),
            display: session.wayland_display.clone(),
            pads: session.pad_devices.clone(),
            gpu: app.gpu.as_ref().map(|g| g.id.clone()),
            sway: app.env.iter().any(|e| e == "RUN_SWAY=1"),
            request,
        }
    }
}

pub(in crate::runtime) struct Policy {
    defaults: RunnerSettings,
    registries: Vec<String>,
    repositories: Vec<String>,
    prefixes: Vec<String>,
    roots: Vec<MountPoint>,
    pub(in crate::runtime) sockets: String,
    pub(in crate::runtime) state: String,
    local_sockets: String,
}

// The inspected mounts, not the requesting process, decide which host
// directories provide the socket tree and the persistent application homes.
fn host_source(roots: &[MountPoint], path: &str) -> Result<String> {
    let source = roots
        .iter()
        .find(|m| m.destination.as_deref() == Some(path) && m.typ == Some(MountPointTypeEnum::BIND))
        .and_then(|m| m.source.as_deref())
        .context("Runtime needs a dedicated game bind mount")?;
    ensure!(
        source.starts_with('/') && source != "/" && !source.contains(':'),
        "Invalid game root"
    );
    Ok(source.into())
}

pub(in crate::runtime) fn repository(image: &str) -> &str {
    let reference = image.split('@').next().unwrap_or_default();
    match reference.rsplit_once(':') {
        Some((path, tag)) if !tag.contains('/') => path,
        _ => reference,
    }
}

fn approved_image(image: &str, default: &str, extra: &[String]) -> bool {
    let name = repository(image);
    // A project may publish multiple tags. Neither subprojects nor
    // repositories under a different organization inherit that trust.
    name == repository(default)
        || name
            .strip_prefix("ghcr.io/games-on-whales/")
            .is_some_and(|s| !s.contains('/'))
        || name
            .strip_prefix("ghcr.io/luebke-dev/streamarr-")
            .is_some_and(|s| {
                matches!(
                    s,
                    "runner-linux"
                        | "runner-wine"
                        | "retro"
                        | "ps5"
                        | "switch"
                        | "switch2"
                        | "xvalkyrie"
                )
            })
        || extra.iter().any(|r| r == name)
}

impl Policy {
    pub(in crate::runtime) fn build_binds(&self, app: &ContainerConfig) -> Result<Vec<String>> {
        let Some(build) = &app.build else {
            return Ok(Vec::new());
        };
        use crate::runtime::installation::ROOT;
        build.check_owner(&app.owner_sub)?;
        build.binds(Path::new(ROOT), &host_source(&self.roots, ROOT)?)
    }

    pub(in crate::runtime) fn package_binds(&self, app: &ContainerConfig) -> Result<Vec<String>> {
        use crate::runtime::packages::{requested, MOUNT};
        requested(&app.env)?
            .into_iter()
            .map(|package| {
                let cache = host_source(&self.roots, "/cache")?;
                validate_directory(&format!("/cache/{}", package.directory))?;
                Ok(format!(
                    "{cache}/{}:{MOUNT}/{}:ro",
                    package.directory, package.slot
                ))
            })
            .collect()
    }

    pub(super) fn discover(info: &ContainerInspectResponse) -> Result<Self> {
        let defaults = RunnerSettings::from_env();
        let (registries, prefixes) = runtime_policy(&defaults);
        let repositories = std::env::var("COORDINATOR_ALLOWED_GAME_REPOSITORIES")
            .unwrap_or_default()
            .split(',')
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .collect();
        let roots = info.mounts.clone().unwrap_or_default();
        let local_sockets =
            std::env::var("XDG_RUNTIME_DIR").unwrap_or_else(|_| "/run/coordinator".into());
        let local_state =
            std::env::var("COORDINATOR_STATE_DIR").unwrap_or_else(|_| "/state/coordinator".into());
        let sockets = host_source(&roots, &local_sockets)?;
        let profiles = host_source(&roots, &format!("{local_state}/apps_state"))?;
        let state = profiles
            .strip_suffix("/apps_state")
            .filter(|p| !p.is_empty())
            .context("Game data needs a dedicated apps_state directory")?
            .into();
        Ok(Self {
            defaults,
            registries,
            repositories,
            prefixes,
            roots,
            sockets,
            state,
            local_sockets,
        })
    }

    pub(super) fn resolve(&self, job: GameLaunch) -> Result<(ContainerConfig, ContainerSession)> {
        check_session_id(&job.id)?;
        ensure!(
            (1..=160).contains(&job.owner.len())
                && job
                    .owner
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_')),
            "Invalid session owner"
        );
        let launch = validate_launch_request(&job.request)
            .map_err(|_| anyhow::anyhow!("Invalid game profile"))?;
        ensure!(
            job.display.is_some() == launch.start_compositor,
            "Inconsistent Wayland session"
        );
        if let Some(display) = &job.display {
            check_display(display)?;
        }
        ensure!(
            job.pads.len() <= launch.controllers as usize * 2,
            "Too many gamepad nodes"
        );
        let mut settings = self.defaults.clone();
        settings.gow_compositor = if job.sway { "sway" } else { "gamescope" }.into();
        let mut app = build_container_config(&settings, &self.prefixes, &launch, &job.owner)
            .map_err(|_| anyhow::anyhow!("Rejected game mounts"))?
            .context("Missing container profile")?;
        ensure!(
            validate_image_registry(&app.image, &self.registries).is_ok()
                && approved_image(&app.image, &settings.gow_image, &self.repositories),
            "Unapproved game image"
        );
        app.gpu = assigned_gpu(job.gpu.as_deref())?;
        ensure!(
            app.gpu.as_ref().is_none_or(|g| g.roles.contains(&"gaming")),
            "Not a game GPU"
        );
        let session = ContainerSession {
            audio_sink: launch.start_audio.then(|| sink_name(&job.id)),
            session_id: job.id,
            pad_devices: job.pads,
            wayland_display: job.display,
            width: launch.width,
            height: launch.height,
            fps: launch.fps,
        };
        Ok((app, session))
    }

    // Repeat filesystem checks after image pulls. Only an operator may
    // grant a writable game data mount. Libraries stay read-only.
    pub(in crate::runtime) fn check_resources(
        &self,
        app: &ContainerConfig,
        session: &ContainerSession,
    ) -> Result<()> {
        let local = session_socket_dir(&self.local_sockets, &session.session_id);
        validate_directory(&local)?;
        let socket = |name: &str| -> Result<()> {
            let path = Path::new(&local).join(name);
            ensure!(
                path.canonicalize()? == path && path.symlink_metadata()?.file_type().is_socket(),
                "Missing private session socket"
            );
            Ok(())
        };
        if let Some(display) = &session.wayland_display {
            socket(display)?;
        }
        if session.audio_sink.is_some() {
            socket("pulse/native")?;
        }
        for device in &session.pad_devices {
            check_pad(Path::new("/sys"), device, &session.session_id)?;
        }
        if !session.pad_devices.is_empty() {
            validate_directory(&format!("{local}/udev"))?;
        }
        self.build_binds(app)?;
        for bind in &app.mounts {
            let mut fields = bind.split(':');
            let host = fields.next().context("Missing bind source")?;
            let ro = fields.nth(1) == Some("ro");
            check_mirror(&self.roots, host, ro)?;
        }
        Ok(())
    }
}

fn check_mirror(roots: &[MountPoint], host: &str, ro: bool) -> Result<()> {
    for root in roots {
        let (Some(source), Some(target)) = (root.source.as_deref(), root.destination.as_deref())
        else {
            continue;
        };
        if root.typ != Some(MountPointTypeEnum::BIND) || source == "/" || !source.starts_with('/') {
            continue;
        }
        let Ok(tail) = Path::new(host).strip_prefix(source) else {
            continue;
        };
        let library = target == "/library" || target.starts_with("/library/");
        if !library && !target.starts_with("/game-mounts/") {
            continue;
        }
        ensure!(
            ro || (!library && root.rw == Some(true)),
            "Game data must be read-only"
        );
        let path = Path::new(target).join(tail);
        ensure!(
            path.canonicalize()? == path && (path.is_dir() || path.is_file()),
            "Unsafe game data path"
        );
        return Ok(());
    }
    anyhow::bail!("Game data must be mounted on the runtime")
}

fn check_pad(sys: &Path, path: &str, session: &str) -> Result<()> {
    let name = path
        .strip_prefix("/dev/input/")
        .context("Unexpected gamepad path")?;
    let number = name
        .strip_prefix("event")
        .or_else(|| name.strip_prefix("js"))
        .context("Unexpected gamepad node")?;
    ensure!(
        !number.is_empty() && number.bytes().all(|c| c.is_ascii_digit()),
        "Invalid gamepad node"
    );
    let device = sys
        .join("class/input")
        .join(name)
        .join("device")
        .canonicalize()?;
    ensure!(
        device.starts_with(sys.join("devices/virtual/input"))
            && fs::read_to_string(device.join("name"))?.trim() == pad_name(session),
        "Gamepad does not belong to this session"
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    fn test_policy() -> Policy {
        Policy {
            defaults: crate::config::runner::test_config(),
            registries: vec!["ghcr.io".into()],
            repositories: vec![],
            prefixes: vec![],
            roots: vec![],
            sockets: "/session-sockets".into(),
            state: "/guest".into(),
            local_sockets: "/session-sockets".into(),
        }
    }

    fn setup() -> GameLaunch {
        let mut request: LaunchRequest =
            serde_json::from_str(include_str!("fixtures/setup.json")).unwrap();
        // Just like handle_launch, resolve the server's GPU preference
        // before passing a concrete device to the isolated broker.
        let card =
            crate::media::gpu::game_device(request.render_node.as_deref().unwrap(), &[]).unwrap();
        assert!(card.is_none());
        request.render_node = Some("software".into());
        let owner = format!("setup-{}", request.build.as_ref().unwrap().attempt.simple());
        GameLaunch {
            request,
            owner,
            id: "1111222233334444".into(),
            display: Some("wayland-7".into()),
            pads: vec![],
            gpu: None,
            sway: true,
        }
    }

    #[test]
    fn broker_accepts_the_server_setup_request_without_any_player_or_external_mounts() {
        let policy = test_policy();
        let (app, session) = policy.resolve(setup()).unwrap();
        let build = app.build.as_ref().unwrap();
        assert!(build.private());
        assert!(app.temporary() && app.home().is_none());
        assert!(app.mounts.is_empty() && policy.package_binds(&app).unwrap().is_empty());
        assert!(
            policy.build_binds(&app).is_err(),
            "build storage was not granted"
        );
        let env = crate::runtime::workload::build_container_env(&app, &session, "/tmp/sockets");
        for key in [
            "STREAMARR_BUILD_PHASE=setup",
            "STREAMARR_BUILD_INSTANCE=1111222233334444",
            &format!("STREAMARR_BUILD_TARGET=/streamarr/builds/{}", build.attempt),
            "GAME_EXE=/streamarr/package/Setup.exe",
            "GAME_ARGS=",
        ] {
            assert!(env.iter().any(|e| e == key), "missing contract value {key}");
        }
        let round_trip = GameLaunch::new(&app, &session, &setup().request);
        assert!(policy.resolve(round_trip).unwrap().0.temporary());
    }

    #[test]
    fn managed_wine_requires_a_matching_runner_and_a_single_versioned_runtime() {
        let policy = test_policy();
        let (bundled, _) = policy.resolve(setup()).unwrap();
        assert!(bundled.runner_args().is_none());
        let pinned = || {
            let mut job = setup();
            let env = job.request.app_env.as_mut().unwrap();
            env.insert("STREAMARR_WINE_VERSION".into(), "11.16-staging".into());
            env.insert("STREAMARR_RUNTIME_PACKAGE".into(), "a".repeat(64));
            job
        };
        let (app, _) = policy.resolve(pinned()).unwrap();
        assert_eq!(app.runner_args().unwrap(), ["wine-pinned"]);
        assert!(!app.valve_apparmor);
        let mut wrong = pinned();
        wrong.request.docker_image = Some("ghcr.io/luebke-dev/streamarr-runner-linux:dev".into());
        assert!(policy.resolve(wrong).is_err());
        for key in ["STREAMARR_WINE_VERSION", "STREAMARR_RUNTIME_PACKAGE"] {
            let mut job = pinned();
            job.request.app_env.as_mut().unwrap().remove(key);
            assert!(policy.resolve(job).is_err());
        }
        for (k, v) in [
            ("STREAMARR_WINE_VERSION", "../wine"),
            ("STREAMARR_WINE_VERSION", "latest"),
            ("STREAMARR_RUNTIME_PACKAGE", "../../cache"),
            ("STREAMARR_PROTON_PACKAGE", &"f".repeat(64)),
            ("STREAMARR_GE_PROTON", "1"),
            ("PATH", "/other/bin"),
        ] {
            let mut job = pinned();
            job.request
                .app_env
                .as_mut()
                .unwrap()
                .insert(k.into(), v.into());
            assert!(policy.resolve(job).is_err(), "accepted {k}");
        }
    }

    fn proton_job() -> GameLaunch {
        let mut job = setup();
        job.request.docker_image = Some("ghcr.io/luebke-dev/streamarr-runner-linux:dev".into());
        job.request.valve_apparmor = true;
        let env = job.request.app_env.as_mut().unwrap();
        env.insert("STREAMARR_GE_PROTON".into(), "1".into());
        env.insert("STREAMARR_PROTON_VERSION".into(), "11-20".into());
        env.insert("STREAMARR_PROTON_PACKAGE".into(), "a".repeat(64));
        env.insert("STREAMARR_RUNTIME_PACKAGE".into(), "b".repeat(64));
        job
    }

    #[test]
    fn managed_proton_uses_only_the_signed_install_identity_and_two_pinned_packages() {
        use crate::runtime::steam::requested;
        let policy = test_policy();
        let (mut app, _) = policy.resolve(proton_job()).unwrap();
        assert!(app.temporary() && app.home().is_none());
        assert!(requested(&app, true).unwrap());
        assert!(requested(&app, false).is_err());
        app.owner_sub = uuid::Uuid::new_v4().to_string();
        assert!(requested(&app, true).is_err());
        let mut without = proton_job();
        without.request.valve_apparmor = false;
        assert!(policy.resolve(without).is_err());
        let mut wine = proton_job();
        wine.request.docker_image = setup().request.docker_image;
        assert!(policy.resolve(wine).is_err());
        for (k, v) in [
            ("GAME_EXE", "/streamarr/package/setup.bin"),
            ("STREAMARR_PROTON_VERSION", "latest"),
            ("STREAMARR_GE_PROTON", "0"),
            ("STREAMARR_RUNTIME_PACKAGE", "../../cache"),
            ("STREAMARR_PROTON_PACKAGE", ""),
            ("STREAMARR_LAUNCHER", "steam"),
            ("PROTONPATH", "/tmp/other"),
        ] {
            let mut job = proton_job();
            job.request
                .app_env
                .as_mut()
                .unwrap()
                .insert(k.into(), v.into());
            assert!(policy.resolve(job).is_err(), "accepted {k}");
        }
        let mut play = proton_job();
        let build = play.request.build.as_mut().unwrap();
        build.phase = crate::runtime::installation::Phase::Play;
        build.runner_pin = Some(format!("local-sha256:{}", "d".repeat(64)));
        let base = format!("/streamarr/builds/{}", build.attempt);
        let env = play.request.app_env.as_mut().unwrap();
        env.insert("GAME_EXE".into(), format!("{base}/play.exe"));
        env.insert("GAME_WORKING_DIR".into(), base);
        assert!(
            policy.resolve(play).is_err(),
            "Couch guests must keep the original sandbox"
        );
    }

    #[test]
    fn only_a_reviewed_workload_can_reach_the_broker() {
        let policy = test_policy();
        for (k, v) in [
            ("GAME_WORKING_DIR", "/home/retro"),
            ("GAME_EXE", "/streamarr/package/../builds/file"),
            ("STREAMARR_BUILD_TARGET", "/tmp"),
            ("STREAMARR_LAUNCHER", "steam"),
            ("STREAMARR_MOD_GENERATION", "invalid"),
            ("STREAMARR_GE_PROTON", "1"),
            ("STREAMARR_RUNNER_PACKAGE", "other"),
            ("RUN_SWAY", "1"),
        ] {
            let mut job = setup();
            job.request
                .app_env
                .as_mut()
                .unwrap()
                .insert(k.into(), v.into());
            assert!(policy.resolve(job).is_err(), "accepted {k}");
        }
        let mut job = setup();
        job.request.app_id = Some("player".into());
        assert!(policy.resolve(job).is_err());
    }

    #[test]
    fn operator_can_allow_an_exact_repository_without_opening_the_registry() {
        let image = "registry.example:5000/games/client:stable";
        let extra = ["registry.example:5000/games/custom".into()];
        let allowed = |s: &str| approved_image(s, image, &extra);
        assert!(allowed("registry.example:5000/games/client:next"));
        assert!(allowed("registry.example:5000/games/custom:latest"));
        assert!(!allowed(
            "ghcr.io/luebke-dev/streamarr-launcher-steam:stable"
        ));
        assert!(!allowed("ghcr.io/luebke-dev/streamarr-game-test:stable"));
        for key in [
            "runner-wine",
            "runner-linux",
            "retro",
            "switch",
            "ps5",
            "xvalkyrie",
        ] {
            assert!(allowed(&format!("ghcr.io/luebke-dev/streamarr-{key}:dev")));
        }
        assert!(!allowed("ghcr.io/luebke-dev/streamarr-runner-base:dev"));
        assert!(!allowed(
            "ghcr.io/luebke-dev/streamarr-runner-wine-extra:dev"
        ));
        assert!(!allowed("ghcr.io/unrelated/game:stable"));
        assert!(!allowed("ghcr.io/games-on-whales-other/steam:edge"));
        assert!(!allowed(
            "ghcr.io/luebke-dev/streamarr-game-test/nested:latest"
        ));
        assert!(!allowed("registry.example:5001/games/custom"));
        assert!(!allowed("registry.example:5000/games/other"));
    }

    #[test]
    fn session_can_only_receive_its_own_virtual_input_nodes() {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().simple().to_string());
        let pad = root.join("devices/virtual/input/input1");
        let node = root.join("class/input/event4");
        fs::create_dir_all(&pad).unwrap();
        fs::create_dir_all(&node).unwrap();
        symlink(&pad, node.join("device")).unwrap();
        fs::write(pad.join("name"), pad_name("alice")).unwrap();
        let event = "/dev/input/event4";
        assert!(check_pad(&root, event, "alice").is_ok());
        assert!(check_pad(&root, event, "bob").is_err());
        assert!(check_pad(&root, "/dev/input/event4/../event4", "alice").is_err());
        assert!(check_pad(&root, "/dev/uinput", "alice").is_err());
        let physical = root.join("devices/physical");
        fs::rename(&pad, &physical).unwrap();
        fs::remove_file(node.join("device")).unwrap();
        symlink(&physical, node.join("device")).unwrap();
        assert!(check_pad(&root, event, "alice").is_err());
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn approved_paths_require_a_library_or_an_explicit_operator_mount() {
        let mount = |target: &str| MountPoint {
            source: Some("/storage".into()),
            destination: Some(target.into()),
            typ: Some(MountPointTypeEnum::BIND),
            rw: Some(true),
            ..Default::default()
        };
        assert!(check_mirror(&[mount("/state/coordinator")], "/storage", true).is_err());
        assert!(check_mirror(&[mount("/library")], "/storage", false).is_err());
        assert!(check_mirror(&[mount("/library")], "/storage-also", true).is_err());
        assert!(host_source(&[mount("/library")], "/state/coordinator/apps_state").is_err());
    }
}
