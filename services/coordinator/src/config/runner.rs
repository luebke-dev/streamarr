//! Live defaults for one runner. The deployment still owns its signing key,
//! bind addresses, permitted image registries and allowed host mount roots.
use crate::runtime::launch::{validate_docker_image, validate_image_registry};
use anyhow::{bail, Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::io::{ErrorKind, Write};
use std::net::Ipv6Addr;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, RwLock};

// Never derive Debug or return this storage type as an HTTP response.
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct RunnerSettings {
    pub revision: u64,
    // Optional on the wire so an older API can save without resetting them.
    #[serde(default)]
    pub hostname: Option<String>,
    #[serde(default)]
    pub dump_container_logs: Option<bool>,
    pub stun_server: String,
    pub turn_server: String,
    pub turn_username: String,
    #[serde(default)]
    pub turn_password: String,
    pub max_sessions_global: usize,
    pub max_sessions_per_user: usize,
    #[serde(default = "default_preview_encoders")]
    pub preview_encoders: u8,
    #[serde(default)]
    pub preview_hardware_only: bool,
    pub session_timeout_secs: u64,
    pub reconnect_grace_secs: u64,
    pub twitch_grace_secs: u64,
    pub ws_ticket_ttl_secs: u64,
    pub gow_image: String,
    pub gow_compositor: String,
    #[serde(default)]
    pub(crate) prefer_vulkan: Option<bool>,
}

fn default_preview_encoders() -> u8 {
    2
}

impl RunnerSettings {
    pub fn from_env() -> Self {
        let seconds = |name, default| {
            std::env::var(name)
                .ok()
                .and_then(|v| v.parse().ok())
                .unwrap_or(default)
        };
        Self {
            revision: 0,
            hostname: Some(
                std::env::var("COORDINATOR_HOSTNAME").unwrap_or_else(|_| "Coordinator".into()),
            ),
            dump_container_logs: Some(
                std::env::var("COORDINATOR_DUMP_CONTAINER_LOGS")
                    .is_ok_and(|v| v.eq_ignore_ascii_case("true") || v == "1"),
            ),
            stun_server: std::env::var("COORDINATOR_STUN_SERVER")
                .unwrap_or_else(|_| "stun://stun.l.google.com:19302".into()),
            turn_server: std::env::var("COORDINATOR_TURN_SERVER").unwrap_or_default(),
            turn_username: std::env::var("COORDINATOR_TURN_USERNAME").unwrap_or_default(),
            turn_password: std::env::var("COORDINATOR_TURN_PASSWORD").unwrap_or_default(),
            max_sessions_global: seconds("COORDINATOR_MAX_SESSIONS", 0) as usize,
            max_sessions_per_user: seconds("COORDINATOR_MAX_SESSIONS_PER_USER", 0) as usize,
            preview_encoders: default_preview_encoders(),
            preview_hardware_only: false,
            session_timeout_secs: seconds("COORDINATOR_SESSION_TIMEOUT_SECS", 3600),
            reconnect_grace_secs: seconds("COORDINATOR_RECONNECT_GRACE_SECS", 3600),
            twitch_grace_secs: seconds("COORDINATOR_TWITCH_GRACE_SECS", 3600),
            ws_ticket_ttl_secs: seconds("COORDINATOR_WS_TICKET_TTL_SECS", 120),
            gow_image: std::env::var("COORDINATOR_GOW_IMAGE")
                .or_else(|_| std::env::var("COORDINATOR_DEFAULT_IMAGE"))
                .unwrap_or_else(|_| "ghcr.io/luebke-dev/streamarr-runner-linux:dev".into()),
            prefer_vulkan: Some(false),
            gow_compositor: std::env::var("COORDINATOR_GOW_COMPOSITOR")
                .unwrap_or_else(|_| "gamescope".into())
                .to_ascii_lowercase(),
        }
    }

    pub fn hostname(&self) -> &str {
        self.hostname.as_deref().unwrap_or("Coordinator")
    }

    fn inherit_host_options(&mut self, current: &Self) {
        if self.hostname.is_none() {
            self.hostname.clone_from(&current.hostname);
        }
        if self.dump_container_logs.is_none() {
            self.dump_container_logs = current.dump_container_logs;
        }
    }

    pub fn prefer_vulkan(&self) -> bool {
        self.prefer_vulkan.unwrap_or(false)
    }

    pub fn public(&self) -> Value {
        json!({
            "revision": self.revision,
            "hostname": self.hostname(),
            "dump_container_logs": self.dump_container_logs.unwrap_or(false),
            "stun_server": self.stun_server,
            "turn_server": self.turn_server,
            "turn_username": self.turn_username,
            "turn_password_set": !self.turn_password.is_empty(),
            "max_sessions_global": self.max_sessions_global,
            "max_sessions_per_user": self.max_sessions_per_user,
            "preview_encoders": self.preview_encoders,
            "preview_hardware_only": self.preview_hardware_only,
            "session_timeout_secs": self.session_timeout_secs,
            "reconnect_grace_secs": self.reconnect_grace_secs,
            "twitch_grace_secs": self.twitch_grace_secs,
            "ws_ticket_ttl_secs": self.ws_ticket_ttl_secs,
            "gow_image": self.gow_image,
            "gow_compositor": self.gow_compositor,
            "prefer_vulkan": self.prefer_vulkan(),
        })
    }

    fn validate(&mut self, allowed: &[String]) -> Result<()> {
        if let Some(name) = &mut self.hostname {
            if name.trim().is_empty()
                || name.chars().count() > 80
                || name.chars().any(char::is_control)
            {
                bail!("invalid_hostname");
            }
            *name = name.trim().to_owned();
        }
        self.stun_server = ice_address(&self.stun_server, false).context("invalid_stun")?;
        self.turn_server = ice_address(&self.turn_server, true).context("invalid_turn")?;
        if self.turn_username.len() > 256
            || self.turn_password.len() > 1024
            || self
                .turn_username
                .chars()
                .chain(self.turn_password.chars())
                .any(char::is_control)
            || self.turn_username.is_empty() != self.turn_password.is_empty()
            || self.turn_server.is_empty() && !self.turn_username.is_empty()
        {
            bail!("invalid_credentials")
        }
        if self.max_sessions_global > 65535
            || self.max_sessions_per_user > 65535
            || self.preview_encoders > 4
            || self.session_timeout_secs > 86400
            || self.reconnect_grace_secs > 3600
            || self.twitch_grace_secs > self.reconnect_grace_secs
            || (self.session_timeout_secs != 0
                && self.session_timeout_secs < self.reconnect_grace_secs)
            || !(10..=600).contains(&self.ws_ticket_ttl_secs)
        {
            bail!("invalid_limits")
        }
        self.gow_image =
            validate_docker_image(&self.gow_image).map_err(|_| anyhow::anyhow!("invalid_image"))?;
        if validate_image_registry(&self.gow_image, allowed).is_err() {
            bail!("registry_denied")
        }
        if !matches!(self.gow_compositor.as_str(), "sway" | "gamescope") {
            bail!("invalid_compositor")
        }
        Ok(())
    }

    pub fn turn_ice_url(&self) -> Option<String> {
        let value = self.turn_server.trim();
        if value.is_empty() {
            return None;
        }
        let (scheme, address) = turn_address(value);
        Some(format!("{scheme}:{address}"))
    }

    pub fn turn_gstreamer_url(&self) -> String {
        let (scheme, endpoint) = turn_address(self.turn_server.trim());
        Self::relay_uri(scheme, endpoint, &self.turn_username, &self.turn_password)
    }

    pub fn relay_uri(scheme: &str, endpoint: &str, username: &str, credential: &str) -> String {
        use percent_encoding::{utf8_percent_encode, NON_ALPHANUMERIC};
        if endpoint.is_empty() {
            return String::new();
        }
        if username.is_empty() {
            return format!("{scheme}://{endpoint}");
        }
        let user = utf8_percent_encode(username, NON_ALPHANUMERIC);
        let password = utf8_percent_encode(credential, NON_ALPHANUMERIC);
        format!("{scheme}://{user}:{password}@{endpoint}")
    }
}

fn turn_address(input: &str) -> (&'static str, &str) {
    for scheme in ["turns", "turn"] {
        if let Some(value) = input.strip_prefix(scheme).and_then(|v| v.strip_prefix(':')) {
            return (scheme, value.strip_prefix("//").unwrap_or(value));
        }
    }
    ("turn", input)
}

// Accept host:port, WebRTC and GStreamer notation. Keep credentials out of
// the address and reject paths, fragments, ambiguous IPv6 and invalid ports.
fn ice_address(value: &str, turn: bool) -> Option<String> {
    let value = value.trim();
    if value.is_empty() {
        return Some(String::new());
    }
    let (scheme, rest) = if turn {
        turn_address(value)
    } else {
        (
            "stun",
            value
                .strip_prefix("stun://")
                .or_else(|| value.strip_prefix("stun:"))
                .unwrap_or(value),
        )
    };
    let (hostport, transport) = match rest.split_once('?') {
        Some((host, "transport=tcp")) if turn => (host, "?transport=tcp"),
        Some((host, "transport=udp")) if scheme == "turn" => (host, "?transport=udp"),
        Some(_) => return None,
        None => (rest, ""),
    };
    let (host, port) = hostport.rsplit_once(':')?;
    if host.starts_with('[') {
        host.strip_prefix('[')?
            .strip_suffix(']')?
            .parse::<Ipv6Addr>()
            .ok()?;
    } else if host.len() > 253
        || !host.split('.').all(|label| {
            (1..=63).contains(&label.len())
                && !label.starts_with('-')
                && !label.ends_with('-')
                && label
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || c == b'-')
        })
    {
        return None;
    }
    if !port.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let port = port.parse::<u16>().ok().filter(|p| *p > 0)?;
    let slash = if turn { "" } else { "//" };
    Some(format!(
        "{scheme}:{slash}{}:{port}{transport}",
        host.to_ascii_lowercase()
    ))
}

pub struct RunnerStore {
    file: PathBuf,
    current: RwLock<Arc<RunnerSettings>>,
    writer: Mutex<()>,
}

#[derive(Debug, PartialEq)]
pub enum SaveFailure {
    Stale,
    Invalid,
    Storage,
}

impl RunnerStore {
    pub fn open(path: &Path, fallback: RunnerSettings, allowed: &[String]) -> Result<Self> {
        let file = path.join("runner-settings.json");
        let mut settings: RunnerSettings = match std::fs::read(&file) {
            Ok(raw) => {
                let mut saved: RunnerSettings = serde_json::from_slice(&raw)
                    .map_err(|_| anyhow::anyhow!("Unreadable runner settings"))?;
                saved.inherit_host_options(&fallback);
                saved
            }
            Err(e) if e.kind() == ErrorKind::NotFound => {
                // Older deployments set individual timeouts independently. The
                // shorter of them was always the effective upper bound.
                let mut initial = fallback;
                if initial.session_timeout_secs > 0 {
                    initial.reconnect_grace_secs = initial
                        .reconnect_grace_secs
                        .min(initial.session_timeout_secs);
                }
                initial.twitch_grace_secs =
                    initial.twitch_grace_secs.min(initial.reconnect_grace_secs);
                initial
            }
            Err(e) => return Err(e.into()),
        };
        // Check bootstrap values too. In particular, never put embedded
        // credentials from a legacy URL in the admin inventory.
        settings.validate(allowed)?;
        Ok(Self {
            file,
            current: RwLock::new(Arc::new(settings)),
            writer: Mutex::new(()),
        })
    }

    pub fn get(&self) -> Arc<RunnerSettings> {
        self.current
            .read()
            .unwrap_or_else(|e| e.into_inner())
            .clone()
    }

    // One writer per runner. No filesystem I/O under the readers' lock.
    pub fn save(&self, mut next: RunnerSettings, allowed: &[String]) -> Result<Value, SaveFailure> {
        let _guard = self.writer.lock().map_err(|_| SaveFailure::Storage)?;
        let old = self.get();
        if old.revision != next.revision {
            return Err(SaveFailure::Stale);
        }
        // An older API can edit the timeouts without knowing this preference.
        next.inherit_host_options(&old);
        next.prefer_vulkan
            .get_or_insert_with(|| old.prefer_vulkan());
        if next.turn_server.trim().is_empty() {
            next.turn_username.clear();
            next.turn_password.clear();
        } else if next.turn_password.is_empty()
            && !next.turn_username.is_empty()
            && old.turn_username == next.turn_username
            && ice_address(&next.turn_server, true).as_deref() == Some(&old.turn_server)
        {
            next.turn_password.clone_from(&old.turn_password);
        }
        next.validate(allowed).map_err(|_| SaveFailure::Invalid)?;
        next.revision = old.revision.checked_add(1).ok_or(SaveFailure::Invalid)?;
        let content = serde_json::to_vec(&next).map_err(|_| SaveFailure::Storage)?;
        self.persist(&content).map_err(|_| SaveFailure::Storage)?;
        let public = next.public();
        *self.current.write().unwrap_or_else(|e| e.into_inner()) = Arc::new(next);
        Ok(public)
    }

    fn persist(&self, data: &[u8]) -> std::io::Result<()> {
        let parent = self.file.parent().unwrap();
        std::fs::create_dir_all(parent)?;
        let tmp = parent.join(format!(".runner-{}", uuid::Uuid::new_v4()));
        let mut f = std::fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(&tmp)?;
        let result = f
            .write_all(data)
            .and_then(|_| f.sync_all())
            .and_then(|_| std::fs::rename(&tmp, &self.file));
        if result.is_err() {
            let _ = std::fs::remove_file(tmp);
        }
        result
    }
}

#[cfg(test)]
pub(crate) fn test_config() -> RunnerSettings {
    RunnerSettings {
        revision: 0,
        hostname: None,
        dump_container_logs: None,
        stun_server: String::new(),
        turn_server: String::new(),
        turn_username: String::new(),
        turn_password: String::new(),
        preview_encoders: default_preview_encoders(),
        preview_hardware_only: false,
        session_timeout_secs: 3600,
        reconnect_grace_secs: 3600,
        twitch_grace_secs: 3600,
        ws_ticket_ttl_secs: 120,
        gow_image: "image:tag".into(),
        gow_compositor: "gamescope".into(),
        prefer_vulkan: Some(false),
        max_sessions_global: 0,
        max_sessions_per_user: 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::os::unix::fs::PermissionsExt;
    use std::sync::Barrier;

    struct Scratch(PathBuf);
    impl Scratch {
        fn new() -> Self {
            Self(std::env::temp_dir().join(format!("coordinator-test-{}", uuid::Uuid::new_v4())))
        }
    }
    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn relay() -> RunnerSettings {
        RunnerSettings {
            turn_server: "turns://Relay.Example.org:5349?transport=tcp".into(),
            turn_username: "stream:user".into(),
            turn_password: "s@fe+only/test".into(),
            stun_server: "stun:Relay.Example.org:3478".into(),
            ..test_config()
        }
    }

    #[test]
    fn preview_limits_apply_to_existing_hosts_and_reject_unbounded_slots() {
        let mut legacy = serde_json::to_value(test_config()).unwrap();
        let values = legacy.as_object_mut().unwrap();
        values.remove("preview_encoders");
        values.remove("preview_hardware_only");
        let mut settings: RunnerSettings = serde_json::from_value(legacy).unwrap();
        assert_eq!(settings.preview_encoders, 2);
        assert!(!settings.preview_hardware_only);
        settings.preview_encoders = 5;
        assert!(settings.validate(&[]).is_err());
    }

    #[test]
    fn host_options_apply_live_and_survive_legacy_saves() {
        let scratch = Scratch::new();
        let fallback = RunnerSettings {
            hostname: Some("Games".into()),
            dump_container_logs: Some(false),
            ..test_config()
        };
        fs::create_dir_all(&scratch.0).unwrap();
        let file = scratch.0.join("runner-settings.json");
        let mut old = serde_json::to_value(test_config()).unwrap();
        old.as_object_mut().unwrap().remove("hostname");
        old.as_object_mut().unwrap().remove("dump_container_logs");
        fs::write(file, serde_json::to_vec(&old).unwrap()).unwrap();
        let store = RunnerStore::open(&scratch.0, fallback.clone(), &[]).unwrap();
        assert_eq!(store.get().hostname(), "Games");
        assert_eq!(store.get().dump_container_logs, Some(false));
        for name in ["  ", "one\ntwo"] {
            let bad = RunnerSettings {
                hostname: Some(name.into()),
                ..test_config()
            };
            assert_eq!(store.save(bad, &[]), Err(SaveFailure::Invalid));
        }
        let update = RunnerSettings {
            hostname: Some("  Studio  ".into()),
            dump_container_logs: Some(true),
            ..test_config()
        };
        store.save(update, &[]).unwrap();
        assert_eq!(store.get().hostname(), "Studio");
        assert_eq!(store.get().dump_container_logs, Some(true));
        let legacy = RunnerSettings {
            revision: 1,
            ..test_config()
        };
        store.save(legacy, &[]).unwrap();
        let saved = RunnerStore::open(&scratch.0, fallback, &[]).unwrap().get();
        assert_eq!(saved.public()["hostname"], "Studio");
        assert_eq!(saved.public()["dump_container_logs"], true);
    }

    #[test]
    fn legacy_runners_keep_the_default_until_an_admin_enables_vulkan() {
        let mut previous = serde_json::to_value(test_config()).unwrap();
        previous.as_object_mut().unwrap().remove("prefer_vulkan");
        let legacy: RunnerSettings = serde_json::from_value(previous).unwrap();
        assert_eq!(legacy.public()["prefer_vulkan"], false);
        let scratch = Scratch::new();
        let store = RunnerStore::open(&scratch.0, legacy, &[]).unwrap();
        let running = store.get();
        let mut updated = (*running).clone();
        updated.prefer_vulkan = Some(true);
        assert_eq!(store.save(updated, &[]).unwrap()["prefer_vulkan"], true);
        assert!(!running.prefer_vulkan());
        let mut old_client = (*store.get()).clone();
        old_client.prefer_vulkan = None;
        assert_eq!(store.save(old_client, &[]).unwrap()["prefer_vulkan"], true);
        assert!(RunnerStore::open(&scratch.0, test_config(), &[])
            .unwrap()
            .get()
            .prefer_vulkan());
        let mut disabled = (*store.get()).clone();
        disabled.prefer_vulkan = Some(false);
        assert_eq!(store.save(disabled, &[]).unwrap()["prefer_vulkan"], false);
    }

    #[test]
    fn public_snapshot_is_redacted_and_compatible_with_both_ice_clients() {
        let scratch = Scratch::new();
        let store = RunnerStore::open(&scratch.0, relay(), &[]).unwrap();
        let settings = store.get();
        let public = settings.public();
        assert_eq!(public["turn_password_set"], true);
        assert!(public.get("turn_password").is_none());
        assert!(!public.to_string().contains(&settings.turn_password));
        assert_eq!(settings.stun_server, "stun://relay.example.org:3478");
        assert_eq!(
            settings.turn_gstreamer_url(),
            "turns://stream%3Auser:s%40fe%2Bonly%2Ftest@relay.example.org:5349?transport=tcp"
        );
        let ice = crate::runtime::launch::build_ice_servers(&settings);
        assert_eq!(ice[0]["urls"], "stun:relay.example.org:3478");
        assert_eq!(ice[1]["urls"], "turns:relay.example.org:5349?transport=tcp");
        assert_eq!(ice[1]["credential"], settings.turn_password);
        assert_eq!(
            ice_address("[2001:db8::1]:3478", true).unwrap(),
            "turn:[2001:db8::1]:3478"
        );
        assert_eq!(
            ice_address("turn://example.org:3478?transport=udp", true).unwrap(),
            "turn:example.org:3478?transport=udp"
        );
    }

    #[test]
    fn rejects_userinfo_invalid_transports_and_invalid_legacy_hosts() {
        let scratch = Scratch::new();
        for address in [
            "turn:user:password@relay:3478",
            "relay",
            "relay:0",
            "relay:65536",
            "turns:relay:443?transport=udp",
            "host:89?other=1",
            "::1:443",
            "tw o:443",
            "relay:3478/path",
            "relay.:3478",
            "relay:3478#token",
            "https://relay:443",
        ] {
            assert!(ice_address(address, true).is_none());
        }
        let mut bad = relay();
        bad.stun_server = "stun://user:secret@example.com:3478".into();
        assert!(RunnerStore::open(&scratch.0, bad, &[]).is_err());
    }

    #[test]
    fn changing_issuer_requires_new_credentials_and_removal_clears_them() {
        let scratch = Scratch::new();
        let store = RunnerStore::open(&scratch.0, relay(), &[]).unwrap();
        let mut update = relay();
        update.turn_password.clear();
        update.max_sessions_per_user = 4;
        let result = store.save(update, &[]).unwrap();
        assert_eq!(result["turn_password_set"], true);
        assert_eq!(store.get().turn_password, relay().turn_password);
        let mut next = (*store.get()).clone();
        next.turn_password.clear();
        next.turn_server = "other.example.org:3478".into();
        assert_eq!(store.save(next.clone(), &[]), Err(SaveFailure::Invalid));
        next.turn_server.clone_from(&store.get().turn_server);
        next.turn_username = "different".into();
        assert_eq!(store.save(next.clone(), &[]), Err(SaveFailure::Invalid));
        next.turn_password = "replaced".into();
        assert!(!store
            .save(next.clone(), &[])
            .unwrap()
            .to_string()
            .contains("replaced"));
        assert_eq!(store.get().turn_password, "replaced");
        next.revision += 1;
        next.turn_server.clear();
        let cleared = store.save(next, &[]).unwrap();
        assert_eq!(cleared["turn_password_set"], false);
        assert_eq!(cleared["turn_username"], "");
        assert!(store.get().turn_ice_url().is_none());
        assert_eq!(store.get().turn_gstreamer_url(), "");
        assert_eq!(
            crate::runtime::launch::build_ice_servers(&store.get()).len(),
            1
        );
    }

    #[test]
    fn persisted_settings_win_on_restart_and_storage_fails_closed() {
        let scratch = Scratch::new();
        let store = RunnerStore::open(&scratch.0, test_config(), &[]).unwrap();
        let before = store.get();
        store.save(relay(), &[]).unwrap();
        assert!(before.turn_server.is_empty());
        assert_eq!(
            fs::metadata(&store.file).unwrap().permissions().mode() & 0o777,
            0o600
        );
        let restarted = RunnerStore::open(&scratch.0, test_config(), &[]).unwrap();
        assert_eq!(restarted.get().revision, 1);
        assert_eq!(restarted.get().turn_password, relay().turn_password);
        fs::write(&store.file, b"{").unwrap();
        assert!(RunnerStore::open(&scratch.0, test_config(), &[]).is_err());
        fs::remove_file(&store.file).unwrap();
        fs::create_dir(&store.file).unwrap();
        let mut next = (*restarted.get()).clone();
        next.max_sessions_global = 3;
        assert_eq!(restarted.save(next, &[]), Err(SaveFailure::Storage));
        assert_eq!(restarted.get().max_sessions_global, 0);
        assert_eq!(fs::read_dir(&scratch.0).unwrap().count(), 1);
    }

    #[test]
    fn stale_writers_cannot_clobber_a_concurrent_save() {
        let scratch = Scratch::new();
        let store = RunnerStore::open(&scratch.0, test_config(), &[]).unwrap();
        let ready = Barrier::new(8);
        let wins = std::thread::scope(|scope| {
            let jobs: Vec<_> = (0..8)
                .map(|_| {
                    scope.spawn(|| {
                        ready.wait();
                        match store.save(relay(), &[]) {
                            Ok(_) => 1,
                            Err(SaveFailure::Stale) => 0,
                            Err(other) => panic!("unexpected failure: {other:?}"),
                        }
                    })
                })
                .collect();
            jobs.into_iter().map(|j| j.join().unwrap()).sum::<u32>()
        });
        assert_eq!(wins, 1);
        assert_eq!(store.get().revision, 1);
    }

    #[test]
    fn validates_registry_compositor_and_bounded_limits() {
        let scratch = Scratch::new();
        let mut fallback = test_config();
        fallback.session_timeout_secs = 900;
        let store = RunnerStore::open(&scratch.0, fallback, &[]).unwrap();
        assert_eq!(store.get().reconnect_grace_secs, 900);
        assert_eq!(store.get().twitch_grace_secs, 900);
        let limits = vec!["registry.example.org".into()];
        let denied = RunnerSettings {
            gow_image: "other.example.org/steam:latest".into(),
            ..test_config()
        };
        assert_eq!(store.save(denied, &limits), Err(SaveFailure::Invalid));
        for change in [
            RunnerSettings {
                gow_image: "-bad".into(),
                ..test_config()
            },
            RunnerSettings {
                gow_compositor: "other".into(),
                ..test_config()
            },
            RunnerSettings {
                ws_ticket_ttl_secs: 9,
                ..test_config()
            },
            RunnerSettings {
                ws_ticket_ttl_secs: 601,
                ..test_config()
            },
            RunnerSettings {
                max_sessions_per_user: 65536,
                ..test_config()
            },
            RunnerSettings {
                max_sessions_global: 65536,
                ..test_config()
            },
            RunnerSettings {
                reconnect_grace_secs: 30,
                twitch_grace_secs: 31,
                ..test_config()
            },
            RunnerSettings {
                session_timeout_secs: 15,
                ..test_config()
            },
            RunnerSettings {
                session_timeout_secs: 86401,
                ..test_config()
            },
        ] {
            assert_eq!(store.save(change, &[]), Err(SaveFailure::Invalid));
        }
        let valid = RunnerSettings {
            gow_image: "registry.example.org/steam:latest".into(),
            gow_compositor: "sway".into(),
            session_timeout_secs: 0,
            ..test_config()
        };
        assert_eq!(
            store.save(valid, &limits).unwrap()["gow_compositor"],
            "sway"
        );
    }
}
