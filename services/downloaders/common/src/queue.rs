use chrono::{DateTime, Utc};
use serde::Deserialize;
use std::cmp::{Ordering, Reverse};
use std::collections::{BinaryHeap, HashMap};
use std::sync::{Arc, Mutex, MutexGuard};
use tokio::sync::Notify;
use uuid::Uuid;

/// Reserved for downloads needed by a user who pressed Play.
pub const PLAY_NOW: u8 = 10;
/// The next episode yields to explicit Play requests but takes precedence
/// over all ordinary downloads (priorities 1 through 8).
pub const PREFETCH: u8 = 9;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Promotion {
    #[serde(default)]
    pub priority: PlaybackPriority,
}

#[derive(Default, Deserialize)]
#[serde(rename_all = "snake_case")]
#[repr(u8)]
pub enum PlaybackPriority {
    #[default]
    PlayNow = PLAY_NOW,
    Prefetch = PREFETCH,
}

#[derive(Default)]
pub struct PriorityQueue {
    state: Mutex<State>,
    changed: Notify,
}

#[derive(Default)]
struct State {
    pending: BinaryHeap<QueueEntry>,
    running: HashMap<Uuid, Transfer>,
}

struct Transfer {
    entry: QueueEntry,
    manual_pause: bool,
    preempted: bool,
}

/// A task owns its slot until all its resources have been released, including
/// when it errors, is cancelled or unwinds. Only the scheduler can hand it out.
pub struct Slot {
    pub job_id: Uuid,
    queue: Arc<PriorityQueue>,
}

impl Drop for Slot {
    fn drop(&mut self) {
        self.queue.state().running.remove(&self.job_id);
        self.queue.changed.notify_one();
    }
}

impl PriorityQueue {
    pub fn new() -> Self {
        Self::default()
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|poisoned| {
            tracing::error!("Recovering poisoned downloader queue lock");
            self.state.clear_poison();
            poisoned.into_inner()
        })
    }

    pub fn push(&self, entry: QueueEntry) {
        self.state().pending.push(entry);
        self.changed.notify_one();
    }

    pub fn promote(&self, job_id: Uuid, priority: u8) {
        let mut state = self.state();
        if let Some(transfer) = state.running.get_mut(&job_id) {
            // A late promotion must not promote seeding or downgrade a Play.
            if transfer.entry.priority != 0 {
                transfer.entry.priority = transfer.entry.priority.max(priority);
            }
        }
        // A provider retry can already be queued while its old task exits.
        if state.pending.iter().any(|e| e.job_id == job_id) {
            let mut entries = std::mem::take(&mut state.pending).into_vec();
            for entry in &mut entries {
                if entry.job_id == job_id {
                    entry.priority = entry.priority.max(priority);
                }
            }
            state.pending = BinaryHeap::from(entries);
        }
        drop(state);
        self.changed.notify_one();
    }

    pub fn set_paused(&self, job_id: Uuid, paused: bool) {
        if let Some(transfer) = self.state().running.get_mut(&job_id) {
            transfer.manual_pause = paused;
        }
        self.changed.notify_one();
    }

    /// Uploading to peers after a completed download is background work,
    /// even if the transfer originally served a playback request.
    pub fn seeding(&self, job_id: Uuid) {
        if let Some(transfer) = self.state().running.get_mut(&job_id) {
            transfer.entry.priority = 0;
        }
        self.changed.notify_one();
    }

    pub fn is_preempted(&self, id: Uuid) -> bool {
        self.state().running.get(&id).is_some_and(|t| t.preempted)
    }

    /// Reconcile running transfers before taking another job. Parked jobs
    /// retain their handles, but consume neither a playback slot nor new
    /// requests. Explicitly paused jobs never become runnable here.
    pub fn next(self: &Arc<Self>, limit: usize, ready: bool) -> Option<Slot> {
        let mut state = self.state();
        let limit = limit.max(1);
        // A preempted task keeps its resources until resumed. Bound the total
        // by one set per tier, reserving room for Play even with one slot.
        // Do not park seeders or other tasks if a full set of handles would
        // prevent the pending job from ever starting.
        let pending_priority = state.pending.peek().and_then(|next| {
            let tiers = match next.priority {
                PLAY_NOW.. => 3,
                PREFETCH => 2,
                _ => 1,
            };
            (state.running.len() < limit.saturating_mul(tiers)
                && !state.running.contains_key(&next.job_id))
            .then_some(next.priority)
        });
        let minimum = state
            .running
            .values()
            .filter(|t| !t.manual_pause)
            .map(|t| t.entry.priority)
            .chain(pending_priority)
            .filter(|&p| p >= PREFETCH)
            .max()
            .unwrap_or_default();
        let mut active: Vec<_> = state.running.values_mut().collect();
        active.sort_by_key(|t| {
            (
                Reverse(t.entry.priority),
                t.entry.created_at,
                t.entry.job_id,
            )
        });
        let mut transferring = 0;
        for t in active {
            t.preempted = t.entry.priority < minimum || transferring >= limit;
            if !t.preempted && !t.manual_pause {
                transferring += 1;
            }
        }
        if !ready || transferring >= limit || pending_priority? < minimum {
            return None;
        }
        let entry = state.pending.pop()?;
        let job_id = entry.job_id;
        state.running.insert(
            job_id,
            Transfer {
                entry,
                manual_pause: false,
                preempted: false,
            },
        );
        Some(Slot {
            job_id,
            queue: self.clone(),
        })
    }

    pub async fn changed(&self) {
        self.changed.notified().await;
    }

    pub fn remove(&self, job_id: &Uuid) -> bool {
        let mut state = self.state();
        let before = state.pending.len();
        state.pending.retain(|entry| entry.job_id != *job_id);
        let removed = before != state.pending.len();
        drop(state);
        self.changed.notify_one();
        removed
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn len(&self) -> usize {
        self.state().pending.len()
    }
}

impl Eq for QueueEntry {}
impl PartialEq for QueueEntry {
    fn eq(&self, other: &Self) -> bool {
        self.priority == other.priority && self.created_at == other.created_at
    }
}

impl Ord for QueueEntry {
    fn cmp(&self, other: &Self) -> Ordering {
        self.priority
            .cmp(&other.priority)
            .then_with(|| other.created_at.cmp(&self.created_at)) // older first
    }
}

impl PartialOrd for QueueEntry {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

#[derive(Debug, Clone)]
pub struct QueueEntry {
    pub job_id: Uuid,
    pub priority: u8,
    pub created_at: DateTime<Utc>,
}

#[cfg(test)]
mod tests {
    use super::*;

    fn enqueue(q: &PriorityQueue, priority: u8, timestamp: i64) -> Uuid {
        let job_id = Uuid::new_v4();
        q.push(QueueEntry {
            job_id,
            priority,
            created_at: DateTime::from_timestamp(timestamp, 0).unwrap(),
        });
        job_id
    }

    #[test]
    fn a_full_set_of_parked_handles_keeps_making_progress() {
        let q = Arc::new(PriorityQueue::new());
        let regular = enqueue(&q, 5, 1);
        let slot = q.next(1, true).unwrap();
        let seed = enqueue(&q, PREFETCH, 2);
        let _seeder = q.next(1, true).unwrap();
        q.seeding(seed);
        let next = enqueue(&q, PREFETCH, 3);
        assert!(q.next(1, true).is_none());
        assert!(!q.is_preempted(regular));
        let play = enqueue(&q, PLAY_NOW, 4);
        let immediate = q.next(1, true).unwrap();
        assert_eq!(immediate.job_id, play);
        drop(immediate);
        drop(slot);
        assert_eq!(q.next(1, true).unwrap().job_id, next);
    }

    #[test]
    fn playback_then_prefetch_then_background_even_with_only_one_slot() {
        let q = Arc::new(PriorityQueue::new());
        let regular = enqueue(&q, 5, 1);
        let _regular = q.next(1, true).unwrap();
        let next = enqueue(&q, PREFETCH, 2);
        let prefetch = q.next(1, true).expect("prefetch must preempt background");
        assert_eq!(prefetch.job_id, next);
        assert!(q.is_preempted(regular));
        let now = enqueue(&q, PLAY_NOW, 3);
        let play = q.next(1, true).expect("play must preempt prefetch");
        assert_eq!(play.job_id, now);
        assert!(q.is_preempted(regular) && q.is_preempted(next));
        drop(play);
        assert!(q.next(1, true).is_none());
        assert!(!q.is_preempted(next) && q.is_preempted(regular));
        drop(prefetch);
        assert!(q.next(1, true).is_none());
        assert!(!q.is_preempted(regular));
    }

    #[test]
    fn prefetch_parks_all_lower_priorities_and_honors_manual_pauses() {
        let q = Arc::new(PriorityQueue::new());
        let regular = enqueue(&q, 5, 1);
        let _regular = q.next(2, true).unwrap();
        let next = enqueue(&q, PREFETCH, 2);
        let _prefetch = q.next(2, true).unwrap();
        assert!(q.is_preempted(regular));
        q.set_paused(next, true);
        assert!(q.next(2, true).is_none());
        assert!(!q.is_preempted(regular));
        q.set_paused(next, false);
        assert!(q.next(2, true).is_none());
        assert!(q.is_preempted(regular));
        q.seeding(next);
        assert!(q.next(2, true).is_none());
        assert!(!q.is_preempted(regular));
    }

    #[test]
    fn playback_preempts_every_background_transfer_until_last_request_finishes() {
        let q = Arc::new(PriorityQueue::new());
        let first = enqueue(&q, 5, 1);
        let second = enqueue(&q, 5, 2);
        let third = enqueue(&q, 5, 3);
        let background = [q.next(2, true).unwrap(), q.next(2, true).unwrap()];
        let album = enqueue(&q, 5, 4);
        q.promote(album, PLAY_NOW);
        q.promote(album, PREFETCH);
        assert!(q.next(2, false).is_none());
        let a = q.next(2, true).unwrap();
        assert_eq!(a.job_id, album);
        assert!(q.is_preempted(first) && q.is_preempted(second));
        assert!(q.next(2, true).is_none());
        let movie = enqueue(&q, PLAY_NOW, 5);
        let b = q.next(2, true).unwrap();
        assert_eq!(b.job_id, movie);
        drop(a);
        assert!(q.next(2, true).is_none());
        assert!(q.is_preempted(first) && q.is_preempted(second));
        drop(b);
        assert!(q.next(2, true).is_none());
        assert!(!q.is_preempted(first) && !q.is_preempted(second));
        drop(background);
        assert_eq!(q.next(2, true).unwrap().job_id, third);
        assert!(q.is_empty());
    }

    #[test]
    fn promotion_in_place_and_seeding_do_not_duplicate_or_starve_transfers() {
        let q = Arc::new(PriorityQueue::new());
        let first = enqueue(&q, 5, 1);
        let second = enqueue(&q, 5, 2);
        let _background = [q.next(2, true).unwrap(), q.next(2, true).unwrap()];
        q.promote(second, PLAY_NOW);
        assert!(q.next(2, true).is_none());
        assert!(q.is_preempted(first));
        assert!(!q.is_preempted(second));
        q.set_paused(second, true);
        assert!(q.next(2, true).is_none());
        assert!(!q.is_preempted(first));
        q.set_paused(second, false);
        assert!(q.next(2, true).is_none());
        assert!(q.is_preempted(first));
        q.seeding(second);
        assert!(q.next(2, true).is_none());
        assert!(!q.is_preempted(first));
    }

    #[test]
    fn cancelled_request_and_provider_retry_preserve_concurrency() {
        let q = Arc::new(PriorityQueue::new());
        let regular = enqueue(&q, 5, 1);
        let task = q.next(1, true).unwrap();
        let urgent = enqueue(&q, PLAY_NOW, 2);
        assert!(q.remove(&urgent));
        assert!(q.next(1, true).is_none());
        assert!(!q.is_preempted(regular));
        q.push(QueueEntry {
            job_id: regular,
            priority: 5,
            created_at: Utc::now(),
        });
        q.promote(regular, PLAY_NOW);
        assert!(q.next(1, true).is_none());
        drop(task);
        assert!(q.next(1, false).is_none());
        assert_eq!(q.next(1, true).unwrap().job_id, regular);
        assert!(q.is_empty());
    }

    #[test]
    fn prioritizes_then_orders_by_age_and_supports_removal() {
        let q = Arc::new(PriorityQueue::new());
        let now = Utc::now();
        let entry = |priority, delta| QueueEntry {
            job_id: Uuid::new_v4(),
            priority,
            created_at: now + chrono::Duration::seconds(delta),
        };
        let jobs = [entry(1, 0), entry(3, 2), entry(3, 1), entry(4, 4)];
        for job in &jobs {
            q.push(job.clone());
        }
        assert!(q.remove(&jobs[3].job_id));
        for n in [2, 1, 0] {
            assert_eq!(q.next(1, true).unwrap().job_id, jobs[n].job_id);
        }
        assert!(q.is_empty());
    }
}
