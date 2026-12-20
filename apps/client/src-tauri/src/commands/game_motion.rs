//! Match Android's sequenced, unreliable stick updates with a reliable final value.
use serde_json::Value;
use std::time::{Duration, Instant};

#[derive(Default)]
pub(super) struct Motion {
    sequence: u64,
    pending: [Option<(Instant, String)>; 4],
}
impl Motion {
    pub fn route(
        &mut self,
        mut data: Value,
        now: Instant,
        mut fast: impl FnMut(&str) -> bool,
        reliable: impl FnOnce(&str) -> bool,
    ) -> bool {
        let axis = match (data["stick"].as_u64(), data["axis"].as_u64()) {
            (Some(s @ 0..=1), Some(a @ 0..=1))
                if data["type"] == "gamepadaxis" && data["player"].as_u64().unwrap_or(0) == 0 =>
            {
                (2 * s + a) as usize
            }
            _ => return reliable(&data.to_string()),
        };
        self.pending[axis] = None;
        self.sequence += 1;
        data["seq"] = self.sequence.into();
        let json = data.to_string();
        if data["value"].as_f64().unwrap_or_default() != 0. && fast(&json) {
            self.pending[axis] = Some((now + Duration::from_millis(50), json));
            true
        } else {
            reliable(&json)
        }
    }
    pub fn flush(&mut self, now: Instant, mut reliable: impl FnMut(&str) -> bool) {
        for slot in &mut self.pending {
            if slot
                .as_ref()
                .is_some_and(|(due, data)| now >= *due && reliable(data))
            {
                *slot = None
            }
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn only_latest_held_value_is_repaired_and_release_cancels_repair() {
        let mut m = Motion::default();
        let now = Instant::now();
        let axis = |v| json!({"type":"gamepadaxis","stick":0,"axis":1,"value":v});
        for v in [0.1, 0.5] {
            assert!(m.route(axis(v), now, |_| true, |_| panic!()))
        }
        m.flush(now, |_| panic!());
        let later = now + Duration::from_millis(51);
        let mut seen = vec![];
        m.flush(later, |s| {
            seen.push(serde_json::from_str::<Value>(s).unwrap());
            true
        });
        assert_eq!(seen.len(), 1);
        assert_eq!(seen[0]["seq"], 2);
        m.route(axis(1.), later, |_| true, |_| panic!());
        assert!(m.route(axis(0.), later, |_| panic!(), |s| s.contains("\"seq\":4")));
        m.flush(later + Duration::from_secs(1), |_| panic!());
        assert!(m.route(axis(0.7), later, |_| false, |_| true));
        let mut second = axis(1.);
        second["player"] = 1.into();
        assert!(m.route(second, later, |_| panic!(), |s| !s.contains("seq")));
    }
}
