//! Exercise the real authenticated snapshot, input and takeover handlers with
//! a synthetic GStreamer frame. No desktop, GPU, container or controller.
use super::*;
use crate::{
    config::{
        runner::{test_config, RunnerStore},
        RuntimeBackend, ServerConfig,
    },
    runtime::installation::Phase,
    server::{auth::tests::mint, preview, state::Session},
    stream::{gesture, StreamSession},
};
use gstreamer::{self as gst, prelude::*};
use tokio::sync::Mutex;
use uuid::Uuid;

fn state() -> Arc<AppState> {
    let directory = std::env::temp_dir().join(Uuid::new_v4().to_string());
    let config = ServerConfig {
        runtime_backend: RuntimeBackend::Docker,
        runner: RunnerStore::open(&directory, test_config(), &[]).unwrap(),
        k8s_session_namespace: String::new(),
        k8s_session_node_selector: String::new(),
        api_bind_addr: String::new(),
        api_port: 0,
        streaming_bind_addr: String::new(),
        streaming_port: 0,
        metrics_bind_addr: String::new(),
        metrics_port: 0,
        cors_origins: vec![],
        jwt_secret: Uuid::new_v4().to_string(),
        allowed_registries: vec![],
        allowed_mount_prefixes: vec![],
        jwt_audience: String::new(),
    };
    Arc::new(AppState {
        config,
        preview_encoders: Default::default(),
        media_encoders: Default::default(),
        launches: Default::default(),
        sessions: Default::default(),
        twitch_control: Mutex::new(()),
        runtime: None,
    })
}

fn session(owner: &str, setup: Option<Gate>) -> Arc<Session> {
    Arc::new(Session {
        setup,
        managed_version: None,
        save_lease: Mutex::new(None),
        uses_sway: false,
        couch: false,
        keyboard_layout: "us".into(),
        twitch: Mutex::new(None),
        cloud_relay: Mutex::new(None),
        stream: StreamSession::new(
            "/tmp/coordinator-test".into(),
            "/dev/null".into(),
            320,
            180,
            30,
        )
        .unwrap(),
        title: "Fixture".into(),
        media_id: None,
        owner_sub: owner.into(),
        app_id: None,
        container_name: None,
        bitrate_kbps: 5000,
        audio: None,
        sockets: Mutex::new(None),
        container_dead_rx: watch::channel(None).1,
        created_at: std::time::Instant::now(),
        peers: Default::default(),
        preview: Default::default(),
        snapshot: Default::default(),
        compositor_error: watch::channel(false).1,
        had_first_connect: Default::default(),
    })
}

#[tokio::test]
async fn setup_accepts_one_scoped_input_without_a_peer_and_manual_control_revokes_it() {
    gst::init().unwrap();
    let state = state();
    let build = Build {
        attempt: Uuid::new_v4(),
        phase: Phase::Setup,
        stamp: "0".repeat(64),
        runner_pin: None,
        grant: Some(Uuid::new_v4()),
        seconds: 60,
        private_data: false,
    };
    let gate = Gate::from_build(Some(&build), "one").unwrap();
    let grant = gate.scope.clone().unwrap();
    let one = session("operator", Some(gate));
    state.sessions.lock().await.extend([
        ("one".into(), one.clone()),
        (
            "two".into(),
            session("operator", Gate::from_build(Some(&build), "two")),
        ),
        ("game".into(), session("operator", None)),
    ]);
    let pipeline=gst::parse::launch("videotestsrc num-buffers=1 ! video/x-raw,format=I420,width=320,height=180 ! appsink name=screen sync=false")
  .unwrap().downcast::<gst::Pipeline>().unwrap();
    let sink = pipeline
        .by_name("screen")
        .unwrap()
        .downcast::<gstreamer_app::AppSink>()
        .unwrap();
    let (_up, _down, events) = gesture::probe(&one.stream, Some(sink.clone()));
    pipeline.set_state(gst::State::Playing).unwrap();
    let frame = sink.try_pull_sample(gst::ClockTime::from_seconds(2));
    let headers = |who: &str, permissions: &str| {
        let mut h = HeaderMap::new();
        let token = mint(&state.config.jwt_secret, who, Some(permissions), None);
        h.insert("authorization", format!("Bearer {token}").parse().unwrap());
        h
    };
    let agent = |who: &str, id: &str| {
        headers(
            who,
            &format!("{grant} coordinator:keyboard-mouse:{id} coordinator:snapshot:{id}"),
        )
    };
    let capture =
        |id: &str, h| preview::handle_snapshot(Path(id.to_string()), h, State(state.clone()));
    let action = |id: &str, h| {
        gesture::keyboard(
            State(state.clone()),
            Path(id.to_owned()),
            h,
            Json(
                serde_json::from_value(
                    json!({"keys":[],"mouse":{"x":0.5,"y":0.25,"buttons":[0]},"duration_ms":60}),
                )
                .unwrap(),
            ),
        )
    };
    let shot = capture("one", agent("operator", "one")).await;
    pipeline.set_state(gst::State::Null).unwrap();
    assert!(frame.is_some() && shot.is_ok());
    assert_eq!(one.peers.lock().await.len(), 0);
    for id in ["game", "two"] {
        assert_eq!(
            action(id, agent("operator", id)).await.err(),
            Some(StatusCode::FORBIDDEN)
        );
        assert_eq!(
            capture(id, agent("operator", id)).await.err(),
            Some(StatusCode::FORBIDDEN)
        );
    }
    assert_eq!(
        action("one", agent("stranger", "one")).await.err(),
        Some(StatusCode::NOT_FOUND)
    );
    assert_eq!(
        action("one", headers("operator", &grant)).await.err(),
        Some(StatusCode::FORBIDDEN)
    );
    assert_eq!(
        action(
            "game",
            headers("operator", "coordinator:keyboard-mouse:game")
        )
        .await
        .err(),
        Some(StatusCode::CONFLICT)
    );
    let result = action("one", agent("operator", "one")).await.unwrap();
    assert_eq!(result.0["status"], "released");
    let traffic: Vec<_> = events.try_iter().collect();
    assert_eq!(traffic.len(), 3);
    assert_eq!(traffic[0].name(), "MouseMoveAbsolute");
    assert_eq!(traffic[0].get::<f64>("pointer_x").unwrap(), 160.);
    assert_eq!(traffic[0].get::<f64>("pointer_y").unwrap(), 45.);
    assert!(traffic[1].get::<bool>("pressed").unwrap());
    assert!(!traffic[2].get::<bool>("pressed").unwrap());
    let report = control(
        State(state.clone()),
        Path("one".into()),
        headers("operator", "coordinator:installation:one"),
        Json(Command { takeover: true }),
    )
    .await
    .unwrap();
    assert_eq!(report.0["agent"], false);
    assert_eq!(
        action("one", agent("operator", "one")).await.err(),
        Some(StatusCode::FORBIDDEN)
    );
    assert_eq!(
        capture("one", agent("operator", "one")).await.err(),
        Some(StatusCode::FORBIDDEN)
    );
    assert!(events.try_recv().is_err());
}
