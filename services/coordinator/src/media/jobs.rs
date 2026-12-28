//! Bound jobs to an individual runner. Shared storage leases prevent a new
//! dispatch from overwriting an HLS playlist or a sprite set still being built.
use super::{
    executor::{Plan, Source, Work, LOG_BYTES},
    files, gpu, recipe, Media, Runner,
};
use axum::{
    extract::{Path as Param, State},
    http::{HeaderMap, StatusCode},
    Json,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    fs::File,
    io::Write,
    os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
    time::{Duration, Instant},
};
use tokio::sync::oneshot;
use uuid::Uuid;

const MAX_ACTIVE: usize = 64;
const MAX_RECORDS: usize = 512;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Start {
    session_id: String,
    input_path: String,
    #[serde(default)]
    content_id: Option<Uuid>,
    #[serde(default)]
    hls: Option<recipe::Hls>,
    #[serde(default)]
    optimize: Option<recipe::Optimize>,
    #[serde(default)]
    cache_key: Option<String>,
    #[serde(default)]
    gpu: Option<String>,
    #[serde(default)]
    image: Option<String>,
    #[serde(default)]
    limit: usize,
}

pub(super) struct Job {
    labels: HashMap<&'static str, String>,
    status: &'static str,
    started: Instant,
    stopped: Option<Instant>,
    cancel: Option<oneshot::Sender<()>>,
    log: String,
    gpu: Option<String>,
}

impl Job {
    pub fn expired(&self) -> bool {
        self.stopped
            .is_some_and(|t| t.elapsed() > Duration::from_secs(7200))
    }
    fn video(&self) -> bool {
        self.labels.contains_key("transcode.session_id")
            || self.labels.contains_key("optimization.session_id")
    }
    fn info(&self, id: &str) -> Value {
        json!({
            "task_id":id, "status":self.status, "labels":self.labels, "gpu":self.gpu,
            "age_seconds":self.started.elapsed().as_secs()
        })
    }
}

impl Media {
    pub(super) fn job_counts(&self) -> (usize, usize, usize) {
        self.jobs
            .lock()
            .values()
            .filter(|j| j.stopped.is_none())
            .fold((0, 0, 0), |(v, a, background), job| {
                if job.labels.contains_key("optimization.session_id") {
                    (v, a, background + 1)
                } else if job.video() {
                    (v + 1, a, background)
                } else {
                    (v, a + 1, background)
                }
            })
    }
}

pub(super) async fn list(
    State(runner): State<Runner>,
    headers: HeaderMap,
) -> Result<Json<Vec<Value>>, StatusCode> {
    runner.authorize(&headers)?;
    Ok(Json(
        runner
            .jobs
            .lock()
            .iter()
            .map(|(id, j)| j.info(id))
            .collect(),
    ))
}

pub(super) async fn get(
    State(runner): State<Runner>,
    headers: HeaderMap,
    Param(id): Param<String>,
) -> Result<Json<Value>, StatusCode> {
    runner.authorize(&headers)?;
    let records = runner.jobs.lock();
    let job = records.get(&id).ok_or(StatusCode::NOT_FOUND)?;
    let mut result = job.info(&id);
    result["logs"] = json!(job.log);
    Ok(Json(result))
}

pub(super) async fn cancel(
    State(runner): State<Runner>,
    headers: HeaderMap,
    Param(id): Param<String>,
) -> Result<StatusCode, StatusCode> {
    runner.authorize(&headers)?;
    stop_writer(&runner, &id).await?;
    runner.jobs.lock().remove(&id);
    Ok(StatusCode::NO_CONTENT)
}

async fn stop_writer(runner: &Media, id: &str) -> Result<(), StatusCode> {
    if let Some(job) = runner.jobs.lock().get_mut(id) {
        if let Some(tx) = job.cancel.take() {
            let _ = tx.send(());
        }
    }
    // A seek must not start writing into the same output while the previous
    // process is being stopped.
    for _ in 0..100 {
        if !runner
            .jobs
            .lock()
            .get(id)
            .is_some_and(|j| j.stopped.is_none())
        {
            return Ok(());
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    Err(StatusCode::GATEWAY_TIMEOUT)
}

/// A power loss can leave an *unlocked* marker which would permanently
/// exclude old HLS files from storage cleanup. Acquire both leases exactly
/// as a new launch would. Never clear a marker based on age alone.
pub(super) fn reap_abandoned(directory: &Path, age: Duration) {
    let Ok(items) = std::fs::read_dir(directory) else {
        return;
    };
    for entry in items.flatten() {
        let path = entry.path();
        if !matches!(
            path.extension().and_then(|s| s.to_str()),
            Some("lock" | "writer" | "result")
        ) {
            continue;
        }
        let Some(key) = path
            .file_stem()
            .and_then(|n| n.to_str())
            .and_then(|s| s.strip_prefix(".runner-"))
            .filter(|s| files::safe_id(s))
        else {
            continue;
        };
        let Ok(meta) = entry.metadata() else { continue };
        if meta.is_file()
            && meta
                .modified()
                .ok()
                .and_then(|v| v.elapsed().ok())
                .is_some_and(|v| v >= age)
        {
            if path.extension().is_some_and(|ext| ext == "result") {
                if files::cache_id(key) {
                    drop(Lease::exclusive(path, false));
                }
            } else {
                drop(Lease::acquire(directory, key));
            }
        }
    }
}

struct Lease {
    file: File,
    path: PathBuf,
    child: Option<PathBuf>,
}

pub(super) fn same_file(file: &File, path: &Path) -> bool {
    matches!((file.metadata(), path.symlink_metadata()),(Ok(fd),Ok(entry))
        if fd.is_file() && fd.dev() == entry.dev() && fd.ino() == entry.ino())
}

impl Drop for Lease {
    fn drop(&mut self) {
        if let Some(path) = self.child.take() {
            // If the engine disconnected, an orphan may still own this lock.
            // Leave it in place until the next launcher can take it.
            let _ = Lease::exclusive(path, false);
        }
        if same_file(&self.file, &self.path) {
            let _ = std::fs::remove_file(&self.path);
        }
    }
}

impl Lease {
    fn exclusive(path: PathBuf, create: bool) -> Result<Option<Self>, StatusCode> {
        let file = match File::options()
            .write(true)
            .create(create)
            .truncate(false)
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(&path)
        {
            Ok(f) => f,
            Err(e) if !create && e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(_) => return Err(StatusCode::SERVICE_UNAVAILABLE),
        };
        file.try_lock().map_err(|_| StatusCode::CONFLICT)?;
        // A previous owner may have unlinked the entry between open and lock.
        if !same_file(&file, &path) {
            return Err(StatusCode::CONFLICT);
        }
        Ok(Some(Self {
            file,
            path,
            child: None,
        }))
    }

    fn acquire(dir: &Path, key: &str) -> Result<Self, StatusCode> {
        let path = dir.join(format!(".runner-{key}.lock"));
        let lease = Self::exclusive(path, true)?.ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        // Check the worker lock as well as the coordinator lock.
        drop(Self::exclusive(lease.path.with_extension("writer"), false)?);
        Ok(lease)
    }

    fn prepare_child(&mut self, id: &str) -> std::io::Result<String> {
        let path = self.path.with_extension("writer");
        let mut file = File::options()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&path)?;
        self.child = Some(path.clone());
        writeln!(file, "{id}")?;
        // Only a random job ID. FFmpeg runs as an unprivileged user.
        file.set_permissions(std::fs::Permissions::from_mode(0o644))?;
        Ok(path.to_string_lossy().into_owned())
    }
}

fn prepare_sprites(folder: &Path) -> std::io::Result<()> {
    let parent = folder.parent().unwrap();
    for dir in [parent, folder] {
        if let Err(e) = std::fs::create_dir(dir) {
            if e.kind() != std::io::ErrorKind::AlreadyExists || !dir.symlink_metadata()?.is_dir() {
                return Err(e);
            }
        } else if unsafe { libc::geteuid() } == 0 {
            std::os::unix::fs::chown(dir, Some(1001), Some(1001))?;
        }
    }
    for entry in std::fs::read_dir(folder)? {
        let path = entry?.path();
        if path
            .file_name()
            .and_then(|n| n.to_str())
            .is_some_and(|n| n == ".complete" || (n.starts_with("sprite_") && n.ends_with(".webp")))
        {
            std::fs::remove_file(path)?;
        }
    }
    Ok(())
}

pub(super) async fn start(
    State(runner): State<Runner>,
    headers: HeaderMap,
    Json(spec): Json<Start>,
) -> Result<(StatusCode, Json<Value>), StatusCode> {
    runner.authorize(&headers)?;
    if !files::safe_id(&spec.session_id)
        || [
            spec.hls.is_some(),
            spec.cache_key.is_some(),
            spec.optimize.is_some(),
        ]
        .into_iter()
        .filter(|v| *v)
        .count()
            != 1
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let folder = spec
        .cache_key
        .as_deref()
        .map(recipe::sprite_folder)
        .transpose()
        .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    let key = spec.cache_key.as_ref().unwrap_or(&spec.session_id).clone();
    let executor = runner.executor()?.clone();
    let path = spec.input_path;
    let (source, mut lease) = tokio::task::spawn_blocking(move || {
        Ok::<_, StatusCode>((
            Source::open(path)?,
            Lease::acquire(Path::new("/temp"), &key)?,
        ))
    })
    .await
    .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)??;
    let mut labels = HashMap::new();
    let mut gpu = None;
    let codec = if let Some(hls) = &spec.hls {
        Some(hls.codec())
    } else {
        spec.optimize.as_ref().map(recipe::Optimize::codec)
    }
    .transpose()
    .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if let Some(codec) = codec {
        if let Some(content) = spec.content_id {
            labels.insert("content_id", content.to_string());
        }
        if !matches!(codec, "copy" | "vp9") {
            let which = spec.gpu.as_deref().unwrap_or("auto");
            if which != "cpu" {
                gpu = gpu::choose(&runner.devices().await, which, "video", Some(codec))
                    .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?
                    .cloned();
            }
        }
    }
    let plan;
    if let Some(settings) = spec.optimize {
        labels.insert("optimization.session_id", spec.session_id.clone());
        plan = Plan::Optimize {
            session: spec.session_id,
            settings,
        };
    } else if let Some(hls) = spec.hls {
        labels.insert("transcode.session_id", spec.session_id.clone());
        labels.insert("transcode.type", "hls".into());
        let fast = if let Some(card) = gpu.as_ref().filter(|g| g.engine() == "nvenc") {
            let count = runner
                .jobs
                .lock()
                .values()
                .filter(|j| j.stopped.is_none() && j.gpu.as_ref() == Some(&card.id))
                .count();
            super::gpu::encoder_busy(card, count).await
        } else {
            false
        };
        plan = Plan::Hls {
            session: spec.session_id,
            settings: hls,
            fast,
        };
    } else {
        labels.insert("trickplay.session_id", spec.session_id);
        labels.insert("trickplay.type", "sprite".into());
        let key = spec.cache_key.ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
        labels.insert("trickplay.cache_key", key.clone());
        plan = Plan::Sprites { key };
    }
    let device = gpu.as_ref().map(|g| g.id.clone());
    let work = Work::new(plan, Some(source), gpu, spec.image.as_deref())?;
    let id = work.id().to_owned();
    // Background work yields the encoder to a real playback. Keep its final
    // job status so the library worker can safely discard incomplete output.
    if labels.contains_key("transcode.session_id") {
        let active = runner
            .jobs
            .lock()
            .iter()
            .find(|(_, j)| j.stopped.is_none() && j.labels.contains_key("optimization.session_id"))
            .map(|(id, _)| id.clone());
        if let Some(background) = active {
            stop_writer(&runner, &background).await?;
        }
    }
    let (tx, rx) = oneshot::channel();
    let job = Job {
        status: "running",
        started: Instant::now(),
        stopped: None,
        cancel: Some(tx),
        labels,
        log: String::new(),
        gpu: device,
    };
    let response = job.info(&id);
    {
        let mut jobs = runner.jobs.lock();
        if jobs.len() >= MAX_RECORDS {
            if let Some(old) = jobs
                .iter()
                .filter_map(|(id, j)| j.stopped.map(|t| (t, id.clone())))
                .min()
            {
                jobs.remove(&old.1);
            }
        }
        let limit = if job.labels.contains_key("optimization.session_id") {
            1
        } else if spec.limit == 0 {
            MAX_ACTIVE
        } else {
            spec.limit.min(MAX_ACTIVE)
        };
        if jobs
            .values()
            .filter(|j| j.stopped.is_none() && j.video() == job.video())
            .count()
            >= limit
        {
            return Err(StatusCode::TOO_MANY_REQUESTS);
        }
        jobs.insert(id.clone(), job);
    }
    let (ready, started) = oneshot::channel();
    tokio::spawn(async move {
        let result = async {
            let witness = lease.prepare_child(&id)?;
            if let Some(target) = folder.clone() {
                tokio::task::spawn_blocking(move || prepare_sprites(&target)).await??;
            }
            executor.launch(work, witness, rx, ready).await
        }
        .await;
        let (ok, log) = match result {
            Ok((true, log)) => {
                let success = match folder {
                    Some(folder) => tokio::fs::write(folder.join(".complete"), b"")
                        .await
                        .is_ok(),
                    None => true,
                };
                (success, log)
            }
            Ok(result) => result,
            Err(e) => {
                log::warn!("Media job {id} failed: {e}");
                (false, "Unable to run media job".into())
            }
        };
        drop(lease);
        if let Some(job) = runner.jobs.lock().get_mut(&id) {
            job.status = if ok { "completed" } else { "failed" };
            job.stopped = Some(Instant::now());
            job.log = log.chars().take(LOG_BYTES).collect();
            job.cancel = None;
        }
    });
    started.await.map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    Ok((StatusCode::CREATED, Json(response)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cleanup_reclaims_only_abandoned_markers() {
        let dir = std::env::temp_dir().join(Uuid::new_v4().simple().to_string());
        std::fs::create_dir(&dir).unwrap();
        let lease = Lease::acquire(&dir, "live").unwrap();
        let stale = dir.join(".runner-old.lock");
        let writer = dir.join(".runner-sibling.writer");
        let other = dir.join("other.lock");
        let link = dir.join(".runner-foo.writer");
        for file in [&stale, &writer, &other] {
            File::create(file).unwrap();
        }
        std::os::unix::fs::symlink(&other, &link).unwrap();
        let child = File::open(&writer).unwrap();
        child.try_lock_shared().unwrap();
        reap_abandoned(&dir, Duration::from_secs(60));
        assert!(stale.exists());
        reap_abandoned(&dir, Duration::ZERO);
        assert!(lease.path.exists() && writer.exists() && !stale.exists());
        drop(child);
        reap_abandoned(&dir, Duration::ZERO);
        assert!(!writer.exists() && other.exists() && link.is_symlink());
        drop(lease);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn only_a_single_writer_across_hosts_including_orphaned_containers() {
        let root = std::env::temp_dir().join(Uuid::new_v4().simple().to_string());
        std::fs::create_dir(&root).unwrap();
        let mut lease = Lease::acquire(&root, "session").unwrap();
        assert!(matches!(
            Lease::acquire(&root, "session"),
            Err(StatusCode::CONFLICT)
        ));
        let name = lease.prepare_child("job").unwrap();
        let orphan = File::open(&name).unwrap();
        orphan.try_lock_shared().unwrap();
        drop(lease);
        assert!(matches!(
            Lease::acquire(&root, "session"),
            Err(StatusCode::CONFLICT)
        ));
        let free = Lease::acquire(&root, "separate").unwrap();
        drop(orphan);
        let another = Lease::acquire(&root, "session").unwrap();
        assert!(!Path::new(&name).exists());
        drop(another);
        drop(free);
        std::fs::remove_dir(&root).unwrap();
    }
}
