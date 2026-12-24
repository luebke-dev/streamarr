//! One-use handoff between the authenticated Streamarr API and the media gateway.
//! The client receives neither a host path nor the runner credential.
use super::{Media, Runner};
use axum::{
    extract::{Request, State},
    http::{header, HeaderMap, HeaderValue, StatusCode},
    response::{IntoResponse, Response},
    Json,
};
use serde::Deserialize;
use std::{
    fs::File,
    os::{fd::AsRawFd, unix::fs::OpenOptionsExt},
    path::{Component, Path},
    time::{Duration, Instant},
};
use tower_http::services::ServeFile;
use uuid::Uuid;

const TTL: Duration = Duration::from_secs(15);
const MAX_PENDING: usize = 256;
pub(super) const INPUTS: &[&str] = &[
    "/library",
    "/downloads",
    "/usenet-downloads",
    "/torrent-downloads",
];

pub(super) fn input_path(path: &Path) -> bool {
    path.as_os_str().len() <= 4096
        && path
            .components()
            .all(|c| matches!(c, Component::RootDir | Component::Normal(_)))
        && INPUTS
            .iter()
            .any(|root| path.starts_with(root) && path != Path::new(root))
}

pub(super) fn safe_id(s: &str) -> bool {
    (1..=128).contains(&s.len())
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
}

pub(super) fn cache_id(s: &str) -> bool {
    s.len() == 32 && s.bytes().all(|c| c.is_ascii_hexdigit())
}

fn output_path(path: &Path) -> bool {
    let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
        return false;
    };
    let numbered = |n: &str| (3..=10).contains(&n.len()) && n.bytes().all(|b| b.is_ascii_digit());
    if path.parent() == Some(Path::new("/temp")) {
        return name
            .strip_suffix(".ts")
            .and_then(|s| s.rsplit_once('_'))
            .is_some_and(|(id, n)| safe_id(id) && numbered(n));
    }
    path.parent().and_then(Path::parent) == Some(Path::new("/cache/trickplay"))
        && path
            .parent()
            .and_then(Path::file_name)
            .and_then(|s| s.to_str())
            .is_some_and(cache_id)
        && name
            .strip_prefix("sprite_")
            .and_then(|s| s.strip_suffix(".webp"))
            .is_some_and(numbered)
}

/// Pin the opened inode before handing it to FFmpeg or Tower. Resolve through
/// procfs after open to reject swapped parents and links out of the media tree.
pub(super) fn open_input(path: &Path, allow_output: bool) -> Result<File, StatusCode> {
    let allowed = |p: &Path| input_path(p) || (allow_output && output_path(p));
    if !allowed(path) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let file = File::options()
        .read(true)
        .custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW)
        .open(path)
        .map_err(|_| StatusCode::NOT_FOUND)?;
    if !file.metadata().is_ok_and(|m| m.is_file()) {
        return Err(StatusCode::NOT_FOUND);
    }
    let actual = std::fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd()))
        .map_err(|_| StatusCode::NOT_FOUND)?;
    if actual != path || !allowed(&actual) {
        return Err(StatusCode::NOT_FOUND);
    }
    Ok(file)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Open {
    path: String,
    media_type: String,
    #[serde(default)]
    disposition: Option<String>,
    #[serde(default)]
    immutable: bool,
}

pub(super) struct Grant {
    created: Instant,
    file: File,
    headers: HeaderMap,
}

pub(super) async fn register(
    State(runner): State<Runner>,
    headers: HeaderMap,
    Json(input): Json<Open>,
) -> Result<impl IntoResponse, StatusCode> {
    runner.authorize(&headers)?;
    let mut response_headers = HeaderMap::new();
    if input.media_type.len() > 128
        || !["audio/", "video/", "application/", "image/", "text/"]
            .iter()
            .any(|prefix| input.media_type.starts_with(prefix))
    {
        return Err(StatusCode::BAD_REQUEST);
    }
    response_headers.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_str(&input.media_type).map_err(|_| StatusCode::BAD_REQUEST)?,
    );
    if let Some(disposition) = input.disposition {
        if disposition.len() > 4096
            || !(disposition.starts_with("attachment;") || disposition.starts_with("inline;"))
        {
            return Err(StatusCode::BAD_REQUEST);
        }
        response_headers.insert(
            header::CONTENT_DISPOSITION,
            HeaderValue::from_str(&disposition).map_err(|_| StatusCode::BAD_REQUEST)?,
        );
        response_headers.insert(
            header::ACCESS_CONTROL_EXPOSE_HEADERS,
            HeaderValue::from_static("Content-Disposition"),
        );
    }
    response_headers.insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static(if input.immutable {
            "private, max-age=31536000"
        } else {
            "private, max-age=3600"
        }),
    );
    let file = tokio::task::spawn_blocking(move || open_input(Path::new(&input.path), true))
        .await
        .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)??;
    let id = Uuid::new_v4().simple().to_string();
    {
        let mut grants = runner.grants.lock();
        grants.retain(|_, g| g.created.elapsed() < TTL);
        if grants.len() >= MAX_PENDING {
            return Err(StatusCode::SERVICE_UNAVAILABLE);
        }
        grants.insert(
            id.clone(),
            Grant {
                created: Instant::now(),
                file,
                headers: response_headers,
            },
        );
    }
    Ok((
        [(header::CACHE_CONTROL, "no-store")],
        Json(serde_json::json!({"grant": id})),
    ))
}

impl Media {
    pub(super) fn expire_grants(&self) {
        self.grants.lock().retain(|_, g| g.created.elapsed() < TTL);
    }
}

pub(super) async fn read(
    State(runner): State<Runner>,
    request: Request,
) -> Result<Response, StatusCode> {
    let id = request
        .headers()
        .get("x-streamarr-grant")
        .and_then(|s| s.to_str().ok())
        .ok_or(StatusCode::NOT_FOUND)?;
    let grant = runner
        .grants
        .lock()
        .remove(id)
        .filter(|g| g.created.elapsed() < TTL)
        .ok_or(StatusCode::NOT_FOUND)?;
    let mut service = ServeFile::new(format!("/proc/self/fd/{}", grant.file.as_raw_fd()));
    let mut response = service
        .try_call(request)
        .await
        .map_err(|_| StatusCode::NOT_FOUND)?
        .into_response();
    if response.status().is_success() {
        response.headers_mut().extend(grant.headers);
    }
    Ok(response)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn restrict_sources_and_generated_assets() {
        for valid in [
            "/library/shows/example.mp4",
            "/downloads/movie.mkv",
            "/usenet-downloads/show s1.mkv",
            "/torrent-downloads/demo.mkv",
        ] {
            assert!(input_path(Path::new(valid)));
        }
        for invalid in [
            "/tmp/a",
            "/library/../../etc/shadow",
            "/library-fake/show",
            "/dev/zero",
            "/cache/secret",
            "/state/coordinator/runner-settings.json",
            "http://example.org/a",
            "/temp/file.ts",
        ] {
            assert!(!input_path(Path::new(invalid)));
            assert!(!output_path(Path::new(invalid)));
        }
        assert!(output_path(Path::new("/temp/id-x_1220.ts")));
        assert!(output_path(Path::new(
            "/cache/trickplay/abcdefaaabcdefaaabcdefaaabcdefaa/sprite_001.webp"
        )));
        assert!(!output_path(Path::new(
            "/cache/trickplay/../sprite_000.webp"
        )));
    }
}
