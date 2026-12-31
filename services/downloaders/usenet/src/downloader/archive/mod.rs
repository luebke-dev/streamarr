//! One bounded path for direct and post-repair extraction. Neither unrar nor
//! 7z is permitted to choose paths or write files on the staging mount.
mod identity;
mod manifest;
mod split;
pub(super) use identity::{opaque_video, video_source};
pub(super) use split::Split7z;

use std::io;
use std::path::Path;
use std::process::Stdio;
use std::time::Duration;

use manifest::Manifest;
use tokio::fs;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWriteExt};
use tokio::process::{Child, ChildStdout, Command};
use tokio::time::timeout;

use super::storage::Reservation;
use crate::models::processing::{Phase, Processing};

const MAX_LISTING: u64 = 8 << 20;
const MAX_ENTRIES: usize = 4096;
const MAX_BYTES: u64 = 512 << 30;
const MAX_RATIO: u64 = 200;
pub(super) const STAGE: &str = ".streamarr-unpack";

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

#[derive(Clone, Copy, PartialEq)]
enum Format {
    SevenZip,
    Rar,
}

async fn reader(
    path: &Path,
    format: Format,
    password: Option<&str>,
    list: bool,
) -> io::Result<(Child, ChildStdout)> {
    let mut command = match format {
        Format::Rar => {
            let mut cmd = Command::new("unrar");
            if list {
                cmd.args(["lt", "-v", "-c-"]);
            } else {
                cmd.args(["p", "-inul"]);
            }
            cmd
        }
        Format::SevenZip => {
            let mut cmd = Command::new("7z");
            if list {
                cmd.args(["l", "-ba", "-slt", "-sccUTF-8"]);
            } else {
                cmd.args(["x", "-so", "-bd", "-y"]);
            }
            cmd
        }
    };
    // 7z can read the password from a private pipe, keeping it off argv.
    let secret = match (format, password) {
        (Format::SevenZip, Some(pw)) if pw.len() < 4096 && !pw.contains(['\n', '\r']) => {
            command.stdin(Stdio::piped());
            Some(pw)
        }
        (Format::SevenZip, Some(_)) => return Err(invalid("Invalid archive password")),
        _ => {
            command
                .arg(format!("-p{}", password.unwrap_or("-")))
                .stdin(Stdio::null());
            None
        }
    };
    let mut child = command
        .env("LC_ALL", "C.UTF-8")
        .arg(path)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()?;
    if let Some(pw) = secret {
        let mut stdin = child
            .stdin
            .take()
            .ok_or_else(|| invalid("Missing archive input"))?;
        // A plaintext listing can finish before 7z needs to read stdin.
        if let Err(e) = stdin.write_all(format!("{pw}\n").as_bytes()).await {
            if e.kind() != io::ErrorKind::BrokenPipe {
                return Err(e);
            }
        }
    }
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| invalid("Missing archive stream"))?;
    Ok((child, stdout))
}

fn in_volume_set(base: &str, name: &str) -> bool {
    if name == base {
        return true;
    }
    if let Some(stem) = base.strip_suffix(".7z.001") {
        return split::volume(name).is_some_and(|(prefix, _)| prefix == stem);
    }
    let Some(stem) = base.strip_suffix(".rar") else {
        return false;
    };
    if let Some((prefix, number)) = stem.rsplit_once(".part") {
        if number.parse::<u32>() == Ok(1) {
            return name
                .strip_prefix(prefix)
                .and_then(|s| s.strip_prefix(".part"))
                .and_then(|s| s.strip_suffix(".rar"))
                .is_some_and(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()));
        }
    }
    name.strip_prefix(stem)
        .and_then(|s| s.strip_prefix('.'))
        .is_some_and(|s| {
            let bytes = s.as_bytes();
            bytes.len() == 3
                && (b'r'..=b'z').contains(&bytes[0])
                && bytes[1..].iter().all(u8::is_ascii_digit)
        })
}

async fn input_size(path: &Path) -> io::Result<u64> {
    let mut entries = fs::read_dir(
        path.parent()
            .ok_or_else(|| invalid("Missing archive directory"))?,
    )
    .await?;
    let base = path
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_ascii_lowercase();
    let mut bytes = 0u64;
    while let Some(entry) = entries.next_entry().await? {
        let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
        if in_volume_set(&base, &name) {
            if !entry.file_type().await?.is_file() {
                return Err(invalid("Expected an archive file"));
            }
            bytes = bytes.saturating_add(entry.metadata().await?.len());
        }
    }
    Ok(bytes)
}

async fn inspect(path: &Path, kind: Format, password: Option<&str>) -> io::Result<Manifest> {
    let size = input_size(path).await?;
    let (mut child, stream) = reader(path, kind, password, true).await?;
    let mut data = Vec::new();
    stream.take(MAX_LISTING + 1).read_to_end(&mut data).await?;
    if data.len() as u64 > MAX_LISTING || !child.wait().await?.success() {
        return Err(invalid(
            "Unable to read complete archive listing within limits",
        ));
    }
    let listing = std::str::from_utf8(&data).map_err(|_| invalid("Invalid archive listing"))?;
    Manifest::parse(kind, listing, size)
}

async fn write_stream(
    reader: &mut (impl AsyncRead + Unpin),
    manifest: Manifest,
    root: &Path,
    progress: &Processing,
) -> io::Result<()> {
    let mut processed_bytes = 0;
    let mut reported = 0;
    let total_bytes = manifest.bytes;
    progress.set(Phase::Extracting {
        processed_bytes,
        total_bytes,
    });
    let mut buffer = vec![0u8; 1 << 20];
    for member in manifest.files {
        let mut remaining = member.size;
        let mut checksum = crc32fast::Hasher::new();
        let path = root.join(member.path);
        if let Some(dir) = path.parent() {
            fs::create_dir_all(dir).await?;
        }
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(path)
            .await?;
        while remaining != 0 {
            let chunk = remaining.min(buffer.len() as u64) as usize;
            let n = reader.read(&mut buffer[..chunk]).await?;
            if n == 0 {
                return Err(invalid("Incomplete archive data"));
            }
            if member.crc.is_some() {
                checksum.update(&buffer[..n]);
            }
            file.write_all(&buffer[..n]).await?;
            remaining -= n as u64;
            processed_bytes += n as u64;
            if reported == 0 || processed_bytes - reported >= 1 << 20 || remaining == 0 {
                progress.set(Phase::Extracting {
                    processed_bytes,
                    total_bytes,
                });
                reported = processed_bytes;
            }
        }
        file.flush().await?;
        if member
            .crc
            .is_some_and(|expected| expected != checksum.finalize())
        {
            return Err(invalid("Archive member checksum mismatch"));
        }
    }
    if reader.read(&mut buffer[..1]).await? != 0 {
        return Err(invalid("Archive exceeds the verified size"));
    }
    Ok(())
}

pub(super) async fn reset(dir: &Path) -> io::Result<()> {
    match fs::remove_dir_all(dir.join(STAGE)).await {
        Err(err) if err.kind() == io::ErrorKind::NotFound => Ok(()),
        result => result,
    }
}

/// For a direct unpack the worker still has a reservation for the input as
/// well as the expected output. Defer larger expansions until we can resize it.
pub(super) async fn extract(
    path: &Path,
    password: Option<&str>,
    reserved: u64,
    reservation: Option<(&mut Reservation, &Path)>,
    progress: &Processing,
) -> io::Result<()> {
    let dir = path
        .parent()
        .ok_or_else(|| invalid("Missing archive directory"))?;
    let path = fs::canonicalize(dir).await?.join(
        path.file_name()
            .ok_or_else(|| invalid("Missing archive name"))?,
    );
    let kind = if path
        .extension()
        .is_some_and(|v| v.eq_ignore_ascii_case("rar"))
    {
        Format::Rar
    } else {
        Format::SevenZip
    };
    let manifest = timeout(Duration::from_secs(60), inspect(&path, kind, password))
        .await
        .map_err(|_| invalid("Archive listing timed out"))??;
    if let Some((space, destination)) = reservation {
        space.check(dir, destination, 0, manifest.bytes).await?;
    } else if manifest.bytes > reserved {
        return Err(invalid("Direct unpack requires a larger reservation"));
    }
    let stage = dir.join(STAGE);
    fs::create_dir(&stage).await?;
    timeout(Duration::from_secs(3600), async {
        let (mut child, mut stream) = reader(&path, kind, password, false).await?;
        write_stream(&mut stream, manifest, &stage, progress).await?;
        if !child.wait().await?.success() {
            return Err(invalid("Archive verification failed"));
        }
        Ok(())
    })
    .await
    .map_err(|_| invalid("Archive extraction timed out"))?
}

/// Prepare a verified, private result. The worker checks for pauses and
/// cancellation again before publishing it alongside any sidecar files.
pub(super) async fn publish(dir: &Path) -> io::Result<()> {
    let stage = dir.join(STAGE);
    let mut entries = fs::read_dir(&stage).await?;
    let mut moves = Vec::new();
    while let Some(entry) = entries.next_entry().await? {
        let target = dir.join(entry.file_name());
        match fs::symlink_metadata(&target).await {
            Err(e) if e.kind() == io::ErrorKind::NotFound => (),
            Err(e) => return Err(e),
            Ok(_) => return Err(invalid("Archive member conflicts with a downloaded file")),
        }
        moves.push((entry.path(), target));
    }
    for (from, to) in moves {
        fs::rename(from, to).await?;
    }
    fs::remove_dir(stage).await
}

pub(super) fn first_rar(filename: &str) -> bool {
    let name = filename.to_ascii_lowercase();
    let Some(stem) = name.strip_suffix(".rar") else {
        return false;
    };
    !matches!(stem.rsplit_once(".part"), Some((_, n)) if n.parse::<u32>().is_ok_and(|v| v != 1))
}

async fn primary_archive(dir: &Path) -> io::Result<Option<std::path::PathBuf>> {
    let mut entries = fs::read_dir(dir).await?;
    let mut archive = None;
    let mut incomplete = false;
    while let Some(entry) = entries.next_entry().await? {
        let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
        if first_rar(&name) {
            return Ok(Some(entry.path()));
        }
        if name.ends_with(".zip") {
            archive = Some(entry.path());
        }
        incomplete |= name.ends_with(".rar");
    }
    if archive.is_none() && incomplete {
        return Err(invalid("Missing first archive volume"));
    }
    Ok(archive)
}

pub(super) async fn prepare(
    dir: &Path,
    destination: &Path,
    space: &mut Reservation,
    password: Option<&str>,
    ready: bool,
    progress: &Processing,
    split: Option<&Split7z<'_>>,
) -> io::Result<bool> {
    if !ready {
        progress.set(Phase::Verifying { progress: None });
        reset(dir).await?;
        let path = if let Some(volumes) = split {
            volumes.first_on_disk(dir).await?
        } else if let Some(path) = primary_archive(dir).await? {
            path
        } else {
            return Ok(false);
        };
        extract(&path, password, 0, Some((space, destination)), progress).await?;
    }
    Ok(true)
}

#[cfg(test)]
mod tests;
