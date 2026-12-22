use chrono::{DateTime, Utc};
use std::cmp::{Ordering, Reverse};
use std::collections::{BinaryHeap, HashMap};
use std::sync::{Arc, Mutex, MutexGuard};
use tokio::sync::Notify;
use uuid::Uuid;

/// Reserved for downloads needed by a user who pressed Play.
pub const PLAY_NOW: u8 = 10;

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

    pub fn promote(&self, job_id: Uuid) {
        let mut state = self.state();
        if let Some(transfer) = state.running.get_mut(&job_id) {
            transfer.entry.priority = PLAY_NOW;
        }
        // A provider retry can already be queued while its old task exits.
        if state.pending.iter().any(|e| e.job_id == job_id) {
            let mut entries = std::mem::take(&mut state.pending).into_vec();
            for entry in &mut entries {
                if entry.job_id == job_id {
                    entry.priority = PLAY_NOW;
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
        let pending = state.pending.peek().is_some_and(|e| e.priority >= PLAY_NOW);
        let mut active: Vec<_> = state.running.values_mut().collect();
        active.sort_by_key(|t| {
            (
                Reverse(t.entry.priority),
                t.entry.created_at,
                t.entry.job_id,
            )
        });
        let playback = pending
            || active
                .iter()
                .any(|t| !t.manual_pause && t.entry.priority >= PLAY_NOW);
        let mut transferring = 0;
        for t in active {
            t.preempted = (playback && t.entry.priority < PLAY_NOW) || transferring >= limit;
            if !t.preempted && !t.manual_pause {
                transferring += 1;
            }
        }
        // Reserve one additional set of slots exclusively for playback.
        // Individually paused workers must not grow without bound.
        let budget = if playback {
            limit.saturating_mul(2)
        } else {
            limit
        };
        if !ready || transferring >= limit || state.running.len() >= budget {
            return None;
        }
        let next = state.pending.peek()?;
        if (playback && next.priority < PLAY_NOW) || state.running.contains_key(&next.job_id) {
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
    fn playback_preempts_every_background_transfer_until_last_request_finishes() {
        let q = Arc::new(PriorityQueue::new());
        let first = enqueue(&q, 5, 1);
        let second = enqueue(&q, 5, 2);
        let third = enqueue(&q, 5, 3);
        let background = [q.next(2, true).unwrap(), q.next(2, true).unwrap()];
        let album = enqueue(&q, 5, 4);
        q.promote(album);
        q.promote(album);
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
        q.promote(second);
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
        q.promote(regular);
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
