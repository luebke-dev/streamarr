//! Networkless Docker broker. One private local socket, one bounded request
//! per connection. Never interpret a container ID supplied by the caller.
use super::{game::Policy, receive, send, Action, Reply, Request, HANDSHAKE, SOCKET};
use crate::media::executor::{JobRequest, MediaHost};
use crate::runtime::{
    docker::{self, DockerRunner},
    local_apps::ProfileBusy,
};
use anyhow::{bail, ensure, Context, Result};
use std::fs::{self, File, OpenOptions, Permissions};
use std::os::unix::fs::{FileTypeExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::{path::Path, sync::Arc};
use tokio::{
    io::AsyncReadExt,
    net::{UnixListener, UnixStream},
    sync::{oneshot, Semaphore},
    time::timeout,
};

struct Service {
    valve_apparmor: bool,
    runner: DockerRunner,
    games: Option<Policy>,
    media: Option<MediaHost>,
}

fn listen(path: &Path) -> Result<(File, UnixListener, u32)> {
    let lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .mode(0o600)
        .write(true)
        .custom_flags(libc::O_NOFOLLOW)
        .open(path.with_extension("lock"))?;
    lock.try_lock().context("Runtime socket is already owned")?;
    match path.symlink_metadata() {
        Ok(meta) => {
            ensure!(
                meta.file_type().is_socket() && meta.uid() == lock.metadata()?.uid(),
                "Unexpected file at control socket"
            );
            fs::remove_file(path)?;
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => (),
        Err(e) => return Err(e.into()),
    }
    let listener = UnixListener::bind(path)?;
    fs::set_permissions(path, Permissions::from_mode(0o600))?;
    Ok((lock, listener, path.symlink_metadata()?.uid()))
}

pub(crate) async fn serve() -> Result<()> {
    let docker = DockerRunner::connect()?;
    let info = docker::inspect_self(&docker).await?;
    let owner = docker::owner(&info)?;
    let runner = DockerRunner::new(docker.clone(), owner.clone());
    runner.ping().await?;
    let games = crate::games_enabled()
        .then(|| Policy::discover(&info))
        .transpose()?;
    let (_exclusive, listener, uid) = listen(Path::new(SOCKET))?;
    let media = if crate::media::enabled() {
        Some(MediaHost::discover(docker, &info, owner).await?)
    } else {
        None
    };
    let valve_apparmor = games.is_some()
        && crate::runtime::steam::permitted()
        && tokio::time::timeout(std::time::Duration::from_secs(2), runner.valve_apparmor())
            .await
            .unwrap_or(false);
    let service = Arc::new(Service {
        valve_apparmor,
        runner,
        games,
        media,
    });
    let slots = Arc::new(Semaphore::new(256));
    let mut stop = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())?;
    log::info!("Docker runtime ready on private control socket");
    loop {
        let (permit, mut socket) = tokio::select! {
            _=stop.recv()=>return Ok(()),
            result=async {
                let permit=slots.clone().acquire_owned().await?;
                let (socket,_)=listener.accept().await?;
                Ok::<_,anyhow::Error>((permit,socket))
            }=>result?,
        };
        if !socket.peer_cred().is_ok_and(|cred| cred.uid() == uid) {
            continue;
        }
        let service = service.clone();
        tokio::spawn(async move {
            let _slot = permit;
            let response = match service.dispatch(&mut socket).await {
                Ok(reply) => reply,
                Err(err) if err.is::<ProfileBusy>() => Reply::Busy,
                Err(err) if err.is::<crate::runtime::installation::IncompatibleRunner>() => {
                    Reply::IncompatibleRunner
                }
                Err(err) => {
                    // Never echo Docker, file or environment details to a caller.
                    log::warn!("Runtime operation failed: {err}");
                    Reply::Rejected
                }
            };
            if !matches!(
                timeout(HANDSHAKE, send(&mut socket, &response)).await,
                Ok(Ok(()))
            ) {
                // A caller lost during an image pull cannot own the new game.
                if let Reply::GameStarted(started) = response {
                    if let Ok(Some(id)) = service.runner.owned(&started.name).await {
                        let _ = service.runner.stop_container(&id).await;
                    }
                }
            }
        });
    }
}

impl Service {
    fn games(&self) -> Result<&Policy> {
        self.games.as_ref().context("Gaming is disabled")
    }
    fn media(&self) -> Result<&MediaHost> {
        self.media.as_ref().context("Media is disabled")
    }

    async fn dispatch(&self, socket: &mut UnixStream) -> Result<Reply> {
        match timeout(HANDSHAKE, receive(socket)).await?? {
            Request::Ping => {
                self.runner.ping().await?;
                Ok(Reply::Ready {
                    valve_apparmor: self.valve_apparmor,
                })
            }
            Request::CheckHome { owner, app } => {
                let profile = self.games()?;
                let user = owner.to_string();
                ensure!(
                    app.len() <= 192 && app.starts_with(&format!("{user}-")),
                    "Invalid home"
                );
                if crate::runtime::local_apps::host_managed(&user, &app)? {
                    return Ok(Reply::HostManaged);
                }
                let folder = crate::runtime::workload::sanitize_title(&app);
                let home = format!("{}/apps_state/{user}/{folder}", profile.state);
                // A game container may outlive a Coordinator crash.
                ensure!(!self.runner.mounted(&home).await?, ProfileBusy);
                Ok(Reply::Ok)
            }
            Request::Start(request) => {
                let policy = self.games()?;
                let (app, session) = policy.resolve(*request)?;
                let started = self.runner.start_container(&app, &session, policy).await?;
                Ok(Reply::GameStarted(started))
            }
            Request::MountedBuilds => {
                self.games()?;
                Ok(Reply::Builds(self.runner.mounted_builds().await?))
            }
            Request::CheckGone { id } => {
                self.games()?;
                self.runner.check_gone(&id).await?;
                Ok(Reply::Ok)
            }
            Request::Game { name, action } => self.game(socket, &name, action).await,
            Request::Sweep {
                active,
                min_age_secs,
            } => {
                self.games()?;
                ensure!(min_age_secs >= 0, "Invalid sweep age");
                Ok(Reply::Removed(
                    self.runner
                        .sweep_orphan_containers(&active, min_age_secs)
                        .await,
                ))
            }
            Request::RemoveMedia { name } => {
                self.media()?.remove(&name).await?;
                Ok(Reply::Ok)
            }
            Request::Media(job) => self.start_media(socket, *job).await,
        }
    }

    async fn game(&self, socket: &mut UnixStream, name: &str, action: Action) -> Result<Reply> {
        self.games()?;
        let Some(id) = self.runner.owned(name).await? else {
            return match action {
                Action::Wait => Ok(Reply::Exit(-1)),
                Action::Stop => Ok(Reply::Ok),
                _ => bail!("Game no longer exists"),
            };
        };
        match action {
            Action::Wait => {
                let mut byte = [0];
                tokio::select! {
                    code=self.runner.wait_for_exit(&id)=>return Ok(Reply::Exit(code)),
                    _=socket.read(&mut byte)=>bail!("Disconnected game observer"),
                }
            }
            Action::TestReady => return Ok(Reply::TestReady(self.runner.test_ready(&id).await?)),
            Action::Stop => self.runner.stop_container(&id).await?,
            Action::Address => return Ok(Reply::Address(self.runner.gamepad_address(&id).await?)),
            Action::Stats => return Ok(Reply::Usage(self.runner.get_container_stats(&id).await?)),
            Action::Logs { lines } => {
                self.runner
                    .dump_container_logs(&id, lines.clamp(1, 200))
                    .await
            }
            Action::Resize { width, height } => self.runner.resize(&id, width, height).await?,
        }
        Ok(Reply::Ok)
    }

    async fn start_media(&self, socket: &mut UnixStream, job: JobRequest) -> Result<Reply> {
        let media = self.media()?;
        let (mut reader, mut writer) = socket.split();
        let (started, ready) = oneshot::channel();
        let (abort, cancel) = oneshot::channel();
        let run = media.run(job, started, cancel);
        let notify = async {
            ready.await.context("Media failed to start")?;
            timeout(HANDSHAKE, send(&mut writer, &Reply::MediaStarted)).await?
        };
        let work = async { tokio::join!(run, notify) };
        tokio::pin!(work);
        let mut byte = [0];
        let (result, sent) = tokio::select! {
            result=&mut work=>result,
            _=reader.read(&mut byte)=>{
                let _=abort.send(());
                work.await
            }
        };
        let ok = result?;
        sent?;
        Ok(Reply::MediaFinished(ok))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn socket_is_exclusive_private_and_never_replaces_regular_files() {
        let path = std::env::temp_dir().join(format!(
            "coordinator-{}.sock",
            uuid::Uuid::new_v4().simple()
        ));
        let bound = listen(&path).unwrap();
        assert_eq!(path.metadata().unwrap().permissions().mode() & 0o777, 0o600);
        assert!(listen(&path).is_err());
        drop(bound);
        drop(listen(&path).unwrap());
        fs::remove_file(&path).unwrap();
        fs::write(&path, "keep").unwrap();
        assert!(listen(&path).is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), "keep");
        fs::remove_file(&path).unwrap();
        fs::remove_file(path.with_extension("lock")).unwrap();
    }
}
