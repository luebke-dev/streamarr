//! Grant only the requested camera or microphone to the bundled main UI.
//! No display capture, persistent permissions or permissions for remote content.
use gtk::prelude::*;
use webkit2gtk::{
    PermissionRequestExt, SettingsExt, UserMediaPermissionRequest, UserMediaPermissionRequestExt,
    WebViewExt,
};
pub fn install(window: &tauri::WebviewWindow) -> tauri::Result<()> {
    window.with_webview(|webview| {
        let view = webview.inner();
        if let Some(settings) = WebViewExt::settings(&view) {
            settings.set_enable_media_stream(true);
            settings.set_enable_webrtc(true);
        }
        view.connect_permission_request(|view, request| {
            let Some(media) = request.downcast_ref::<UserMediaPermissionRequest>() else {
                return false;
            };
            let origin = view.uri().and_then(|uri| tauri::Url::parse(&uri).ok());
            if !origin
                .is_some_and(|url| url.scheme() == "tauri" && url.host_str() == Some("localhost"))
            {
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
