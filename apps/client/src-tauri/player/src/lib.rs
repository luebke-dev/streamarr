//! Native media and game-streaming core for the Streamarr desktop app.
//!
//! This crate is intentionally shell-agnostic: it must not depend on Tauri,
//! GTK, Electron or any other UI toolkit. A shell (see
//! `docs/plans/adr-001-desktop-shell.md`) owns the window and the web UI; this
//! crate owns the native playback paths behind a narrow command surface.
//!
//! Two playback paths exist, mirroring the two references chosen for the
//! desktop app:
//!
//! * **Games** — WebRTC against the Lightrays server, decoded locally through
//!   GStreamer. Modelled on moonlight-qt's approach of decoding on the client
//!   instead of leaving it to a webview.
//! * **Media** — mpv, either as a child process or through libmpv. Modelled on
//!   Jellyfin Desktop, which wraps standalone mpv rather than using the
//!   restricted libmpv render API.
//!
//! The wire protocol shared with Lightrays lives in [`protocol`] and is tested
//! without any of those dependencies. The desktop shell reads controllers via SDL2.

pub mod capabilities;
pub mod deeplink;
pub mod display_hdr;
pub mod libmpv;
pub mod mpv;
pub mod mpv_caps;
pub mod plan;
pub mod playback;
pub mod profile;
pub mod protocol;
pub mod resolve_tunnel;
pub mod session;
pub mod signaling;
pub mod toolbar;
pub mod updater;

/// Game-session lifecycle: launch, negotiation, teardown.
///
/// Deliberately **not** feature-gated: this is the pure state machine around a
/// session, and it must be testable on any machine, exactly like the wire
/// contract.
pub mod game_pipeline;
pub mod game_session;
pub mod keymap;

/// Version of the player core, reported to the shell and to the server as the
/// client `app_version`.
pub const VERSION: &str = env!("CARGO_PKG_VERSION");

#[cfg(all(windows, feature = "spike"))]
pub mod windows_overlay;
