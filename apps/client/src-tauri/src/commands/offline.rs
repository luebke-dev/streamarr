use crate::AppState;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use serde_json::{json, Value};
use std::{
    io::Write,
    path::PathBuf,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use streamarr_desktop_player::session::TokenStore;
use tauri::{Emitter, State};
use uuid::Uuid;

// The existing keyring session namespaces files. The server authorizes downloads.
pub fn identity(state: &AppState) -> Option<Value> {
    let token = state.tokens.lock().ok()?.load()?.refresh_token?;
    let claims: Value =
        serde_json::from_slice(&URL_SAFE_NO_PAD.decode(token.split('.').nth(1)?).ok()?).ok()?;
    let exp = claims["exp"].as_u64()?;
    if claims["type"] != "refresh"
        || exp <= SystemTime::now().duration_since(UNIX_EPOCH).ok()?.as_secs()
    {
        return None;
    }
    let user = claims["sub"].as_str()?;
    if user.is_empty() {
        return None;
    }
    let profiles = state.profiles.lock().ok()?;
    let profile = profiles.active()?;
    Some(json!({"owner":URL_SAFE_NO_PAD.encode(format!("{}\0{}",profile.id,user)), "exp":exp}))
}

fn directory(state: &AppState) -> Result<PathBuf, String> {
    let id = identity(state).ok_or("Keine aktive Anmeldung")?;
    Ok(state
        .config_root
        .join("downloads")
        .join(id["owner"].as_str().ok_or("Profil fehlt")?))
}

pub fn file(state: &AppState, key: Uuid) -> Result<PathBuf, String> {
    Ok(directory(state)?.join(key.to_string()))
}

#[tauri::command]
pub fn offline_files(state: State<'_, AppState>) -> Result<Value, String> {
    let dir = directory(&state)?;
    let mut items = vec![];
    if dir.exists() {
        for entry in std::fs::read_dir(dir).map_err(|e| e.to_string())?.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if Uuid::parse_str(&name).is_ok() {
                if let Ok(meta) = entry.metadata() {
                    if meta.is_file() {
                        items.push(json!({"mediaGuid":name,"bytes":meta.len()}))
                    }
                }
            }
        }
    }
    Ok(json!({"items":items}))
}
// The webview renders books and plays music. Keep local paths private and resolve
// the download key under the same signed-in profile as the native player.
#[tauri::command]
pub async fn offline_content(
    state: State<'_, AppState>,
    key: String,
) -> Result<tauri::ipc::Response, String> {
    let path = file(&state, parse(&key)?)?;
    tauri::async_runtime::spawn_blocking(move || {
        let metadata = path.symlink_metadata().map_err(|e| e.to_string())?;
        if !metadata.is_file() || metadata.len() > 192 * 1024 * 1024 {
            return Err("Ungültige Datei oder Datei zu groß".to_string());
        }
        let bytes = std::fs::read(path).map_err(|e| e.to_string())?;
        Ok(tauri::ipc::Response::new(bytes))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub fn offline_delete(state: State<'_, AppState>, key: String) -> Result<bool, String> {
    let path = file(&state, parse(&key)?)?;
    let _ = std::fs::remove_file(path.with_extension("part"));
    match std::fs::remove_file(path) {
        Ok(()) => Ok(true),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e.to_string()),
    }
}
fn parse(s: &str) -> Result<Uuid, String> {
    Uuid::parse_str(s).map_err(|_| "Ungültige ID".into())
}

#[tauri::command]
pub async fn offline_download(
    app: tauri::AppHandle,
    state: State<'_, AppState>,
    key: String,
    media: String,
    source: String,
) -> Result<(), String> {
    let dest = file(&state, parse(&key)?)?;
    let server = state.device_server();
    let token = state
        .tokens
        .lock()
        .unwrap()
        .load()
        .ok_or("Anmeldung fehlt")?
        .access_token;
    let url = format!(
        "{}/api/media/{}/files/{}/download",
        server.base_url(),
        parse(&media)?,
        parse(&source)?
    );
    let client = crate::api::pinned_client(&server).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(dest.parent().unwrap()).map_err(|e| e.to_string())?;
    let part = dest.with_extension("part");
    // A previous process may have crashed while writing a partial file.
    static ACTIVE: std::sync::OnceLock<std::sync::Mutex<std::collections::HashSet<PathBuf>>> =
        std::sync::OnceLock::new();
    let active = ACTIVE.get_or_init(Default::default);
    if !active.lock().unwrap().insert(part.clone()) {
        return Err("Download läuft bereits".into());
    }
    let _ = std::fs::remove_file(&part);
    let mut out = std::fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&part)
        .map_err(|e| {
            active.lock().unwrap().remove(&part);
            e.to_string()
        })?;
    tauri::async_runtime::spawn(async move {
        let result: Result<u64, String> = async {
            let mut response = client
                .get(url)
                .bearer_auth(token)
                .timeout(Duration::from_secs(86400))
                .send()
                .await
                .map_err(|_| "Download fehlgeschlagen")?;
            if response.status() != reqwest::StatusCode::OK {
                return Err(format!("HTTP {}", response.status()));
            }
            let total = response.content_length().unwrap_or_default();
            let mut bytes = 0;
            let mut last = Instant::now();
            while let Some(chunk) = response
                .chunk()
                .await
                .map_err(|_| "Download unterbrochen")?
            {
                out.write_all(&chunk).map_err(|e| e.to_string())?;
                bytes += chunk.len() as u64;
                if last.elapsed().as_millis() > 300 {
                    if !part.exists() {
                        return Err("Abgebrochen".into());
                    }
                    let _ = app.emit(
                        "download:progress",
                        json!({"mediaGuid":key,"downloaded":bytes,"total":total}),
                    );
                    last = Instant::now();
                }
            }
            if bytes == 0 || (total > 0 && bytes != total) {
                return Err("Unvollständige Datei".into());
            }
            out.sync_all().map_err(|e| e.to_string())?;
            drop(out);
            std::fs::rename(&part, dest).map_err(|e| e.to_string())?;
            Ok(bytes)
        }
        .await;
        active.lock().unwrap().remove(&part);
        match result {
            Ok(bytes) => {
                let _ = app.emit("download:done", json!({"mediaGuid":key,"bytes":bytes}));
            }
            Err(message) => {
                let _ = std::fs::remove_file(&part);
                let _ = app.emit("download:error", json!({"mediaGuid":key,"message":message}));
            }
        }
    });
    Ok(())
}
