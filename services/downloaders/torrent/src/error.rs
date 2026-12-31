use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};

#[derive(Debug, thiserror::Error)]
pub enum AppError {
    #[error(transparent)]
    Descriptor(#[from] streamarr_downloader_common::vpn::DescriptorError),

    #[error("Downloader network unavailable")]
    Unavailable,

    #[error("Job not found: {0}")]
    JobNotFound(String),

    #[error("Job is not in a controllable state")]
    JobConflict,

    #[error("Invalid torrent: {0}")]
    InvalidTorrent(String),

    #[error("Torrent engine error: {0}")]
    Engine(String),

    #[error("Database error: {0}")]
    Database(String),

    #[error("IO error: {0}")]
    Io(#[from] std::io::Error),
}

impl IntoResponse for AppError {
    fn into_response(self) -> Response {
        if let AppError::Descriptor(err) = self {
            return err.into_response();
        }
        let (status, message) = match &self {
            AppError::Unavailable => (StatusCode::SERVICE_UNAVAILABLE, self.to_string()),
            AppError::JobConflict => (StatusCode::CONFLICT, self.to_string()),
            AppError::JobNotFound(_) => (StatusCode::NOT_FOUND, self.to_string()),
            AppError::InvalidTorrent(_) => (StatusCode::BAD_REQUEST, self.to_string()),
            _ => (StatusCode::INTERNAL_SERVER_ERROR, self.to_string()),
        };

        let body = serde_json::json!({ "error": message });
        (status, axum::Json(body)).into_response()
    }
}

impl From<rusqlite::Error> for AppError {
    fn from(error: rusqlite::Error) -> Self {
        tracing::error!("Downloader storage unavailable: {error}");
        Self::Database("Storage unavailable".into())
    }
}
