//! Request-only UTF-8 transfer on the reliable input channel of one peer.
use gstreamer_webrtc::WebRTCDataChannel;
use std::{
    io::{Read, Write},
    os::unix::{
        fs::{FileTypeExt, MetadataExt},
        process::CommandExt,
    },
    path::PathBuf,
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    time::Duration,
};

const LIMIT: usize = 48 * 1024;
enum Request {
    Copy(u64),
    Paste(String),
}
fn parse(s: &str) -> Option<Request> {
    if let Some(id) = s.strip_prefix("copy:") {
        return Some(Request::Copy(id.parse().ok()?));
    }
    let text = s.strip_prefix("paste:")?;
    (!text.is_empty() && text.len() <= LIMIT && !text.contains('\0'))
        .then(|| Request::Paste(text.into()))
}

type PasteKey = dyn Fn(Option<&str>) -> bool + Send + Sync;

pub struct Clipboard {
    dir: PathBuf,
    busy: Arc<AtomicBool>,
    // None checks admission without sending a key.
    key: Arc<PasteKey>,
}
impl Clipboard {
    pub fn new(dir: PathBuf, key: impl Fn(Option<&str>) -> bool + Send + Sync + 'static) -> Self {
        Self {
            dir,
            busy: Default::default(),
            key: Arc::new(key),
        }
    }
    pub fn handle(&self, channel: &WebRTCDataChannel, body: &str) {
        if body == "hello" {
            if Display::session(self.dir.clone()).is_some()
                && std::path::Path::new("/usr/bin/wl-copy").exists()
            {
                channel.send_string(Some("clip1:ready"));
            }
            return;
        }
        if self.busy.swap(true, Ordering::AcqRel) {
            return;
        }
        let Some(request) = parse(body) else {
            self.busy.store(false, Ordering::Release);
            return;
        };
        let (busy, key, dir, channel) = (
            self.busy.clone(),
            self.key.clone(),
            self.dir.clone(),
            channel.clone(),
        );
        let result = std::thread::Builder::new()
            .name("game-clipboard".into())
            .spawn(move || {
                if key(None) {
                    if let Some(display) = Display::session(dir) {
                        match request {
                            Request::Paste(text) => {
                                if display.write(&text) && display.read().as_deref() == Some(&text)
                                {
                                    key(Some("KeyV"));
                                }
                            }
                            Request::Copy(id) => {
                                let old = display.read();
                                if key(Some("KeyC")) {
                                    for delay in [45, 85, 180] {
                                        std::thread::sleep(Duration::from_millis(delay));
                                        let Some(text) = display.read() else { continue };
                                        if old.as_ref() != Some(&text) && key(None) {
                                            channel.send_string(Some(&format!(
                                                "clip1:text:{id}:{text}"
                                            )));
                                            break;
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                busy.store(false, Ordering::Release);
            });
        if result.is_err() {
            self.busy.store(false, Ordering::Release);
        }
    }
}

// Use only the nested Sway compositor, never the outer shared display.
// Don't give the session's Wayland server a privileged client.
struct Display {
    dir: PathBuf,
    uid: u32,
    gid: u32,
}
impl Display {
    fn session(dir: PathBuf) -> Option<Self> {
        let meta = dir.join("wayland-1").symlink_metadata().ok()?;
        if !meta.file_type().is_socket() || meta.uid() == 0 || meta.nlink() != 1 {
            return None;
        }
        Some(Self {
            dir,
            uid: meta.uid(),
            gid: meta.gid(),
        })
    }
    fn command(&self, program: &str) -> Command {
        let mut c = Command::new("/usr/bin/timeout");
        c.env_clear()
            .env("PATH", "/usr/bin")
            .env("XDG_RUNTIME_DIR", &self.dir)
            .env("WAYLAND_DISPLAY", "wayland-1")
            .args(["-s", "KILL", "1", program])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        if unsafe { libc::geteuid() } == 0 {
            c.gid(self.gid).uid(self.uid);
        }
        c
    }
    fn read(&self) -> Option<String> {
        let mut child = self
            .command("wl-paste")
            .args(["--no-newline", "--type", "text"])
            .stdout(Stdio::piped())
            .spawn()
            .ok()?;
        let mut text = String::new();
        let read = child
            .stdout
            .take()?
            .take((LIMIT + 1) as u64)
            .read_to_string(&mut text);
        (child.wait().ok()?.success()
            && read.is_ok()
            && !text.is_empty()
            && text.len() <= LIMIT
            && !text.contains('\0'))
        .then_some(text)
    }
    fn write(&self, text: &str) -> bool {
        let Ok(mut child) = self
            .command("wl-copy")
            .args(["--type", "text/plain;charset=utf-8"])
            .stdin(Stdio::piped())
            .spawn()
        else {
            return false;
        };
        let wrote = child
            .stdin
            .take()
            .is_some_and(|mut pipe| pipe.write_all(text.as_bytes()).is_ok());
        child.wait().is_ok_and(|s| s.success()) && wrote
    }
}
#[test]
fn explicit_bounded_clipboard_requests() {
    assert!(matches!(parse("copy:23"), Some(Request::Copy(23))));
    assert!(matches!(parse("paste:Grüße:\n🐾"),Some(Request::Paste(s)) if s=="Grüße:\n🐾"));
    for s in ["copy", "copy:-1", "paste:", "paste:a\0b", "text:1:hi"] {
        assert!(parse(s).is_none())
    }
    assert!(parse(&format!("paste:{}", "a".repeat(LIMIT + 1))).is_none());
}
