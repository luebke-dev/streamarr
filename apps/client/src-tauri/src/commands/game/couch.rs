//! One native controller lease and window for several independent WebRTC peers.
//! Only seat numbers, our session IDs and pairing codes cross the UI bridge.
//! The existing authenticated client resolves every endpoint from our server.
use super::{live, AppState, GameCommand, SessionState};
use crate::commands::{controller::GameLease, game_surface::monitors};
use serde::Deserialize;
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};
use tokio::sync::oneshot;
use uuid::Uuid;

#[derive(Deserialize)]
struct Request {
    wall: Uuid,
    #[serde(flatten)]
    action: Action,
}

#[derive(Deserialize)]
#[serde(tag = "action", rename_all = "snake_case")]
enum Action {
    Open {
        count: usize,
    },
    Outputs,
    Attach {
        player: usize,
        session: Option<String>,
        media: Option<Uuid>,
        pair: Option<Pair>,
    },
    Detach {
        player: usize,
    },
    Update(Controls),
    Monitors(Displays),
    Close,
}

#[derive(Deserialize)]
struct Pair {
    code: String,
    room: Uuid,
}

// Rectangles are normalized within their own monitor. The app always
// retains player 1. No two players on the same display may overlap.
#[derive(Deserialize, PartialEq)]
pub(crate) struct Displays {
    pub monitors: Vec<Option<String>>,
    pub rects: Vec<[f32; 4]>,
}

impl Displays {
    pub fn valid(&self, n: usize) -> bool {
        self.monitors.len() == n
            && self.monitors.first() == Some(&None)
            && self.rects.len() == n
            && self.rects.iter().enumerate().all(|(i, [x, y, w, h])| {
                *x >= 0.
                    && *y >= 0.
                    && *w > 0.
                    && *h > 0.
                    && x + w <= 1.0001
                    && y + h <= 1.0001
                    && self.rects[..i].iter().enumerate().all(|(j, [a, b, c, d])| {
                        self.monitors[i] != self.monitors[j]
                            || x + w <= a + 0.0001
                            || y + h <= b + 0.0001
                            || a + c <= x + 0.0001
                            || b + d <= y + 0.0001
                    })
            })
    }
}

#[derive(Deserialize)]
pub(crate) struct Controls {
    #[serde(flatten)]
    pub displays: Displays,
    pub routing: Vec<usize>,
    pub volume: Vec<f64>,
    pub viewport: [u32; 2],
    pub focused: bool,
    pub assign: Option<usize>,
}

impl Controls {
    pub fn valid(&self, n: usize) -> bool {
        self.routing.len() == n
            && (0..n).all(|p| self.routing.contains(&p))
            && self.assign.is_none_or(|p| p < n)
            && self.volume.len() == n
            && self.volume.iter().all(|v| (0.0..=1.0).contains(v))
            && self.viewport.iter().all(|v| (1..=16384).contains(v))
            && self.displays.valid(n)
    }
}

pub(crate) enum Command {
    Attach(usize, Box<live::couch::Connection>),
    Detach(usize),
    Update(Controls),
    Monitors(Displays),
    Close,
}

type Reply = Result<Value, String>;
pub(super) type Closed = Option<oneshot::Sender<Reply>>;
pub struct Message {
    pub(super) wall: Uuid,
    pub(super) command: Command,
    pub(super) reply: oneshot::Sender<Reply>,
}

// Never render codes, tickets, or endpoint data in a log.
impl std::fmt::Debug for Message {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Couch Play")
    }
}

async fn open(app: tauri::AppHandle, state: &AppState, wall: Uuid, count: usize) -> Reply {
    let service = state.games();
    service.forget_finished();
    if !(2..=4).contains(&count) || service.is_running() {
        return Err("Spielansicht belegt".into());
    }
    let lease = GameLease::acquire(&app).await?;
    let status = Arc::new(Mutex::new(SessionState::Connecting));
    let thread_status = status.clone();
    let (tx, rx) = std::sync::mpsc::channel();
    let (ready, wait) = oneshot::channel();
    let worker = std::thread::Builder::new()
        .name("streamarr-couch".into())
        .spawn(move || {
            let _lease = lease;
            let result = live::couch::run(app, wall, count, rx, ready);
            let done = match result {
                Ok(ack) => ack,
                Err(e) => {
                    log::warn!("Couch Play beendet: {e}");
                    *thread_status.lock().unwrap() = SessionState::Failed {
                        reason: "Couch Play".into(),
                    };
                    return;
                }
            };
            *thread_status.lock().unwrap() = SessionState::Stopped;
            if let Some(tx) = done {
                let _ = tx.send(Ok(Value::Null));
            }
        })
        .map_err(|e| e.to_string())?;
    service.start(tx, status, worker)?;
    if wait.await.is_err() {
        service.forget_finished();
        return Err("Keine Spielausgabe verfügbar".into());
    }
    Ok(Value::Null)
}

pub(super) async fn handle(app: tauri::AppHandle, state: &AppState, request: Value) -> Reply {
    let Request { wall, action } =
        serde_json::from_value(request).map_err(|_| "Ungültige Spielauswahl")?;
    let closing = matches!(action, Action::Close);
    let command = match action {
        Action::Open { count } => return open(app, state, wall, count).await,
        Action::Outputs => return monitors::outputs(&app).await,
        Action::Attach {
            player,
            session,
            media,
            pair,
        } => {
            let mut access = live::ReconnectAccess {
                app,
                server: state.device_server().base_url(),
                controller_only: true,
                session_id: String::new(),
                joined_media: None,
                screen_pair: None,
            };
            match (pair, session, media) {
                (Some(pair), None, None) if player > 0 && pair.code.len() == 8 => {
                    access.screen_pair =
                        Some(json!({"action":"ticket","room":pair.room,"code":pair.code}));
                }
                (None, Some(id), Some(media))
                    if id.len() == 16 && id.bytes().all(|c| c.is_ascii_hexdigit()) =>
                {
                    access.session_id = id;
                    access.joined_media = Some(media.to_string());
                }
                _ => return Err("Ungültiger Spielplatz".into()),
            }
            let connection = live::couch::Connection::resolve(access, state.resolve_pin()).await?;
            Command::Attach(player, Box::new(connection))
        }
        Action::Detach { player } => Command::Detach(player),
        Action::Update(options) => Command::Update(options),
        Action::Monitors(view) => Command::Monitors(view),
        Action::Close => Command::Close,
    };
    let (reply, rx) = oneshot::channel();
    state.games().send(GameCommand::Couch(Box::new(Message {
        wall,
        command,
        reply,
    })))?;
    let response = rx.await.map_err(|_| "Couch Play ist beendet")??;
    if closing {
        state.games().forget_finished()
    }
    Ok(response)
}

#[test]
fn the_layout_cannot_duplicate_pad_slots_or_leave_the_window() {
    let mut layout = Controls {
        routing: vec![1, 0],
        volume: vec![0.9, 0.0],
        displays: Displays {
            monitors: vec![None; 2],
            rects: vec![[0., 0., 0.5, 1.], [0.5, 0., 0.5, 1.]],
        },
        assign: None,
        viewport: [1920, 1080],
        focused: true,
    };
    assert!(layout.valid(2));
    assert!(!layout.valid(3));
    layout.routing[1] = 1;
    assert!(!layout.valid(2));
    layout.routing[1] = 0;
    layout.displays.rects[1][0] = 0.7;
    assert!(!layout.valid(2));
}

#[test]
fn two_players_can_share_each_monitor_with_independent_bounds() {
    let raw = json!({"wall":Uuid::new_v4(),"action":"monitors",
        "monitors":[null,null,"aux","aux"],
        "rects":[[0,0,0.5,1],[0.5,0,0.5,1],[0,0,1,0.5],[0,0.5,1,0.5]]
    });
    let Action::Monitors(mut view) = serde_json::from_value::<Request>(raw).unwrap().action else {
        panic!("expected display change")
    };
    assert!(view.valid(4));
    view.monitors[3] = None;
    assert!(!view.valid(4), "overlap on the main monitor");
    view.monitors[0] = Some("extra".into());
    view.monitors[3] = Some("aux".into());
    assert!(!view.valid(4), "player one must stay on the main display");
    view.monitors.pop();
    assert!(!view.valid(4));
}
