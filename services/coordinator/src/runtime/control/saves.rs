//! Backups stay on the coordinator. The broker never receives storage credentials.
pub(super) async fn after_stop(name: &str, owner: &str, app: Option<&str>) -> anyhow::Result<()> {
    let (Some(config), Some(app)) = (std::env::var_os("COORDINATOR_SAVE_CONFIG"), app) else {
        return Ok(());
    };
    if config.is_empty()
        || owner.is_empty()
        || app.is_empty()
        || crate::runtime::workload::guest_home(app)
    {
        return Ok(());
    }
    let mut command = tokio::process::Command::new("/usr/bin/python3");
    command
        .args(["-I", "/usr/local/lib/coordinator_saves.py", "backup"])
        .arg(config)
        .args(["--", owner, app])
        .kill_on_drop(true);
    match tokio::time::timeout(std::time::Duration::from_secs(60), command.status()).await {
        Ok(Ok(status)) if status.success() => {}
        result => log::error!("Game save backup failed for {}: {:?}", name, result),
    }
    Ok(())
}
