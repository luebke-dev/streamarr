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
    Seeding,
    Completed,
    Failed,
    Cancelled,
}

impl JobStatus {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Queued => "queued",
            Self::Downloading => "downloading",
            Self::Paused => "paused",
            Self::Seeding => "seeding",
            Self::Completed => "completed",
            Self::Failed => "failed",
            Self::Cancelled => "cancelled",
        }
    }
}

#[derive(Debug, Serialize)]
pub struct Job {
    pub id: Uuid,
    pub name: String,
    pub status: JobStatus,
    pub priority: u8,
    pub category: Option<String>,
    pub destination: Option<String>,
    pub info_hash: Option<String>,
    pub progress: f64,
    pub error: Option<String>,
    pub created_at: DateTime<Utc>,
    pub started_at: Option<DateTime<Utc>>,
    pub completed_at: Option<DateTime<Utc>>,
    pub total_bytes: u64,
    pub downloaded_bytes: u64,
    pub uploaded_bytes: u64,
    pub download_speed: u64,
    pub upload_speed: u64,
    pub peers_connected: u32,
    pub seeds_connected: u32,
}

impl Job {
    pub fn entry(&self) -> QueueEntry {
        QueueEntry {
            job_id: self.id,
            priority: self.priority,
            created_at: self.created_at,
        }
    }

    pub fn new(
        request: CreateJobRequest,
        fallback_name: String,
        info_hash: Option<String>,
    ) -> Self {
        Self {
            id: request.job_id.unwrap_or_else(Uuid::new_v4),
            name: request.name.unwrap_or(fallback_name),
            status: JobStatus::Queued,
            priority: job_priority(request.priority),
            category: request.category,
            destination: request.destination,
            info_hash,
            progress: 0.0,
            error: None,
            created_at: Utc::now(),
            started_at: None,
            completed_at: None,
            total_bytes: 0,
            downloaded_bytes: 0,
            uploaded_bytes: 0,
            download_speed: 0,
            upload_speed: 0,
            peers_connected: 0,
            seeds_connected: 0,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateJobRequest {
    pub job_id: Option<Uuid>,
    pub name: Option<String>,
    pub magnet_uri: Option<String>,
    pub torrent_url: Option<String>,
    pub torrent_content: Option<String>,
    pub priority: Option<u8>,
    pub category: Option<String>,
    pub destination: Option<String>,
}

/// Private transfer input. Never serialized as part of a status response.
pub enum TorrentSource {
    Magnet(String),
    Metadata(String),
}
