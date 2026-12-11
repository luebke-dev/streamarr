use gtk::glib::object::ObjectType;
use gtk::prelude::*;
use std::sync::{Arc, OnceLock};
use streamarr_desktop_player::libmpv::{InProcessPlayer, Libmpv};
use streamarr_desktop_player::mpv::PlayerOptions;
use streamarr_media_lib::render;
static FAILED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
static EARLY_LIBMPV: OnceLock<Arc<Libmpv>> = OnceLock::new();
extern "C" {
    fn gdk_wayland_window_get_wl_surface(window: *mut std::ffi::c_void) -> *mut std::ffi::c_void;
    fn gdk_wayland_display_get_wl_display(display: *mut std::ffi::c_void) -> *mut std::ffi::c_void;
}
fn main() {
    let mpv = Arc::new(Libmpv::create().unwrap());
    EARLY_LIBMPV.set(mpv.clone()).ok();
    gtk::init().unwrap();
    // Reproduce the workstation's comma-decimal GTK locale without touching another process.
    unsafe {
        libc::setlocale(libc::LC_NUMERIC, c"de_DE.UTF-8".as_ptr());
    }
    eprintln!(
        "LOCALE unguarded resume option: {:?}",
        mpv.set_option("start", "1.500")
    );
    let window = gtk::Window::new(gtk::WindowType::Toplevel);
    window.set_title("Streamarr embedded render check");
    window.set_default_size(960, 540);
    window.set_app_paintable(true);
    if let Some(visual) = gtk::prelude::WidgetExt::screen(&window).and_then(|s| s.rgba_visual()) {
        window.set_visual(Some(&visual));
    }
    window.connect_draw(|_, cr| {
        cr.set_operator(gtk::cairo::Operator::Source);
        cr.set_source_rgba(0., 0., 0., 0.);
        cr.paint().ok();
        gtk::glib::Propagation::Proceed
    });
    window.connect_delete_event(|_, _| {
        gtk::main_quit();
        gtk::glib::Propagation::Proceed
    });
    window.show_all();
    let w = window.clone();
    gtk::glib::timeout_add_local_once(std::time::Duration::from_millis(400), move || {
        let gdkw = w.window().unwrap();
        let display = gdkw.display();
        let handles = render::WindowHandles {
            surface: unsafe { gdk_wayland_window_get_wl_surface(gdkw.as_ptr() as *mut _) } as usize,
            display: unsafe { gdk_wayland_display_get_wl_display(display.as_ptr() as *mut _) }
                as usize,
            width: 960,
            height: 540,
        };
        std::thread::spawn(move || {
            let result = (|| -> Result<(), String> {
                for cycle in 0..2 {
                    eprintln!("CHECK CYCLE {cycle}");
                    let source = if let Some(path) = std::env::var_os("STREAMARR_CHECK_RESPONSE") {
                        let data: serde_json::Value = serde_json::from_str(
                            &std::fs::read_to_string(path).map_err(|e| e.to_string())?,
                        )
                        .map_err(|e| e.to_string())?;
                        streamarr_desktop_player::playback::PlayResponse::parse(&data)
                            .map_err(|e| e.to_string())?
                            .url_for_player(
                                &std::env::var("STREAMARR_CHECK_SERVER")
                                    .map_err(|_| "STREAMARR_CHECK_SERVER missing")?,
                            )
                            .map_err(|e| e.to_string())?
                    } else {
                        "/tmp/streamarr-embedded-check.mkv".into()
                    };
                    let start =
                        std::env::var("STREAMARR_CHECK_START").unwrap_or_else(|_| "1.500".into());
                    let options = PlayerOptions {
                        fullscreen: false,
                        ao: "null".into(),
                        hdr: streamarr_desktop_player::mpv::HdrMode::ToneMapSdr,
                        config_dir: std::env::var_os("STREAMARR_CHECK_PROFILE")
                            .map(std::path::PathBuf::from)
                            .unwrap_or_default(),
                        extra_args: vec![format!("--start={start}")],
                        ..Default::default()
                    };
                    let player = InProcessPlayer::prepare(mpv.clone(), &options)
                        .map_err(|e| e.to_string())?;
                    let surface = render::Renderer::start(handles, mpv.clone(), (960, 540))?;
                    player.load(&source).map_err(|e| e.to_string())?;
                    let mut position_seen = false;
                    let mut duration_seen = false;
                    for second in 0..12 {
                        let until = std::time::Instant::now() + std::time::Duration::from_secs(1);
                        while std::time::Instant::now() < until {
                            if let Some(event) =
                                player.next_event(std::time::Duration::from_millis(30))
                            {
                                if event["name"] == "time-pos" {
                                    if !event["data"].is_number() {
                                        return Err("time-pos event is not numeric".into());
                                    }
                                    position_seen = true;
                                }
                                if event["name"] == "duration" {
                                    if !event["data"].is_number() {
                                        return Err("duration event is not numeric".into());
                                    }
                                    duration_seen = true;
                                }
                                if second < 2
                                    && (event["event"] == "file-loaded"
                                        || event["name"] == "time-pos"
                                        || event["name"] == "duration")
                                {
                                    eprintln!("EVENT {event}");
                                }
                            }
                        }
                        eprintln!(
                            "CHECK t={second} position={:?} pause={:?} video={:?}",
                            player.property("time-pos"),
                            player.property("pause"),
                            player.property("video-format")
                        );
                        match second {
                            3 => player
                                .send(&serde_json::json!({"command":["set_property","pause",true]}))
                                .map_err(|e| e.to_string())?,
                            5 => player
                                .send(
                                    &serde_json::json!({"command":["set_property","pause",false]}),
                                )
                                .map_err(|e| e.to_string())?,
                            7 => player
                                .send(&serde_json::json!({"command":["seek",2,"absolute"]}))
                                .map_err(|e| e.to_string())?,
                            8 => surface.resize((1000, 600))?,
                            _ => {}
                        }
                    }
                    if !position_seen || !duration_seen {
                        return Err("position/duration events missing".into());
                    }
                    player.stop().map_err(|e| e.to_string())?;
                    drop(surface);
                    eprintln!("CHECK STOP OK");
                }
                Ok(())
            })();
            if result.is_err() {
                FAILED.store(true, std::sync::atomic::Ordering::SeqCst);
            }
            eprintln!("CHECK RESULT {result:?}");
            gtk::glib::idle_add_once(gtk::main_quit);
        });
    });
    gtk::main();
    if FAILED.load(std::sync::atomic::Ordering::SeqCst) {
        std::process::exit(1);
    }
}
