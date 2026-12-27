//! A game sees only its own Wayland and PulseAudio sockets.

use std::fs;
use std::io;
use std::os::unix::fs::{chown, FileTypeExt, MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};

pub(crate) fn check_session_id(id: &str) -> io::Result<()> {
    if id.len() == 16
        && id
            .bytes()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
    {
        Ok(())
    } else {
        Err(io::Error::other("Invalid game session ID"))
    }
}

pub(crate) fn session_socket_dir(base: &str, session_id: &str) -> String {
    format!("{}/sessions/{session_id}", base.trim_end_matches('/'))
}

pub(crate) struct SessionSockets(PathBuf);

impl Drop for SessionSockets {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

pub(crate) fn check_display(name: &str) -> io::Result<()> {
    if name.is_empty()
        || name.len() > 96
        || !name
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-_".contains(&c))
    {
        return Err(io::Error::other("Invalid compositor socket name"));
    }
    Ok(())
}

pub fn provision_session_socket_dir(
    base: &str,
    session_id: &str,
    wayland_display: Option<&str>,
    audio: Option<&Path>,
) -> io::Result<SessionSockets> {
    check_session_id(session_id)?;
    let parent = Path::new(base).join("sessions");
    fs::create_dir_all(&parent)?;
    if !parent.symlink_metadata()?.is_dir() {
        return Err(io::Error::other("Invalid sessions directory"));
    }
    let dir = parent.join(session_id);
    // Never re-use a directory or link left behind by a previous game.
    fs::create_dir(&dir)?;
    let guard = SessionSockets(dir);
    if let Some(wl) = wayland_display {
        check_display(wl)?;
        let display = guard.0.join(wl);
        hard_link_socket(&Path::new(base).join(wl), &display)?;
        // The compositor runs as root under Docker. Its socket starts out
        // root:root, while game processes have gid 1000 and no root groups.
        // Adjust the listener before exposing the session, never the whole
        // runtime directory. A rootless compositor already owns its socket.
        if display.symlink_metadata()?.uid() == 0 {
            chown(&display, None, Some(1000))?;
            fs::set_permissions(&display, fs::Permissions::from_mode(0o660))?;
        }
    }
    if let Some(socket) = audio {
        let pulse_dir = guard.0.join("pulse");
        fs::create_dir(&pulse_dir)?;
        fs::set_permissions(&pulse_dir, fs::Permissions::from_mode(0o755))?;
        hard_link_socket(socket, &pulse_dir.join("native"))?;
    }
    // Only this per-session directory is mounted writable. Its parent and
    // both original listeners stay outside the game mount.
    fs::set_permissions(&guard.0, fs::Permissions::from_mode(0o1777))?;
    Ok(guard)
}

fn hard_link_socket(src: &Path, dst: &Path) -> io::Result<()> {
    if !src.symlink_metadata()?.file_type().is_socket() {
        return Err(io::Error::other("Expected a Unix socket"));
    }
    fs::hard_link(src, dst)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::net::{UnixListener, UnixStream};
    #[test]
    fn only_the_requested_listeners_are_exposed() {
        let base = std::env::temp_dir().join(uuid::Uuid::new_v4().simple().to_string());
        fs::create_dir(&base).unwrap();
        let base = SessionSockets(base);
        let path = base.0.to_str().unwrap();
        let a = UnixListener::bind(base.0.join("private")).unwrap();
        let _b = UnixListener::bind(base.0.join("wayland-7")).unwrap();
        let id = "111122223333abcd";
        let dir = provision_session_socket_dir(
            path,
            id,
            Some("wayland-7"),
            Some(&base.0.join("private")),
        )
        .unwrap();
        assert_eq!(fs::read_dir(&dir.0).unwrap().count(), 2);
        let display = dir.0.join("wayland-7");
        let meta = display.symlink_metadata().unwrap();
        if meta.uid() == 0 {
            assert_eq!(meta.gid(), 1000);
            assert_eq!(meta.mode() & 0o777, 0o660);
        }
        let _display_client = UnixStream::connect(display).unwrap();
        let _client = UnixStream::connect(dir.0.join("pulse/native")).unwrap();
        let _server = a.accept().unwrap();
        assert!(provision_session_socket_dir(path, id, None, None).is_err());
        assert!(provision_session_socket_dir(path, "..", None, None).is_err());
        drop(dir);
        assert!(base.0.join("private").exists());
        assert!(provision_session_socket_dir(path, id, Some("../private"), None).is_err());
        assert!(!base.0.join("sessions").join(id).exists());
    }
}
