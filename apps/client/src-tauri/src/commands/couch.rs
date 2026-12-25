//! Keep the chosen UI scale when the desktop WebView reloads.
//! The shared frontend owns focus geometry and input repeat on every platform.
use serde::Serialize;
use std::sync::atomic::{AtomicBool, Ordering};
use tauri::State;

#[derive(Default)]
pub struct CouchMode(AtomicBool);

#[derive(Serialize)]
pub struct CouchState {
    active: bool,
}

#[tauri::command]
pub fn set_couch_mode(active: bool, couch: State<'_, CouchMode>) -> CouchState {
    couch.0.store(active, Ordering::Relaxed);
    CouchState { active }
}

#[tauri::command]
pub fn couch_state(couch: State<'_, CouchMode>) -> CouchState {
    CouchState {
        active: couch.0.load(Ordering::Relaxed),
    }
}
