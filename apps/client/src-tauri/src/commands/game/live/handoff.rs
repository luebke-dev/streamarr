//! Keep a candidate peer isolated until it supplies the first decodable frame.
use super::*;

pub(super) struct Handoff {
    pub(super) next: ReceiverPeer,
    pub(super) sinks: std::sync::mpsc::Receiver<gstreamer_app::AppSink>,
    pub(super) channels: std::sync::mpsc::Receiver<gst_webrtc::WebRTCDataChannel>,
    pub(super) volumes: std::sync::mpsc::Receiver<gst::Element>,
    pub(super) video: Option<gstreamer_app::AppSink>,
    pub(super) tx: tokio::sync::mpsc::UnboundedSender<String>,
    pub(super) events: std::sync::mpsc::Receiver<ServerMessage>,
    pub(super) status: Arc<Mutex<SessionState>>,
    pub(super) reset: Arc<tokio::sync::Notify>,
    pub(super) worker: tokio::task::JoinHandle<()>,
    pub(super) count: Arc<std::sync::atomic::AtomicU64>,
    pub(super) net: Arc<Mutex<Network>>,
    pub(super) warming: Arc<std::sync::atomic::AtomicBool>,
    pub(super) since: std::time::Instant,
}

fn can_continue(
    finished: bool,
    elapsed: std::time::Duration,
    terminal: bool,
    streaming: bool,
) -> bool {
    !finished && elapsed.as_secs() < 12 && !terminal && streaming
}

impl Handoff {
    pub(super) fn start(
        config: &receiver::ReceiverConfig<'_>,
        since: std::time::Instant,
        connect: impl FnOnce(
            tokio::sync::mpsc::UnboundedReceiver<String>,
            std::sync::mpsc::Sender<ServerMessage>,
            Arc<Mutex<SessionState>>,
            Arc<tokio::sync::Notify>,
            Option<Arc<std::sync::atomic::AtomicBool>>,
        ) -> tokio::task::JoinHandle<()>,
    ) -> Result<Self, Box<dyn std::error::Error>> {
        let (tx, rx) = tokio::sync::mpsc::unbounded_channel();
        let (input, events) = std::sync::mpsc::channel();
        let count = Arc::new(std::sync::atomic::AtomicU64::new(0));
        let net = Arc::new(Mutex::new(Network::default()));
        let (next, sinks, channels, volumes) = receiver::connect(config, &tx, &count, &net)?;
        let status = Arc::new(Mutex::new(SessionState::Connecting));
        let reset = Arc::new(tokio::sync::Notify::new());
        let warming = Arc::new(std::sync::atomic::AtomicBool::new(true));
        let worker = connect(
            rx,
            input,
            status.clone(),
            reset.clone(),
            Some(warming.clone()),
        );
        Ok(Self {
            next,
            sinks,
            channels,
            volumes,
            video: None,
            tx,
            events,
            status,
            reset,
            worker,
            count,
            net,
            warming,
            since,
        })
    }

    pub(super) fn pump(&mut self, pacing: &str) {
        while let Ok(message) = self.events.try_recv() {
            if let ServerMessage::Offer { sdp } = &message {
                answer_offer(&self.next.webrtc, sdp, &self.tx);
            }
            apply_message(
                &mut self.status.lock().unwrap(),
                &message,
                &self.next.webrtc,
            );
        }
        if let Ok(s) = self.sinks.try_recv() {
            pace(&s, pacing);
            self.video = Some(s);
        }
    }

    pub(super) fn poll(
        &mut self,
        pacing: &str,
        streaming: bool,
    ) -> Result<Option<gst::Sample>, ()> {
        self.pump(pacing);
        if !can_continue(
            self.worker.is_finished(),
            self.since.elapsed(),
            self.status.lock().unwrap().is_terminal(),
            streaming,
        ) {
            self.worker.abort();
            return Err(());
        }
        Ok(self
            .video
            .as_ref()
            .and_then(|v| v.try_pull_sample(gst::ClockTime::ZERO)))
    }
}

#[test]
fn candidate_requires_a_running_peer_and_live_session_before_deadline() {
    use std::time::Duration;
    let active = Duration::from_millis(11999);
    assert!(can_continue(false, active, false, true));
    assert!(!can_continue(false, Duration::from_secs(12), false, true));
    assert!(!can_continue(true, active, false, true));
    assert!(!can_continue(false, active, true, true));
    assert!(!can_continue(false, active, false, false));
}
