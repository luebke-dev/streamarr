//! Live verification and processing metrics. A restart revalidates files from the
//! download checkpoints, so these counters must never be restored from disk.
use serde::{Serialize, Serializer};
use tokio::sync::watch;
use tokio_util::sync::CancellationToken;

#[derive(Debug, Clone, Copy, Serialize, PartialEq)]
#[serde(tag = "phase", rename_all = "snake_case")]
pub enum Phase {
    Verifying {
        progress: Option<f64>,
    },
    Recovering {
        progress: f64,
    },
    Repairing {
        progress: Option<f64>,
    },
    Waiting,
    Extracting {
        processed_bytes: u64,
        total_bytes: u64,
    },
    Finalizing,
}

/// A job and its reader share a small snapshot. Updates never need the
/// worker-wide job lock and cannot race a later attempt of the same job.
#[derive(Debug, Clone)]
pub struct Processing {
    phase: watch::Sender<Phase>,
    stop: CancellationToken,
}

impl Processing {
    pub fn new() -> Self {
        Self {
            phase: watch::channel(Phase::Verifying { progress: None }).0,
            stop: CancellationToken::new(),
        }
    }

    pub fn set(&self, phase: Phase) {
        self.phase.send_replace(phase);
    }

    pub fn snapshot(&self) -> Phase {
        *self.phase.borrow()
    }

    /// The transfer reporter may update or clear its own checkpoint check.
    /// PAR2 and extraction take ownership of the slot once transfers finish.
    pub fn report_check(&self, slot: &mut Option<Self>, progress: Option<f64>) {
        if slot
            .as_ref()
            .is_some_and(|p| !self.phase.same_channel(&p.phase))
        {
            return;
        }
        *slot = progress.map(|percent| {
            self.set(Phase::Verifying {
                progress: Some(percent),
            });
            self.clone()
        });
    }

    pub async fn extracting(&self) {
        let mut phases = self.phase.subscribe();
        let _ = phases
            .wait_for(|p| matches!(p, Phase::Extracting { .. }))
            .await;
    }

    pub fn interrupt(&self) {
        self.stop.cancel();
    }

    pub async fn interrupted(&self) {
        self.stop.cancelled().await;
    }
}

impl Serialize for Processing {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.snapshot().serialize(serializer)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn checkpoint_progress_never_overwrites_a_later_stage() {
        let checks = Processing::new();
        let mut slot = None;
        checks.report_check(&mut slot, Some(40.0));
        assert_eq!(
            slot.as_ref().unwrap().snapshot(),
            Phase::Verifying {
                progress: Some(40.0)
            }
        );
        checks.report_check(&mut slot, None);
        assert!(slot.is_none());
        let repair = Processing::new();
        repair.set(Phase::Repairing {
            progress: Some(12.0),
        });
        slot = Some(repair);
        checks.report_check(&mut slot, Some(75.0));
        checks.report_check(&mut slot, None);
        assert_eq!(
            slot.unwrap().snapshot(),
            Phase::Repairing {
                progress: Some(12.0)
            }
        );
    }
}
