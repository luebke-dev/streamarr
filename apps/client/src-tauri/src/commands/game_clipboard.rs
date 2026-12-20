//! Only physical keys on the game surface may initiate an exchange.
// Never accept clipboard requests from the peer, webview or virtual input.
use gstreamer_webrtc::{WebRTCDataChannel, WebRTCDataChannelState};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::{
    collections::HashSet,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
const LIMIT: usize = 48 * 1024;
type Pending = Option<(u64, Instant)>;

#[derive(Default)]
pub(super) struct Bridge {
    held: HashSet<String>,
    pending: Arc<Mutex<Pending>>,
    sequence: Arc<AtomicU64>,
    ready: Arc<AtomicBool>,
}

fn valid(text: &str) -> bool {
    !text.is_empty() && text.len() <= LIMIT && !text.contains('\0')
}

fn accept<'a>(pending: &mut Pending, message: &'a str) -> Option<&'a str> {
    let (id, text) = message.strip_prefix("clip1:text:")?.split_once(':')?;
    let (expected, at) = (*pending)?;
    if id.parse::<u64>().ok()? != expected || at.elapsed() > Duration::from_secs(2) || !valid(text)
    {
        return None;
    }
    *pending = None;
    Some(text)
}

impl Bridge {
    pub fn bind(&mut self, channel: &WebRTCDataChannel) {
        *self = Self::default();
        let ready = self.ready.clone();
        let sequence = self.sequence.clone();
        let pending = Arc::downgrade(&self.pending);
        channel.connect_on_message_string(move |_, message| {
            let (Some(pending), Some(message)) = (pending.upgrade(), message) else {
                return;
            };
            if message == "clip1:ready" {
                ready.store(true, Ordering::Release);
                return;
            }
            let generation = sequence.load(Ordering::Acquire);
            let sequence = sequence.clone();
            let Some(text) = accept(&mut pending.lock().unwrap(), message) else {
                return;
            };
            let text = text.to_owned();
            let guard = Arc::downgrade(&pending);
            gtk::glib::idle_add_once(move || {
                if guard.upgrade().is_some() && sequence.load(Ordering::Acquire) == generation {
                    gtk::Clipboard::get(&gtk::gdk::SELECTION_CLIPBOARD).set_text(&text);
                }
            });
        });
        channel.connect_on_open(|ch| ch.send_string(Some("clip1:hello")));
        if channel.ready_state() == WebRTCDataChannelState::Open {
            channel.send_string(Some("clip1:hello"));
        }
    }
    pub fn reset(&mut self) {
        self.sequence.fetch_add(1, Ordering::Release);
        self.held.clear();
        *self.pending.lock().unwrap() = None;
    }
    fn shortcut(&mut self, code: &str, down: bool) -> bool {
        if !down {
            return self.held.remove(code) && matches!(code, "KeyC" | "KeyV");
        }
        if code.starts_with("Control")
            || code.starts_with("Alt")
            || code.starts_with("Shift")
            || code.starts_with("Meta")
        {
            self.held.insert(code.into());
            return false;
        }
        let modifier = |name: &str| self.held.iter().any(|k| k.starts_with(name));
        if matches!(code, "KeyC" | "KeyV")
            && modifier("Control")
            && !modifier("Alt")
            && !modifier("Meta")
            && !modifier("Shift")
        {
            self.held.insert(code.into());
            return true;
        }
        false
    }
    pub fn physical(&mut self, channel: &WebRTCDataChannel, code: &str, down: bool) -> bool {
        if !self.ready.load(Ordering::Acquire) || !self.shortcut(code, down) {
            return false;
        }
        if !down {
            return true;
        }
        let id = self.sequence.fetch_add(1, Ordering::AcqRel).wrapping_add(1);
        *self.pending.lock().unwrap() = None;
        if code == "KeyC" {
            *self.pending.lock().unwrap() = Some((id, Instant::now()));
            channel.send_string(Some(&format!("clip1:copy:{id}")));
        } else {
            let sequence = self.sequence.clone();
            let channel = channel.clone();
            let guard = Arc::downgrade(&self.pending);
            gtk::glib::idle_add_once(move || {
                if guard.upgrade().is_none() || sequence.load(Ordering::Acquire) != id {
                    return;
                }
                gtk::Clipboard::get(&gtk::gdk::SELECTION_CLIPBOARD).request_text(move |_, text| {
                    if let Some(text) = text.filter(|s| valid(s)) {
                        if guard.upgrade().is_some() && sequence.load(Ordering::Acquire) == id {
                            channel.send_string(Some(&format!("clip1:paste:{text}")));
                        }
                    }
                });
            });
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_plain_ctrl_chords() {
        let mut b = Bridge::default();
        assert!(!b.shortcut("KeyV", true));
        assert!(!b.shortcut("ControlRight", true));
        assert!(b.shortcut("KeyV", true));
        assert!(!b.shortcut("ControlRight", false));
        assert!(b.shortcut("KeyV", false));
        b.shortcut("ControlLeft", true);
        b.shortcut("ShiftLeft", true);
        assert!(!b.shortcut("KeyC", true));
        b.reset();
        assert!(!b.shortcut("KeyC", true));
    }
    #[test]
    fn copy_is_requested_once_and_expires() {
        let mut p = Some((7, Instant::now()));
        for invalid in [
            "clip1:paste:x",
            "clip1:text:8:old",
            "clip1:text:7:",
            "clip1:text:7:a\0b",
        ] {
            assert!(accept(&mut p, invalid).is_none())
        }
        let msg = "clip1:text:7:Äöß:🦊\n";
        assert_eq!(accept(&mut p, msg), Some("Äöß:🦊\n"));
        assert!(accept(&mut p, msg).is_none());
        assert!(accept(&mut Some((7, Instant::now() - Duration::from_secs(3))), msg).is_none());
        assert!(!valid(&"ä".repeat(LIMIT)));
    }
}
