//! Only the project release repository supplies desktop updates. No URLs, keys,
//! packages or installer paths are accepted from the webview or a media server.

use crate::AppState;
use base64::{engine::general_purpose::STANDARD, Engine};
use serde::{Deserialize, Serialize};
use std::time::Duration;
use streamarr_desktop_player::updater::{Channel, ServerVersions, UpdatePolicy, Version};
use tauri::{
    utils::{config::BundleType, platform::bundle_type},
    AppHandle, State,
};
use tauri_plugin_updater::{Update, UpdaterExt};
use tokio::sync::Mutex;

const RELEASES: &str = "https://api.github.com/repos/luebke-dev/streamarr/releases?per_page=100";
const DOWNLOADS: &str = "https://github.com/luebke-dev/streamarr/releases/download";
const TARGETS: &str = include_str!("../../update-targets.json");
const CHECK_TIMEOUT: Duration = Duration::from_secs(20);

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum UpdateError {
    Unsupported,
    Offline,
    RateLimit,
    ServerPolicy,
    InvalidRelease,
    Verification,
    Busy,
    NotReady,
    Install,
}

#[derive(Deserialize)]
struct GitHubRelease {
    tag_name: String,
    draft: bool,
    prerelease: bool,
    assets: Vec<Asset>,
}

#[derive(Deserialize)]
struct Asset {
    name: String,
    state: String,
}

fn latest<'a>(policy: &UpdatePolicy, releases: &'a [GitHubRelease]) -> Option<&'a str> {
    releases
        .iter()
        .filter(|r| !r.draft)
        .filter_map(|r| {
            let version = r.tag_name.strip_prefix('v')?;
            if version.starts_with('v') {
                return None;
            }
            let order = policy.eligible(version, r.prerelease)?;
            // Ignore historical releases with no updater payload. This also keeps
            // a partially published release from superseding a usable one.
            r.assets
                .iter()
                .any(|a| a.name == "latest.json" && a.state == "uploaded")
                .then_some((order, version))
        })
        .max_by_key(|(order, _)| *order)
        .map(|(_, v)| v)
}

fn package(os: &str, arch: &str, bundle: Option<BundleType>) -> Result<&'static str, UpdateError> {
    match (os, arch, bundle) {
        ("linux", "x86_64", Some(BundleType::Deb)) => Ok("linux-x86_64-deb"),
        ("linux", "x86_64", Some(BundleType::Rpm)) => Ok("linux-x86_64-rpm"),
        ("linux", "x86_64", Some(BundleType::AppImage)) => Ok("linux-x86_64-appimage"),
        ("linux", "x86_64", None) => Ok("linux-x86_64-portable"),
        ("windows", "x86_64", Some(BundleType::Nsis)) => Ok("windows-x86_64-nsis"),
        _ => Err(UpdateError::Unsupported),
    }
}

fn asset_url(target: &str, version: &str) -> Result<String, UpdateError> {
    let names: std::collections::BTreeMap<String, String> =
        serde_json::from_str(TARGETS).map_err(|_| UpdateError::InvalidRelease)?;
    let file = names
        .get(target)
        .ok_or(UpdateError::Unsupported)?
        .replace("{version}", version);
    Ok(format!("{DOWNLOADS}/v{version}/{file}"))
}

async fn discover(policy: &UpdatePolicy) -> Result<Option<String>, UpdateError> {
    let response = reqwest::Client::builder()
        .https_only(true)
        .redirect(reqwest::redirect::Policy::none())
        .timeout(CHECK_TIMEOUT)
        .user_agent("Streamarr-Desktop-Updater")
        .build()
        .map_err(|_| UpdateError::Offline)?
        .get(RELEASES)
        .send()
        .await
        .map_err(|_| UpdateError::Offline)?;
    match response.status().as_u16() {
        200 => {}
        403 | 429 => return Err(UpdateError::RateLimit),
        _ => return Err(UpdateError::Offline),
    }
    let list: Vec<GitHubRelease> = response
        .json()
        .await
        .map_err(|_| UpdateError::InvalidRelease)?;
    Ok(latest(policy, &list).map(str::to_owned))
}

// Keep only the verified installer for this process. No partially downloaded
// file can survive a failed check or be swapped between approval and install.
struct Prepared {
    update: Update,
    channel: Channel,
    bytes: Vec<u8>,
}

#[derive(Default)]
pub struct DesktopUpdates(Mutex<Option<Prepared>>);

fn validate_package(
    target: &str,
    version: &str,
    offered: &str,
    url: &str,
) -> Result<(), UpdateError> {
    if offered != version || url != asset_url(target, version)? {
        return Err(UpdateError::InvalidRelease);
    }
    Ok(())
}

// Tauri checks the payload and signed version. Bind the authenticated filename
// to this installation too, since different packages share a release version.
fn verify_target(update: &Update) -> Result<(), UpdateError> {
    let decoded = STANDARD
        .decode(&update.signature)
        .map_err(|_| UpdateError::Verification)?;
    let signature = minisign_verify::Signature::decode(
        std::str::from_utf8(&decoded).map_err(|_| UpdateError::Verification)?,
    )
    .map_err(|_| UpdateError::Verification)?;
    let expected = update
        .download_url
        .path_segments()
        .and_then(|mut parts| parts.next_back())
        .ok_or(UpdateError::InvalidRelease)?;
    let mut names = signature
        .trusted_comment()
        .split('\t')
        .filter_map(|f| f.strip_prefix("file:"));
    if names.next() != Some(expected) || names.next().is_some() {
        return Err(UpdateError::Verification);
    }
    Ok(())
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CheckResult {
    version: Option<String>,
    below_minimum: bool,
    flatpak: bool,
}

// A Flatpak runs the standalone binary inside a read-only deployment. Never offer
// the portable updater to it, even if the caller requests a manual check.
fn in_flatpak() -> bool {
    cfg!(target_os = "linux") && std::path::Path::new("/.flatpak-info").is_file()
}

fn policy(
    app: &AppHandle,
    channel: Channel,
    server: &ServerVersions,
) -> Result<UpdatePolicy, UpdateError> {
    UpdatePolicy::new(&app.package_info().version.to_string(), channel, server)
        .ok_or(UpdateError::ServerPolicy)
}

#[tauri::command]
pub async fn check_for_update(
    app: AppHandle,
    updates: State<'_, DesktopUpdates>,
    channel: Channel,
    server: ServerVersions,
    progress: tauri::ipc::Channel<u8>,
) -> Result<CheckResult, UpdateError> {
    let mut pending = updates.0.try_lock().map_err(|_| UpdateError::Busy)?;
    let policy = policy(&app, channel, &server)?;
    let flatpak = in_flatpak();
    let result = |version| CheckResult {
        version,
        below_minimum: policy.below_minimum(),
        flatpak,
    };
    if flatpak || !policy.can_upgrade() {
        *pending = None;
        return Ok(result(None));
    }
    let target = package(std::env::consts::OS, std::env::consts::ARCH, bundle_type())?;
    if pending.as_ref().is_some_and(|p| p.channel != channel) {
        *pending = None;
    }
    let Some(version) = discover(&policy).await? else {
        *pending = None;
        return Ok(result(None));
    };
    if pending
        .as_ref()
        .is_some_and(|p| p.update.version == version)
    {
        return Ok(result(Some(version)));
    }
    *pending = None;
    let manifest = format!("{DOWNLOADS}/v{version}/latest.json")
        .parse()
        .map_err(|_| UpdateError::InvalidRelease)?;
    let updater = app
        .updater_builder()
        .target(target)
        .timeout(CHECK_TIMEOUT)
        .configure_client(|c| c.https_only(true))
        .endpoints(vec![manifest])
        .and_then(|b| b.build())
        .map_err(|_| UpdateError::InvalidRelease)?;
    let mut update = updater
        .check()
        .await
        .map_err(update_failure)?
        .ok_or(UpdateError::InvalidRelease)?;
    validate_package(
        target,
        &version,
        &update.version,
        update.download_url.as_str(),
    )?;
    update.timeout = Some(Duration::from_secs(600));
    let mut received = 0u64;
    let mut percent = 0;
    let _ = progress.send(0);
    // The plugin authenticates both the payload and its announced version
    // before download() returns. Completion of the network transfer alone is insufficient.
    let bytes = update
        .download(
            |size, total| {
                received += size as u64;
                if let Some(total) = total.filter(|n| *n > 0) {
                    let next = (received.saturating_mul(100) / total).min(99) as u8;
                    if next > percent {
                        percent = next;
                        let _ = progress.send(percent);
                    }
                }
            },
            || {},
        )
        .await
        .map_err(update_failure)?;
    verify_target(&update)?;
    *pending = Some(Prepared {
        update,
        channel,
        bytes,
    });
    Ok(result(Some(version)))
}

fn update_failure(error: tauri_plugin_updater::Error) -> UpdateError {
    use tauri_plugin_updater::Error;
    match error {
        Error::Reqwest(_) | Error::Network(_) | Error::ReleaseNotFound => UpdateError::Offline,
        Error::Serialization(_) | Error::TargetNotFound(_) | Error::TargetsNotFound(_) => {
            UpdateError::InvalidRelease
        }
        _ => UpdateError::Verification,
    }
}

fn ready_for_install(state: &AppState) -> bool {
    state.playback().summary().is_none() && !state.games().state().is_some_and(|s| !s.is_terminal())
}

#[tauri::command]
pub async fn install_desktop_update(
    app: AppHandle,
    state: State<'_, AppState>,
    updates: State<'_, DesktopUpdates>,
    channel: Channel,
    server: ServerVersions,
    version: String,
) -> Result<(), UpdateError> {
    let mut slot = updates.0.try_lock().map_err(|_| UpdateError::Busy)?;
    if !ready_for_install(&state) {
        return Err(UpdateError::Busy);
    }
    let policy = policy(&app, channel, &server)?;
    if !Version::parse(&version).is_some_and(|version| policy.allows(version)) {
        *slot = None;
        return Err(UpdateError::ServerPolicy);
    }
    let prepared = slot
        .take_if(|p| p.channel == channel && p.update.version == version)
        .ok_or(UpdateError::NotReady)?;
    let (result, prepared) = tauri::async_runtime::spawn_blocking(move || {
        (prepared.update.install(&prepared.bytes), prepared)
    })
    .await
    .map_err(|_| UpdateError::Install)?;
    if result.is_err() {
        *slot = Some(prepared);
        return Err(UpdateError::Install);
    }
    app.request_restart();
    Ok(())
}

#[cfg(all(test, target_os = "linux"))]
mod integration;

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn server() -> ServerVersions {
        ServerVersions {
            minimum: "2026.12.0-beta.2".into(),
            recommended: "2027.2.0".into(),
        }
    }

    fn release(tag: &str) -> GitHubRelease {
        serde_json::from_value(json!({
            "tag_name": tag,
            "prerelease": tag.contains("-beta.") || tag.contains("-rc."),
            "draft": false,
            "assets": [{"name": "latest.json", "state": "uploaded"}]
        }))
        .unwrap()
    }

    #[test]
    fn channels_ignore_upload_order_and_preview_releases() {
        let releases = [
            release("v2026.12.0-beta.3"),
            release("windows-preview-2027.1.1"),
            release("v2027.1.0-beta.10"),
            release("v2027.1.0-rc.1"),
            release("v2026.12.0"),
            release("v2027.1.0-beta.2"),
            release("v2026.10.0"),
        ];
        for (channel, wanted) in [
            (Channel::Stable, "2026.12.0"),
            (Channel::Beta, "2027.1.0-rc.1"),
        ] {
            let p = UpdatePolicy::new("2026.12.0-beta.2", channel, &server()).unwrap();
            assert_eq!(latest(&p, &releases), Some(wanted));
        }
    }

    #[test]
    fn draft_partial_and_invalid_uploads_are_ignored() {
        let p = UpdatePolicy::new("2026.12.0-beta.2", Channel::Beta, &server()).unwrap();
        let mut releases = [
            release("v2026.12.0-beta.3"),
            release("v2026.12.0-beta.4"),
            release("v2026.12.0-beta.5"),
            release("v2026.12.0-beta.6"),
            release("v2026.12.0-beta.7/../latest"),
            release("vv2027.1.0"),
            release("v2026.12.0-beta.2"),
        ];
        releases[0].draft = true;
        releases[1].assets[0].state = "new".into();
        releases[2].assets.clear();
        releases[3].prerelease = false;
        assert!(latest(&p, &releases).is_none());
    }

    #[test]
    fn each_installer_must_match_the_selected_tag_package_and_repository() {
        let version = "2026.12.0-beta.3";
        for (os, bundle, suffix) in [
            ("linux", Some(BundleType::Deb), ".deb"),
            ("linux", Some(BundleType::Rpm), ".rpm"),
            ("linux", Some(BundleType::AppImage), ".AppImage"),
            ("linux", None, "_linux-x86_64"),
            ("windows", Some(BundleType::Nsis), ".exe"),
        ] {
            let target = package(os, "x86_64", bundle).unwrap();
            let url = asset_url(target, version).unwrap();
            assert!(url.ends_with(suffix));
            validate_package(target, version, version, &url).unwrap();
            for wrong in [
                url.replace("github.com", "example.org"),
                url.replace("https:", "http:"),
                url.replace(version, "2026.11.0"),
                format!("{url}.other"),
            ] {
                assert!(validate_package(target, version, version, &wrong).is_err());
            }
            assert!(validate_package(target, version, "2026.11.0", &url).is_err());
        }
        assert!(package("linux", "aarch64", None).is_err());
        assert!(package("windows", "x86_64", None).is_err());
        assert!(package("linux", "x86_64", Some(BundleType::Nsis)).is_err());
    }

    #[test]
    fn production_requires_package_and_version_signatures() {
        let config: serde_json::Value =
            serde_json::from_str(include_str!("../../tauri.conf.json")).unwrap();
        let updater = &config["plugins"]["updater"];
        assert_eq!(updater["requireSignedVersion"], true);
        assert_eq!(updater["allowDowngrades"], false);
        assert!(updater["pubkey"].as_str().unwrap().len() > 100);
    }
}
