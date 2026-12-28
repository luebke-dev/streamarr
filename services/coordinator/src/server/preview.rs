//! Read-only session previews shared across devices.

use super::auth;
use crate::runtime::launch::forbidden;
use crate::server::state::{AppState, Session};
use crate::stream::preview::{Packet, Profile};
use tokio::sync::broadcast;

use axum::{
    extract::{
        ws::{Message, WebSocketUpgrade},
        Path, Query, State,
    },
    http::{header, HeaderMap, StatusCode},
    response::IntoResponse,
};
use std::sync::{Arc, Weak};
use std::time::{Duration, Instant};

const PREVIEW_INTERVAL: Duration = Duration::from_millis(167);
const MAX_VIDEO_PROFILES: usize = 2;

/// One full compositor frame on demand. Leave the card cache, encoder and
/// activity timer alone. A disconnected request must not queue more work.
pub(super) async fn handle_snapshot(
    Path(id): Path<String>,
    headers: HeaderMap,
    State(state): State<Arc<AppState>>,
) -> Result<impl IntoResponse, StatusCode> {
    let session = state.owned_session(&headers, &id, "snapshot").await?;
    let jpeg = tokio::task::spawn_blocking(move || {
        let _slot = session
            .snapshot
            .try_lock()
            .map_err(|_| StatusCode::TOO_MANY_REQUESTS)?;
        session
            .stream
            .snapshot_jpeg()
            .ok_or(StatusCode::SERVICE_UNAVAILABLE)
    })
    .await
    .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)??;
    Ok((
        [
            (header::CONTENT_TYPE, "image/jpeg"),
            (header::CACHE_CONTROL, "private, no-store"),
        ],
        jpeg,
    ))
}

// Separate the small card and notification from the larger read-only hero.
// Only a handful of predefined sizes can occupy the per-session cache.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Size {
    Card,
    Snapshot,
    Hd,
    FullHd,
    Qhd,
}

impl Size {
    fn width(self) -> u32 {
        match self {
            Self::Card => 384,
            Self::Snapshot => 640,
            Self::Hd => 1280,
            Self::FullHd => 1920,
            Self::Qhd => 2560,
        }
    }

    fn detail(self) -> Option<Size> {
        match self {
            Self::Hd => Some(Self::FullHd),
            Self::FullHd => Some(Self::Qhd),
            _ => None,
        }
    }

    fn ttl(self) -> Duration {
        match self {
            Self::Snapshot => Duration::from_secs(8),
            Self::Card => Duration::from_millis(150),
            _ => Duration::from_millis(56),
        }
    }

    fn interval(self, fps: u32, bytes: usize, blocked: Duration) -> Duration {
        if self == Self::Card {
            return PREVIEW_INTERVAL;
        }
        // The independent JPEG fallback must stay bounded even when the
        // browser cannot decode video. Keep the cap lower on metered links.
        let (period, mib) = match fps {
            0..=6 => (PREVIEW_INTERVAL, 1),
            7..=12 => (Duration::from_millis(84), 1),
            _ => (Duration::from_millis(67), 4),
        };
        Duration::from_secs_f64(bytes as f64 / (mib * 1024 * 1024) as f64)
            .max(blocked.saturating_mul(2))
            .clamp(period, Duration::from_secs(2))
    }
}

#[derive(Default, serde::Deserialize)]
pub(super) struct Viewport {
    #[serde(default)]
    width: u16,
    #[serde(default)]
    height: u16,
    #[serde(default)]
    fps: u16,
    #[serde(default)]
    codec: String,
}

impl Viewport {
    fn rate(&self, size: Size) -> u32 {
        match (size, self.fps) {
            (Size::Card | Size::Snapshot, _) => 6,
            (_, 6 | 12 | 15 | 24 | 30) => u32::from(self.fps),
            _ => 6,
        }
    }

    fn video(&self, size: Size) -> Option<Profile> {
        (self.codec == "h264" && !matches!(size, Size::Card | Size::Snapshot)).then(|| Profile {
            width: size.width(),
            fps: self.rate(size),
        })
    }

    fn size(&self, (w, h): (u32, u32)) -> Size {
        if self.width == 0 || self.height == 0 || w == 0 || h == 0 {
            return Size::Card;
        }
        // CSS object-fit: cover may crop an ultrawide frame on a phone.
        // Match physical pixels in both axes rather than scaling a card.
        let across = u64::from(self.height) * u64::from(w);
        let width = u64::from(self.width)
            .max(across.div_ceil(u64::from(h)))
            .min(u64::from(w));
        match width {
            ..=1280 => Size::Hd,
            1281..=1920 => Size::FullHd,
            _ => Size::Qhd,
        }
    }
}

type Cached = (Instant, Option<Arc<Vec<u8>>>);

#[derive(Default)]
pub(super) struct Cache {
    entries: [tokio::sync::Mutex<Option<Cached>>; 5],
    video: parking_lot::Mutex<std::collections::HashMap<Profile, broadcast::WeakSender<Packet>>>,
}

impl Cache {
    /// Share encoders between readers of the same view. A preview never
    /// registers a player. Releasing the last receiver stops the encoder.
    fn subscribe(
        &self,
        session: &Session,
        profile: Profile,
    ) -> Option<broadcast::Receiver<Packet>> {
        let mut active = self.video.lock();
        active.retain(|_, v| v.upgrade().is_some_and(|s| s.receiver_count() > 0));
        if let Some(tx) = active.get(&profile).and_then(|v| v.upgrade()) {
            return Some(tx.subscribe());
        }
        if active.len() >= MAX_VIDEO_PROFILES {
            return None;
        }
        let (tx, rx) = broadcast::channel(4);
        active.insert(profile, tx.downgrade());
        let stream = session.stream.clone();
        tokio::task::spawn_blocking(move || {
            if let Err(error) = profile.publish(stream, tx) {
                log::debug!("Cannot encode preview, using JPEG: {error}");
            }
        });
        Some(rx)
    }
}

async fn frame(session: &Session, size: Size) -> Option<Arc<Vec<u8>>> {
    let mut cached = session.preview.entries[size as usize].lock().await;
    if let Some((at, image)) = cached.as_ref() {
        if at.elapsed() < size.ttl() {
            return image.clone();
        }
    }
    let at = Instant::now();
    let stream = session.stream.clone();
    let image = tokio::task::spawn_blocking(move || stream.preview(size.width()))
        .await
        .ok()
        .flatten()
        .map(Arc::new);
    *cached = Some((at, image.clone()));
    image
}

pub(super) async fn notification_frame(session: &Session) -> Option<Arc<Vec<u8>>> {
    frame(session, Size::Snapshot).await
}

#[derive(Default)]
struct Delivery {
    previous: Option<Arc<Vec<u8>>>,
    refined: bool,
}

impl Delivery {
    async fn next(&mut self, session: &Session, size: Size) -> Option<Arc<Vec<u8>>> {
        let current = frame(session, size).await?;
        // A second reader may have populated the cache just before this tick.
        // Only a new capture can tell us whether the scene is stationary.
        if self
            .previous
            .as_ref()
            .is_some_and(|last| Arc::ptr_eq(last, &current))
        {
            return None;
        }
        if self.previous.as_ref() != Some(&current) {
            self.previous = Some(current.clone());
            self.refined = false;
            return Some(current);
        }
        // One sharper still for stationary menus. Retain the motion frame
        // for comparisons so the next tick won't alternate resolutions.
        if self.refined {
            return None;
        }
        self.refined = true;
        let detail = frame(session, size.detail()?).await?;
        (detail != current).then_some(detail)
    }
}

struct Feed {
    session: Weak<Session>,
    size: Size,
    fps: u32,
    video: Option<broadcast::Receiver<Packet>>,
    needs_key: bool,
    jpeg: Delivery,
    next_jpeg: tokio::time::Instant,
}

impl Feed {
    fn new(session: &Arc<Session>, view: Viewport) -> Self {
        let size = view.size(session.stream.compositor_size());
        let video = view
            .video(size)
            .and_then(|profile| session.preview.subscribe(session, profile));
        Self {
            session: Arc::downgrade(session),
            size,
            fps: view.rate(size),
            video,
            needs_key: true,
            jpeg: Delivery::default(),
            next_jpeg: tokio::time::Instant::now(),
        }
    }

    async fn next(&mut self) -> Option<Packet> {
        while let Some(rx) = &mut self.video {
            match rx.recv().await {
                Ok(packet) if !self.needs_key || !packet.starts_with(&[0, 0]) => {
                    self.needs_key = false;
                    return Some(packet);
                }
                Ok(_) => continue,
                Err(broadcast::error::RecvError::Lagged(_)) => self.needs_key = true,
                Err(broadcast::error::RecvError::Closed) => self.video = None,
            }
        }
        loop {
            tokio::time::sleep_until(self.next_jpeg).await;
            let session = self.session.upgrade()?;
            self.next_jpeg =
                tokio::time::Instant::now() + self.size.interval(self.fps, 0, Duration::ZERO);
            if let Some(image) = self.jpeg.next(&session, self.size).await {
                return Some(image);
            }
        }
    }

    fn sent(&mut self, len: usize, started: Instant) {
        if self.video.is_none() {
            let period = self.size.interval(self.fps, len, started.elapsed());
            let minimum = self.size.interval(self.fps, 0, Duration::ZERO);
            if period > minimum {
                self.next_jpeg = tokio::time::Instant::from_std(started + period);
            }
        }
    }
}

pub(super) async fn handle_preview(
    ws: WebSocketUpgrade,
    Query(viewport): Query<Viewport>,
    Path(id): Path<String>,
    headers: HeaderMap,
    State(state): State<Arc<AppState>>,
) -> impl IntoResponse {
    let cfg = &state.config;
    let principal = match auth::verify_ws_token(
        &headers,
        &cfg.jwt_secret,
        &cfg.jwt_audience,
        &format!("preview:{id}"),
    ) {
        Ok(p) if p.has_scope("coordinator:ws") => p,
        Ok(_) => return forbidden("Preview ticket required").into_response(),
        Err(e) => return e.into_response(),
    };
    let session = state.sessions.lock().await.get(&id).cloned();
    let Some(session) = session.filter(|s| s.owner_sub == principal.subject) else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let weak = Arc::downgrade(&session);
    ws.protocols(["coordinator"])
        .max_message_size(128)
        .max_frame_size(128)
        .on_upgrade(move |mut socket| async move {
            let Some(session) = weak.upgrade() else { return };
            let mut feed = Feed::new(&session, viewport);
            drop(session);
            let deadline = tokio::time::sleep(Duration::from_secs(60));
            tokio::pin!(deadline);
            loop {
                tokio::select! {
                    _ = &mut deadline => break,
                    msg = socket.recv() => {
                        if !matches!(msg, Some(Ok(Message::Ping(_) | Message::Pong(_)))) {
                            break;
                        }
                    }
                    image = feed.next() => {
                        let Some(image) = image else { break };
                        let started = Instant::now();
                        let send = socket.send(Message::Binary((*image).clone()));
                        if !matches!(tokio::time::timeout(Duration::from_secs(2), send).await, Ok(Ok(()))) {
                            break;
                        }
                        feed.sent(image.len(), started);
                    }
                }
            }
        })
        .into_response()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn small_cards_and_tall_or_wide_heroes_do_not_share_jpegs() {
        let wide = (5120, 1440);
        let phone = Viewport {
            width: 1080,
            height: 608,
            ..Viewport::default()
        };
        assert_eq!(Viewport::default().size(wide), Size::Card);
        assert_eq!(phone.size((1920, 1080)), Size::Hd);
        assert_eq!(phone.size(wide), Size::Qhd);
        assert_eq!(
            Viewport {
                width: 1740,
                height: 500,
                ..Viewport::default()
            }
            .size(wide),
            Size::FullHd
        );
        assert_eq!(
            Viewport {
                width: u16::MAX,
                height: u16::MAX,
                ..Viewport::default()
            }
            .size(wide),
            Size::Qhd
        );
        assert_eq!(phone.size((1024, 288)), Size::Hd);
        assert_eq!(Size::Card.detail(), None);
        assert_eq!(Size::FullHd.detail(), Some(Size::Qhd));
        assert_eq!(Size::Qhd.detail(), None);
        assert_ne!(Size::Snapshot as usize, Size::Card as usize);
    }

    #[test]
    fn video_is_only_requested_for_hero_sizes_and_supported_rates() {
        let mut view = Viewport {
            fps: 30,
            codec: "h264".into(),
            ..Viewport::default()
        };
        assert!(view.video(Size::Card).is_none());
        assert_eq!(view.rate(Size::Card), 6);
        for fps in [6, 12, 15, 24, 30] {
            view.fps = fps;
            assert_eq!(view.video(Size::FullHd).unwrap().fps, u32::from(fps));
        }
        view.fps = 65535;
        assert_eq!(view.rate(Size::Qhd), 6);
        view.codec.clear();
        assert!(view.video(Size::Qhd).is_none());
        assert_eq!(
            Size::FullHd.interval(30, 200_000, Duration::ZERO),
            Duration::from_millis(67)
        );
        assert_eq!(
            Size::FullHd.interval(12, 50_000, Duration::ZERO),
            Duration::from_millis(84)
        );
    }

    #[test]
    fn large_or_slow_frames_reduce_the_rate_without_throttling_cards() {
        let idle = Duration::ZERO;
        assert_eq!(Size::Card.interval(6, 300_000, idle), PREVIEW_INTERVAL);
        assert_eq!(Size::Hd.interval(6, 40_000, idle), PREVIEW_INTERVAL);
        assert_eq!(
            Size::FullHd.interval(6, 512 * 1024, idle),
            Duration::from_millis(500)
        );
        assert_eq!(
            Size::Qhd.interval(6, 40_000, Duration::from_millis(350)),
            Duration::from_millis(700)
        );
        assert_eq!(
            Size::Qhd.interval(6, 3 * 1024 * 1024, idle),
            Duration::from_secs(2)
        );
    }
}
