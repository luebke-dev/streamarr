//! Additional fullscreen Wayland windows contain no webview or account state.
//! GTK creates and retains the parent on the main thread. The game worker
//! drops its child EGL surface before requesting that GTK close the parent.
use super::{GameSurface, WindowHandles};
use gtk::{
    gdk,
    glib::{self, prelude::*},
    prelude::*,
};
use serde_json::{json, Value};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use tauri::Manager;

fn id(index: i32, monitor: &gdk::Monitor) -> String {
    let area = monitor.geometry();
    format!(
        "{}:{}:{}:{}:{}",
        index,
        area.x(),
        area.y(),
        area.width(),
        area.height()
    )
}

fn available(window: &gdk::Window) -> Vec<(i32, gdk::Monitor)> {
    let display = window.display();
    let main = display.monitor_at_window(window);
    (0..display.n_monitors())
        .filter_map(|index| {
            let monitor = display.monitor(index)?;
            (Some(&monitor) != main.as_ref()).then_some((index, monitor))
        })
        .collect()
}

fn main_window(app: &tauri::AppHandle) -> Option<gdk::Window> {
    let win = app.get_webview_window("main")?.gtk_window().ok()?;
    win.window()
}

pub(crate) async fn outputs(app: &tauri::AppHandle) -> Result<Value, String> {
    let (tx, rx) = tokio::sync::oneshot::channel();
    let owner = app.clone();
    app.run_on_main_thread(move || {
        let list = main_window(&owner).map(|w| available(&w)).unwrap_or_default();
        let _ = tx.send(Value::Array(list.into_iter().map(|(index, monitor)| {
            let area = monitor.geometry();
            let model = monitor.model();
            json!({
                "id": id(index, &monitor),
                "label": format!("{} · {} · {} × {}", index + 1, model.as_deref().unwrap_or("Monitor"), area.width(), area.height()),
                "width": area.width(), "height": area.height(),
            })
        }).collect()));
    }).map_err(|e|e.to_string())?;
    rx.await.map_err(|e| e.to_string())
}

struct Parent {
    window: glib::SendWeakRef<gtk::Window>,
    invalid: Arc<AtomicBool>,
    release: Arc<AtomicBool>,
}
impl Drop for Parent {
    fn drop(&mut self) {
        self.release.store(true, Ordering::Release);
        let window = self.window.clone();
        glib::idle_add_once(move || {
            if let Some(w) = window.upgrade() {
                w.close()
            }
        });
    }
}

fn handles(window: &gdk::Window, area: gdk::Rectangle) -> Result<WindowHandles, String> {
    let display = window.display();
    if window.type_().name() != "GdkWaylandWindow" || display.type_().name() != "GdkWaylandDisplay"
    {
        return Err("Wayland erforderlich".into());
    }
    // SAFETY: the checked Wayland objects are accessed on GTK's owning
    // thread. Delete requests are deferred until the EGL child is gone.
    let (surface, display) = unsafe {
        (
            gdk_wayland_sys::gdk_wayland_window_get_wl_surface(window.as_ptr().cast()),
            gdk_wayland_sys::gdk_wayland_display_get_wl_display(display.as_ptr().cast()),
        )
    };
    if surface.is_null() || display.is_null() {
        return Err("Kein Monitorfenster".into());
    }
    Ok(WindowHandles {
        surface: surface as usize,
        display: display as usize,
        width: area.width() as u32,
        height: area.height() as u32,
    })
}

fn create(window: &gdk::Window, requested: &str) -> Result<(Parent, WindowHandles), String> {
    let (index, monitor) = available(window)
        .into_iter()
        .find(|(i, m)| id(*i, m) == requested)
        .ok_or("Monitor ist nicht verfügbar")?;
    let screen = window.screen();
    let aux = gtk::Window::new(gtk::WindowType::Toplevel);
    aux.set_title("Streamarr · Couch Play");
    aux.set_decorated(false);
    aux.set_focus_on_map(false);
    aux.set_accept_focus(false);
    aux.set_app_paintable(true);
    aux.set_visual(screen.rgba_visual().as_ref());
    aux.connect_draw(|_, cr| {
        cr.set_operator(gtk::cairo::Operator::Source);
        cr.set_source_rgba(0., 0., 0., 0.);
        let _ = cr.paint();
        glib::Propagation::Stop
    });
    let parent = Parent {
        window: aux.downgrade().into(),
        invalid: Arc::default(),
        release: Arc::default(),
    };
    let invalidate = parent.invalid.clone();
    let released = parent.release.clone();
    aux.connect_delete_event(move |_, _| {
        invalidate.store(true, Ordering::Release);
        if released.load(Ordering::Acquire) {
            glib::Propagation::Proceed
        } else {
            glib::Propagation::Stop
        }
    });
    let invalid = parent.invalid.clone();
    let hook = monitor.connect_invalidate(move |_| invalid.store(true, Ordering::Release));
    let area = monitor.geometry();
    let hook = std::cell::RefCell::new(Some(hook));
    aux.connect_destroy(move |_| {
        if let Some(hook) = hook.borrow_mut().take() {
            monitor.disconnect(hook)
        }
    });
    aux.fullscreen_on_monitor(&screen, index);
    aux.show_all();
    let handle = handles(&aux.window().ok_or("Kein Fenster")?, area)?;
    Ok((parent, handle))
}

#[cfg(test)]
mod tests;

pub(crate) struct Output {
    pub id: String,
    pub surface: GameSurface,
    pub size: [u32; 2],
    parent: Parent,
}

impl Output {
    pub fn closed(&self) -> bool {
        self.parent.invalid.load(Ordering::Acquire)
    }
    pub fn open(app: &tauri::AppHandle, requested: String) -> Result<Self, String> {
        let (tx, rx) = std::sync::mpsc::sync_channel(1);
        let owner = app.clone();
        let target = requested.clone();
        app.run_on_main_thread(move || {
            let result = main_window(&owner)
                .ok_or_else(|| "Hauptfenster fehlt".to_string())
                .and_then(|main| create(&main, &target));
            let _ = tx.send(result);
        })
        .map_err(|e| e.to_string())?;
        let (parent, handle) = rx
            .recv_timeout(std::time::Duration::from_secs(3))
            .map_err(|e| e.to_string())??;
        Self::new(requested, parent, handle)
    }

    fn new(requested: String, parent: Parent, handle: WindowHandles) -> Result<Self, String> {
        let surface = GameSurface::new(handle, false, true)?;
        // A newly added Wayland subsurface only joins the scene on the next
        // parent commit. A video-only window has no other reason to redraw.
        let window = parent.window.clone();
        glib::idle_add_once(move || {
            if let Some(window) = window.upgrade() {
                window.queue_draw();
            }
        });
        Ok(Self {
            id: requested,
            surface,
            parent,
            size: [handle.width, handle.height],
        })
    }
}
