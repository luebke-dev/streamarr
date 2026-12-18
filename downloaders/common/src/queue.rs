use chrono::{DateTime, Utc};
use std::cmp::Ordering;
use std::collections::BinaryHeap;
use tokio::sync::Notify;
use uuid::Uuid;

pub struct PriorityQueue {
    heap: std::sync::Mutex<BinaryHeap<QueueEntry>>,
    notify: Notify,
}

impl PriorityQueue {
    pub fn new() -> Self {
        Self {
            heap: std::sync::Mutex::new(BinaryHeap::new()),
            notify: Notify::new(),
        }
    }

    fn heap(&self) -> std::sync::MutexGuard<'_, BinaryHeap<QueueEntry>> {
        self.heap.lock().unwrap_or_else(|poisoned| {
            tracing::error!("Recovering poisoned downloader queue lock");
            self.heap.clear_poison();
            poisoned.into_inner()
        })
    }

    pub fn push(&self, entry: QueueEntry) {
        {
            let mut heap = self.heap();
            heap.push(entry);
        }
        self.notify.notify_one();
    }

    pub fn pop(&self) -> Option<QueueEntry> {
        let mut heap = self.heap();
        heap.pop()
    }

    /// Wait until an item is available, then pop it.
    pub async fn pop_wait(&self) -> QueueEntry {
        loop {
            if let Some(entry) = self.pop() {
                return entry;
            }
            self.notify.notified().await;
        }
    }

    pub fn remove(&self, job_id: &Uuid) -> bool {
        let mut heap = self.heap();
        let before = heap.len();
        heap.retain(|entry| entry.job_id != *job_id);
        before != heap.len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
    pub fn len(&self) -> usize {
        self.heap().len()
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

impl Default for PriorityQueue {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn prioritizes_then_orders_by_age_and_supports_removal() {
        let q = PriorityQueue::new();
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
            assert_eq!(q.pop().unwrap().job_id, jobs[n].job_id);
        }
        assert!(q.is_empty());
    }
}
