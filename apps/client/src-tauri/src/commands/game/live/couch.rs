//! One set of physical controllers, one rendering loop and one independent
//! receiver per seat. Moving a video between outputs never changes its peer.
use super::*;
use crate::commands::{
    game::couch::{Closed, Command, Controls, Displays, Message},
    game_surface::{self, monitors::Output, GameSurface},
    game_window::Window,
};
use serde_json::{json, Value};
use std::time::{Duration, Instant};
use streamarr_desktop_player::game_session::{LaunchResponse, ResolvedEndpoint};
use tokio::runtime::Runtime;
use uuid::Uuid;

pub(crate) struct Connection {
    signal: signaling::SignalingSession,
    ice: IceConfig,
}

impl Connection {
    pub(in crate::commands::game) async fn resolve(
        mut access: ReconnectAccess,
        server_override: Option<String>,
    ) -> Result<Self, String> {
        let launch: LaunchResponse = access
            .request()
            .await
            .map_err(|_| "Kein Zugriff auf diese Spielsitzung")?;
        if access.screen_pair.is_some() {
            if launch.controller != Some(1) {
                return Err("Spielplatz nicht freigegeben".into());
            }
            access.session_id = launch.session_id.clone();
        } else if access.session_id != launch.session_id
            || launch.controller.is_some()
            || launch.party_shared == Some(true)
        {
            return Err("Diese Spielsitzung ist kein eigener Platz".into());
        }
        let mut endpoint =
            ResolvedEndpoint::from_launch(&access.server, &launch).map_err(|e| e.to_string())?;
        let mut url = tauri::Url::parse(&endpoint.url).map_err(|_| "Ungültige Spieladresse")?;
        url.query_pairs_mut()
            .append_pair("instance", &Uuid::new_v4().to_string());
        endpoint.url = url.to_string();
        Ok(Self {
            signal: signaling::SignalingSession {
                endpoint,
                server_override,
                codec: "h264".into(),
                access: Some(access),
            },
            ice: IceConfig::from_ice_servers(&launch.ice_servers),
        })
    }

    fn listen(&self, rt: &Runtime, options: &GameOptions) -> Result<Handoff, String> {
        let config = receiver::ReceiverConfig {
            ice: &self.ice,
            options,
            codec: &Arc::new(Mutex::new(None)),
            allow_dma: &std::cell::Cell::new(false),
        };
        Handoff::start(
            &config,
            Instant::now(),
            |outbound, inbound, state, restart, _| {
                self.signal
                    .connect(rt, outbound, inbound, state, restart, None)
            },
        )
        .map_err(|e| e.to_string())
    }
}

struct Stream {
    peer: Handoff,
    channel: Option<gst_webrtc::WebRTCDataChannel>,
    volume: Option<gst::Element>,
    sample: Option<gst::Sample>,
    last_frame: Instant,
    failed: bool,
}

impl Drop for Stream {
    fn drop(&mut self) {
        self.peer.worker.abort();
    }
}

impl Stream {
    fn send(&self, event: &Value) -> bool {
        !self.failed
            && self.channel.as_ref().is_some_and(|channel| {
                channel.ready_state() == gst_webrtc::WebRTCDataChannelState::Open
                    && channel.send_string_full(Some(&event.to_string())).is_ok()
            })
    }

    fn phase(&self) -> &'static str {
        if self.failed {
            "failed"
        } else if self.sample.is_none() || self.last_frame.elapsed() > Duration::from_secs(3) {
            "connecting"
        } else {
            "playing"
        }
    }

    fn poll(&mut self, volume: f64, window: &mut Window) -> bool {
        if self.failed {
            return false;
        }
        self.peer.pump("fast");
        if self.peer.worker.is_finished()
            || self.peer.status.lock().unwrap().is_terminal()
            || self.last_frame.elapsed() > Duration::from_secs(35)
        {
            self.failed = true;
            self.peer.worker.abort();
            if let Some(v) = &self.volume {
                v.set_property("mute", true);
            }
            return self.sample.take().is_some();
        }
        while let Ok(ch) = self.peer.channels.try_recv() {
            if ch.property::<String>("label") == INPUT_CHANNEL_LABEL {
                self.channel = Some(ch);
                window.reset_transport();
            }
        }
        while let Ok(gain) = self.peer.volumes.try_recv() {
            gain.set_property("volume", volume);
            self.volume = Some(gain);
        }
        let Some(sample) = self
            .peer
            .video
            .as_ref()
            .and_then(|v| v.try_pull_sample(gst::ClockTime::ZERO))
        else {
            return false;
        };
        self.last_frame = Instant::now();
        let mut state = self.peer.status.lock().unwrap();
        if matches!(*state, SessionState::Negotiating) || self.sample.is_none() {
            *state = SessionState::Streaming;
            let _ = self.peer.tx.send(r#"{"type":"ready"}"#.into());
        }
        self.sample = Some(sample);
        true
    }
}

#[derive(Default)]
struct Seat {
    stream: Option<Stream>,
    repaint: bool,
}

impl Seat {
    fn sample(&self) -> Option<&gst::Sample> {
        self.stream.as_ref()?.sample.as_ref()
    }
}

#[derive(Default)]
struct Assignment {
    wait: bool,
    held: bool,
    pressed: Option<usize>,
    guide: bool,
    menu: bool,
}

impl Assignment {
    fn sample(&mut self, window: &Window, selecting: bool) {
        let mut pressed = None;
        let mut guide = false;
        for (index, (_, button, home)) in window.couch_pads().enumerate() {
            if button {
                pressed.get_or_insert(index);
            }
            guide |= home;
        }
        if selecting && !self.held && !self.wait && self.pressed.is_none() {
            self.pressed = pressed;
        }
        self.held = pressed.is_some();
        if !self.held && !guide {
            self.wait = false;
        }
        self.menu |= guide && !self.guide;
        self.guide = guide;
    }
}

struct Wall {
    window: Window,
    main: GameSurface,
    seats: Vec<Seat>,
    outputs: Vec<Output>,
    layout: Controls,
    assignment: Assignment,
    dirty: bool,
}

impl Wall {
    fn new(app: &tauri::AppHandle, count: usize) -> Result<Self, String> {
        let mut window = Window::new(GameOptions {
            fullscreen: false,
            vsync: false,
            relative: false,
            adaptive: false,
            codec: "h264".into(),
            controllers: count as u32,
            ..GameOptions::default()
        })?;
        window.embed(None);
        window.show()?;
        let parent = game_surface::parent(app)?;
        let main = GameSurface::new(parent, false, true)?;
        use gtk::prelude::WidgetExt;
        use tauri::Manager;
        if let Some(win) = app.get_webview_window("main") {
            app.run_on_main_thread(move || {
                if let Ok(gtk) = win.gtk_window() {
                    gtk.queue_draw();
                }
            })
            .map_err(|e| e.to_string())?;
        }
        Ok(Self {
            window,
            main,
            outputs: Vec::new(),
            seats: (0..count).map(|_| Seat::default()).collect(),
            dirty: true,
            assignment: Assignment::default(),
            layout: Controls {
                displays: Displays {
                    monitors: vec![None; count],
                    rects: vec![[0.; 4]; count],
                },
                routing: (0..count).collect(),
                volume: vec![0.; count],
                viewport: [parent.width, parent.height],
                focused: false,
                assign: None,
            },
        })
    }

    // A window belongs to a monitor, never to a particular player. Return
    // all its players at once when the compositor closes or unplugs it.
    fn monitors(&self) -> Vec<Option<String>> {
        self.layout
            .displays
            .monitors
            .iter()
            .map(|id| {
                id.as_ref()
                    .filter(|id| {
                        self.outputs
                            .iter()
                            .any(|out| out.id == **id && !out.closed())
                    })
                    .cloned()
            })
            .collect()
    }

    fn set_displays(
        &mut self,
        view: Displays,
        mut open: impl FnMut(String) -> Result<Output, String>,
    ) -> Result<Value, String> {
        if !view.valid(self.seats.len()) {
            return Err("Ungültige Bildschirmaufteilung".into());
        }
        // Prepare the new windows before changing the current assignment.
        // For 2+2, one new surface renders both peers at their own positions.
        let mut added = Vec::new();
        for id in view.monitors.iter().flatten() {
            if !self
                .outputs
                .iter()
                .chain(&added)
                .any(|out| &out.id == id && !out.closed())
            {
                added.push(open(id.clone())?);
            }
        }
        self.outputs
            .retain(|out| !out.closed() && view.monitors.iter().flatten().any(|id| id == &out.id));
        self.outputs.extend(added);
        self.layout.displays = view;
        self.dirty = true;
        Ok(json!(self.monitors()))
    }

    fn update(&mut self, mut next: Controls) -> Value {
        let monitors = self.monitors();
        // An older poll may cross a monitor change. A regular update must
        // never resurrect a window or draw its tiles over another player.
        if next.displays.monitors != monitors {
            std::mem::swap(&mut self.layout.displays, &mut next.displays);
        } else {
            self.dirty |= self.layout.displays != next.displays;
        }
        self.dirty |= self.layout.viewport != next.viewport;
        if next.assign != self.layout.assign || next.routing != self.layout.routing {
            self.assignment.wait = true;
            self.assignment.pressed = None;
        }
        self.layout = next;
        for (seat, v) in self.seats.iter().zip(&self.layout.volume) {
            if let Some(gain) = seat.stream.as_ref().and_then(|s| s.volume.as_ref()) {
                gain.set_property("volume", *v);
            }
        }
        json!({
            "connected":self.window.couch_pads().map(|(connected,_,_)|connected).collect::<Vec<_>>(),
            "pressed":self.assignment.pressed.take(),
            "menu":std::mem::take(&mut self.assignment.menu),
            "monitors":monitors,
            "phases":self.seats.iter().map(|s|s.stream.as_ref().map(Stream::phase)).collect::<Vec<_>>()
        })
    }

    fn command(
        &mut self,
        command: Command,
        rt: &Runtime,
        app: &tauri::AppHandle,
    ) -> Result<Value, String> {
        let n = self.seats.len();
        match command {
            Command::Update(next) if next.valid(n) => return Ok(self.update(next)),
            Command::Monitors(view) => {
                return self.set_displays(view, |id| Output::open(app, id));
            }
            Command::Attach(i, connection) if i < n => {
                let peer = connection.listen(rt, &self.window.options)?;
                self.seats[i].stream = Some(Stream {
                    peer,
                    channel: None,
                    volume: None,
                    sample: None,
                    last_frame: Instant::now(),
                    failed: false,
                });
            }
            Command::Detach(i) if i < n => self.seats[i].stream = None,
            _ => return Err("Ungültige Couch-Play-Auswahl".into()),
        }
        self.dirty = true;
        for seat in &mut self.seats {
            seat.repaint = true;
        }
        Ok(Value::Null)
    }

    fn poll(&mut self) -> Result<bool, String> {
        for (index, seat) in self.seats.iter_mut().enumerate() {
            if let Some(stream) = &mut seat.stream {
                seat.repaint |= stream.poll(self.layout.volume[index], &mut self.window);
            }
        }
        self.window.hud.focused =
            self.layout.focused && self.layout.assign.is_none() && !self.assignment.wait;
        let alive = self.window.poll(
            |_| {},
            |slot, event| {
                self.seats[self.layout.routing[slot]]
                    .stream
                    .as_ref()
                    .is_some_and(|s| s.send(&event))
            },
        )?;
        self.assignment
            .sample(&self.window, self.layout.assign.is_some());
        let view = &self.layout.displays;
        let draw = |id: Option<&str>, surface: &mut GameSurface, size| {
            let tiles = self
                .seats
                .iter()
                .enumerate()
                .filter(|(index, _)| view.monitors[*index].as_deref() == id);
            if self.dirty || tiles.clone().any(|(_, seat)| seat.repaint) {
                surface.draw_grid(
                    size,
                    tiles.filter_map(|(i, seat)| seat.sample().map(|frame| (view.rects[i], frame))),
                )?;
            }
            Ok::<_, String>(())
        };
        self.outputs.retain_mut(|out| {
            !out.closed() && draw(Some(&out.id), &mut out.surface, out.size).is_ok()
        });
        draw(None, &mut self.main, self.layout.viewport)?;
        self.dirty = false;
        for seat in &mut self.seats {
            seat.repaint = false;
        }
        Ok(alive)
    }
}

pub(in crate::commands::game) fn run(
    app: tauri::AppHandle,
    wall: Uuid,
    count: usize,
    commands: std::sync::mpsc::Receiver<GameCommand>,
    ready: tokio::sync::oneshot::Sender<()>,
) -> Result<Closed, String> {
    gst::init().map_err(|e| e.to_string())?;
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    let mut surface = Wall::new(&app, count)?;
    if ready.send(()).is_err() {
        return Ok(None);
    }
    loop {
        loop {
            let item = match commands.try_recv() {
                Ok(GameCommand::Stop) | Err(std::sync::mpsc::TryRecvError::Disconnected) => {
                    return Ok(None)
                }
                Ok(GameCommand::Couch(item)) => item,
                Ok(_) => continue,
                Err(std::sync::mpsc::TryRecvError::Empty) => break,
            };
            let Message {
                wall: id,
                command,
                reply,
            } = *item;
            if id != wall {
                let _ = reply.send(Err("Sitzung nicht aktiv".into()));
            } else if matches!(command, Command::Close) {
                return Ok(Some(reply));
            } else {
                let _ = reply.send(surface.command(command, &rt, &app));
            }
        }
        if !surface.poll()? {
            return Ok(None);
        }
        std::thread::sleep(Duration::from_millis(2));
    }
}
