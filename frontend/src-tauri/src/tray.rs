use tauri::{menu::MenuBuilder, tray::TrayIconBuilder, AppHandle, Manager};

const ID: &str = "streamarr-tray";

pub fn open(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

#[cfg(target_os = "linux")]
fn has_host() -> bool {
    std::process::Command::new("gdbus")
        .args([
            "call",
            "--session",
            "--timeout",
            "1",
            "--dest",
            "org.freedesktop.DBus",
            "--object-path",
            "/org/freedesktop/DBus",
            "--method",
            "org.freedesktop.DBus.NameHasOwner",
            "org.kde.StatusNotifierWatcher",
        ])
        .output()
        .is_ok_and(|o| o.status.success() && o.stdout.starts_with(b"(true,"))
}

#[cfg(not(target_os = "linux"))]
fn has_host() -> bool {
    true
}

pub fn can_hide(app: &AppHandle) -> bool {
    app.tray_by_id(ID).is_some() && has_host()
}

pub fn install(app: &AppHandle) -> tauri::Result<bool> {
    // libappindicator-sys panics on Linux if neither shared library can be loaded.
    #[cfg(target_os = "linux")]
    if ![c"libayatana-appindicator3.so.1", c"libappindicator3.so.1"]
        .iter()
        .any(|name| {
            // SAFETY: static, NUL-terminated library names. Release only our probe handle.
            unsafe {
                let handle = libc::dlopen(name.as_ptr(), libc::RTLD_LAZY);
                if handle.is_null() {
                    return false;
                }
                libc::dlclose(handle);
                true
            }
        })
    {
        return Ok(false);
    }
    let Some(icon) = app.default_window_icon() else {
        return Ok(false);
    };
    let menu = MenuBuilder::new(app)
        .text("tray-open", "Streamarr öffnen")
        .text("tray-hide", "Ausblenden")
        .separator()
        .text("tray-quit", "Beenden")
        .build()?;
    TrayIconBuilder::with_id(ID)
        .icon(icon.clone())
        .tooltip("Streamarr")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "tray-open" => open(app),
            "tray-hide" if can_hide(app) => {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.hide();
                }
            }
            "tray-quit" => app.exit(0),
            _ => {}
        })
        .build(app)?;
    Ok(has_host())
}
