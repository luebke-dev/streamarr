//! Grant only the requested camera or microphone to the bundled main UI.
//! No display capture, persistent permissions or permissions for remote content.
use gtk::prelude::*;
use std::cell::Cell;
use std::time::{Duration, Instant};
use tauri::Manager;
use webkit2gtk::{
    PermissionRequestExt, SettingsExt, UserMediaPermissionRequest, UserMediaPermissionRequestExt,
    WebProcessTerminationReason, WebViewExt,
};

fn bundled(uri: &str) -> bool {
    tauri::Url::parse(uri)
        .is_ok_and(|url| url.scheme() == "tauri" && url.host_str() == Some("localhost"))
}

fn recoverable(reason: WebProcessTerminationReason, elapsed: Option<Duration>) -> bool {
    matches!(
        reason,
        WebProcessTerminationReason::Crashed | WebProcessTerminationReason::ExceededMemoryLimit
    ) && elapsed.map_or(true, |age| age >= Duration::from_secs(60))
}

pub fn install(window: &tauri::WebviewWindow) -> tauri::Result<()> {
    let app = window.app_handle().clone();
    window.with_webview(move |webview| {
        let view = webview.inner();
        let recovered = Cell::new(None::<Instant>);
        view.connect_web_process_terminated(move |view, reason| {
            if !view.uri().is_some_and(|uri| bundled(&uri))
                || !recoverable(reason, recovered.get().map(|time| time.elapsed()))
            {
                return;
            }
            recovered.set(Some(Instant::now()));
            log::warn!("WebKit terminated ({reason:?}), returning to the library");
            let app = app.clone();
            let view = view.downgrade();
            gtk::glib::MainContext::default().spawn_local(async move {
                // Detach local renderers off the GTK thread. Never replay a launch URL,
                // re-request device capture or end the server-side game on a UI crash.
                let _ = tauri::async_runtime::spawn_blocking(move || {
                    let state = app.state::<crate::AppState>();
                    state.playback().stop();
                    state.games().stop();
                })
                .await;
                if let Some(view) = view.upgrade() {
                    view.load_uri("tauri://localhost/");
                }
            });
        });
        if let Some(settings) = WebViewExt::settings(&view) {
            settings.set_enable_media_stream(true);
            settings.set_enable_webrtc(true);
        }
        view.connect_permission_request(|view, request| {
            let Some(media) = request.downcast_ref::<UserMediaPermissionRequest>() else {
                return false;
            };
            if !view.uri().is_some_and(|uri| bundled(&uri)) {
                request.deny();
                return true;
            }
            let question = match (media.is_for_audio_device(), media.is_for_video_device()) {
                (true, false) => "Mikrofon für Streamarr freigeben?",
                (false, true) => "Kamera für Streamarr freigeben?",
                _ => {
                    request.deny();
                    return true;
                }
            };
            let parent = view
                .toplevel()
                .and_then(|w| w.downcast::<gtk::Window>().ok());
            let dialog = gtk::MessageDialog::new(
                parent.as_ref(),
                gtk::DialogFlags::MODAL,
                gtk::MessageType::Question,
                gtk::ButtonsType::YesNo,
                question,
            );
            dialog.set_default_response(gtk::ResponseType::No);
            let request = request.clone();
            dialog.connect_response(move |dialog, response| {
                if response == gtk::ResponseType::Yes {
                    request.allow()
                } else {
                    request.deny()
                }
                dialog.hide()
            });
            dialog.show();
            true
        });
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn restrict_ui_recovery_to_the_bundle_and_avoid_restart_loops() {
        use WebProcessTerminationReason::*;
        assert!(bundled("tauri://localhost/play/movie"));
        assert!(!bundled("https://localhost/login"));
        assert!(!bundled("tauri://localhost.example.org/"));
        assert!(recoverable(Crashed, None));
        assert!(recoverable(
            ExceededMemoryLimit,
            Some(Duration::from_secs(65))
        ));
        assert!(!recoverable(Crashed, Some(Duration::from_millis(59_999))));
        assert!(recoverable(Crashed, Some(Duration::from_secs(60))));
        assert!(!recoverable(TerminatedByApi, None));
    }
}
