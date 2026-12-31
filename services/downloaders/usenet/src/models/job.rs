use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use streamarr_downloader_common::queue::{job_priority, QueueEntry};

use uuid::Uuid;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum JobStatus {
    Queued,
    Downloading,
    Paused,
    Completed,
    Failed,
    Cancelled,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Job {
    pub id: Uuid,
    pub name: String,
    pub status: JobStatus,
    pub priority: u8,
    pub category: Option<String>,
    pub destination: Option<String>,
    pub progress: f64,
    pub error: Option<String>,
    pub created_at: DateTime<Utc>,
    pub started_at: Option<DateTime<Utc>>,
    pub completed_at: Option<DateTime<Utc>>,
    pub total_bytes: u64,
    pub downloaded_bytes: u64,
    /// Current download speed in bytes/sec (live; 0 when not downloading).
    #[serde(default)]
    pub speed_bps: u64,
    #[serde(skip_deserializing, skip_serializing_if = "Option::is_none")]
    pub processing: Option<super::processing::Processing>,
}

impl Job {
    pub fn entry(&self) -> QueueEntry {
        QueueEntry {
            job_id: self.id,
            priority: self.priority,
            created_at: self.created_at,
        }
    }

    pub fn new(request: CreateJobRequest) -> Self {
        Self {
            id: request.job_id.unwrap_or_else(Uuid::new_v4),
            name: request.name,
            status: JobStatus::Queued,
            priority: job_priority(request.priority),
            category: request.category,
            destination: request.destination,
            progress: 0.0,
            error: None,
            created_at: Utc::now(),
            started_at: None,
            completed_at: None,
            total_bytes: 0,
            downloaded_bytes: 0,
            speed_bps: 0,
            processing: None,
        }
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateJobRequest {
    pub job_id: Option<Uuid>,
    pub name: String,
    pub nzb_url: Option<String>,
    pub nzb_content: Option<String>,
    pub priority: Option<u8>,
    pub category: Option<String>,
    pub destination: Option<String>,
}
