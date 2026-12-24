//! A game can control every device on a PulseAudio server it can reach.
//! Run one foreground daemon per session, with just a null sink and a Unix
//! listener. Only a second link to that listener enters the game mount.

use anyhow::{ensure, Context, Result};
use std::fs;
use std::os::unix::fs::{chown, DirBuilderExt, FileTypeExt};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use tokio::process::{Child, Command};
use tokio::sync::Mutex;
use tokio::time::{sleep, timeout, Duration};

#[derive(Clone)]
pub(crate) struct Endpoint {
    server: String,
    monitor: String,
}

impl Endpoint {
    // Bind both properties before starting either WebRTC or a broadcast.
    // Never let Pulse pick a default device on another server.
    pub(crate) fn bind(&self, pipeline: &gstreamer::Pipeline) -> Result<()> {
        use gstreamer::prelude::*;
        let audio = pipeline
            .by_name("audio")
            .context("Missing session audio source")?;
        audio.set_property("server", &self.server);
        audio.set_property("device", &self.monitor);
        Ok(())
    }
}

struct PrivateDir(PathBuf);

impl Drop for PrivateDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

pub(crate) struct Audio {
    child: Mutex<Child>,
    dir: PrivateDir,
    pub sink: String,
    pub endpoint: Endpoint,
}

// The packaged image has an unprivileged pulse account. A non-root runner
// already has an identity and must not need SETUID, SETGID or CHOWN.
fn pulse_account() -> Result<(u32, u32)> {
    let accounts = fs::read_to_string("/etc/passwd")?;
    let mut fields = accounts
        .lines()
        .find(|line| line.starts_with("pulse:"))
        .context("Missing pulse account")?
        .split(':')
        .skip(2);
    let uid = fields.next().context("Missing pulse uid")?.parse()?;
    let gid = fields.next().context("Missing pulse gid")?.parse()?;
    ensure!(uid != 0 && gid != 0, "Invalid pulse account");
    Ok((uid, gid))
}

fn channel_map(channels: u32) -> Result<&'static str> {
    match channels {
        2 => Ok("front-left,front-right"),
        6 => Ok("front-left,front-right,front-center,lfe,rear-left,rear-right"),
        8 => {
            Ok("front-left,front-right,front-center,lfe,rear-left,rear-right,side-left,side-right")
        }
        _ => anyhow::bail!("Unsupported channel layout"),
    }
}

pub(crate) fn sink_name(id: &str) -> String {
    format!("coordinator_sink_{id}")
}

impl Audio {
    pub async fn start(base: &str, id: &str, channels: u32) -> Result<Self> {
        let map = channel_map(channels)?;
        crate::runtime::sockets::check_session_id(id)?;
        let path = Path::new(base).join(format!(".audio-{id}"));
        let socket = path.join("native");
        let address = socket.to_str().context("Invalid socket path")?;
        // Pulse parses the socket path as part of its module arguments.
        ensure!(
            path.is_absolute()
                && address.len() < 108
                && address
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"/_-.".contains(&b)),
            "Invalid audio socket path"
        );
        fs::DirBuilder::new().mode(0o700).create(&path)?;
        let dir = PrivateDir(path);
        let mut cmd = Command::new("pulseaudio");
        // SAFETY: geteuid has no preconditions or arguments.
        if unsafe { libc::geteuid() } == 0 {
            let (uid, gid) = pulse_account()?;
            chown(&dir.0, Some(uid), Some(gid))?;
            cmd.uid(uid).gid(gid);
        }
        let sink = sink_name(id);
        let output = format!("--load=module-null-sink sink_name={sink} rate=48000 channels={channels} channel_map={map}");
        let listener = format!("--load=module-native-protocol-unix auth-anonymous=1 auth-cookie-enabled=0 socket={address}");
        // No system bus is mounted. Pulse logs D-Bus errors on every
        // launch even with just the null sink; keep these for diagnostics.
        let diagnostics = if log::log_enabled!(log::Level::Debug) {
            Stdio::inherit()
        } else {
            Stdio::null()
        };
        let mut child = cmd
            .env_clear()
            .env("HOME", &dir.0)
            .env("PULSE_RUNTIME_PATH", &dir.0)
            .env("PULSE_STATE_PATH", &dir.0)
            .env("XDG_RUNTIME_DIR", &dir.0)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(diagnostics)
            .args([
                "-n",
                "--daemonize=no",
                "--use-pid-file=no",
                "--exit-idle-time=-1",
                "--disable-shm=yes",
                "--disallow-module-loading=yes",
                "--disallow-exit=yes",
                "--fail=yes",
                "--log-level=error",
            ])
            .arg(output)
            .arg(listener)
            .kill_on_drop(true)
            .spawn()
            .context("Cannot start private audio process")?;
        timeout(Duration::from_secs(5), async {
            loop {
                if let Some(status) = child.try_wait()? {
                    anyhow::bail!("Session audio server exited: {status}");
                }
                if fs::symlink_metadata(&socket).is_ok_and(|s| s.file_type().is_socket()) {
                    return Ok(());
                }
                sleep(Duration::from_millis(20)).await;
            }
        })
        .await
        .context("Timed out waiting for the session audio server")??;
        Ok(Self {
            endpoint: Endpoint {
                server: format!("unix:{address}"),
                monitor: format!("{sink}.monitor"),
            },
            child: Mutex::new(child),
            dir,
            sink,
        })
    }

    pub fn socket(&self) -> PathBuf {
        self.dir.0.join("native")
    }

    pub async fn stop(&self) {
        // kill_on_drop also covers cancelled launches and early returns.
        if let Err(e) = self.child.lock().await.kill().await {
            log::warn!("Failed to reap private audio process: {e}");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::runtime::sockets::{provision_session_socket_dir, session_socket_dir};

    #[test]
    fn supported_layouts_only() {
        for n in [2, 6, 8] {
            assert_eq!(channel_map(n).unwrap().split(',').count(), n as usize);
        }
        assert!(channel_map(1).is_err());
    }

    async fn pactl(server: &str, args: &[&str]) -> std::process::Output {
        timeout(
            Duration::from_secs(3),
            Command::new("pactl")
                .args(["--server", server])
                .args(args)
                .kill_on_drop(true)
                .output(),
        )
        .await
        .unwrap()
        .unwrap()
    }

    async fn check_server(server: &str, expected: &Audio, other: &Audio) {
        for (resource, name) in [
            ("sinks", &expected.sink),
            ("sources", &expected.endpoint.monitor),
        ] {
            let result = pactl(server, &["list", "short", resource]).await;
            assert!(result.status.success());
            let names = String::from_utf8(result.stdout).unwrap();
            assert_eq!(names.lines().count(), 1);
            assert!(names.contains(name));
            assert!(!names.contains(&other.sink));
        }
        let modules = pactl(server, &["list", "short", "modules"]).await;
        assert!(modules.status.success());
        let modules = String::from_utf8(modules.stdout).unwrap();
        assert!(!modules.contains("protocol-tcp"));
        assert!(!pactl(server, &["set-sink-mute", &other.sink, "1"])
            .await
            .status
            .success());
        assert!(!pactl(server, &["load-module", "module-null-sink"])
            .await
            .status
            .success());
        assert!(!pactl(server, &["exit"]).await.status.success());
    }

    #[tokio::test]
    #[ignore = "requires pulseaudio and pactl in the isolated runner image"]
    async fn simultaneous_session_audio() {
        let first = "111122223333abcd";
        let second = "444455556666abcd";
        let root = Path::new("/tmp").join(format!("pa-{}", uuid::Uuid::new_v4().simple()));
        fs::DirBuilder::new().mode(0o755).create(&root).unwrap();
        let root = PrivateDir(root);
        let base = root.0.to_str().unwrap();
        let (a, b) =
            tokio::try_join!(Audio::start(base, first, 2), Audio::start(base, second, 6)).unwrap();
        let mount = |id, audio: &Audio| {
            provision_session_socket_dir(base, id, None, Some(&audio.socket())).unwrap()
        };
        let guest = |id| format!("unix:{}/pulse/native", session_socket_dir(base, id));
        let d1 = mount(first, &a);
        let _d2 = mount(second, &b);
        check_server(&guest(first), &a, &b).await;
        check_server(&guest(second), &b, &a).await;
        // A game replacing the link in its own directory cannot change
        // the capture address used by the stream or by the broadcast.
        drop(d1);
        check_server(&a.endpoint.server, &a, &b).await;
        a.stop().await;
        assert!(!pactl(&a.endpoint.server, &["info"]).await.status.success());
        check_server(&guest(second), &b, &a).await;
        b.stop().await;
    }
}
