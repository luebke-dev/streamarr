//! Authentication for the private downloader APIs and their terminal events.
use axum::{
    body::{to_bytes, Body},
    extract::{Request, State},
    http::StatusCode,
    middleware::{from_fn_with_state, Next},
    response::Response,
    Router,
};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use chrono::Utc;
use ring::hmac;

const HEADER: &str = "x-streamarr-signature";
const MAX_AGE_SECONDS: u64 = 300;
// Match the default limit of the Axum JSON extractor. Check headers first.
const MAX_BODY_BYTES: usize = 2 * 1024 * 1024;

#[derive(Clone)]
pub struct ServiceAuth {
    service: &'static str,
    key: hmac::Key,
}

impl ServiceAuth {
    pub fn from_env(service: &'static str) -> Result<Self, &'static str> {
        Self::new(
            service,
            &std::env::var("WEBHOOK_SECRET").unwrap_or_default(),
        )
    }

    pub fn new(service: &'static str, secret: &str) -> Result<Self, &'static str> {
        if secret.trim().is_empty() {
            return Err("WEBHOOK_SECRET is required for downloader authentication");
        }
        Ok(Self {
            service,
            key: hmac::Key::new(hmac::HMAC_SHA256, secret.as_bytes()),
        })
    }

    pub(crate) fn network_key(&self, domain: &[u8]) -> hmac::Key {
        hmac::Key::new(hmac::HMAC_SHA256, hmac::sign(&self.key, domain).as_ref())
    }

    pub(crate) fn policy_key(&self) -> hmac::Key {
        self.network_key(format!("streamarr/network/policy/v1/{}", self.service).as_bytes())
    }

    // Distinct from every HTTP signature domain. The API encrypts the
    // profile before sending it, so only ciphertext is stored on disk.
    pub(crate) fn profile_key(&self) -> ring::aead::LessSafeKey {
        use ring::aead::{LessSafeKey, UnboundKey, AES_256_GCM};
        let purpose = format!("streamarr-wireguard-v1/{}", self.service);
        let key = hmac::sign(&self.key, purpose.as_bytes());
        LessSafeKey::new(UnboundKey::new(&AES_256_GCM, key.as_ref()).expect("32-byte HMAC"))
    }

    pub(crate) fn protect(&self, router: Router) -> Router {
        router.layer(from_fn_with_state(self.clone(), authenticate))
    }

    // Same envelope as modules/downloads/service_auth.py. Bind the direction and
    // service so a callback cannot authorize a job or another downloader.
    fn message(&self, time: i64, scope: &str, body: &[u8]) -> Vec<u8> {
        let mut bytes = format!("streamarr-v1\n{}\n{time}\n{scope}\n", self.service).into_bytes();
        bytes.extend_from_slice(body);
        bytes
    }

    pub(crate) fn sign_webhook(&self, body: &[u8]) -> (&'static str, String) {
        let time = Utc::now().timestamp();
        let tag = hmac::sign(&self.key, &self.message(time, "webhook", body));
        (HEADER, format!("{time}.{}", URL_SAFE_NO_PAD.encode(tag)))
    }
}

async fn authenticate(
    State(auth): State<ServiceAuth>,
    request: Request,
    next: Next,
) -> Result<Response, StatusCode> {
    let (parts, body) = request.into_parts();
    let mut values = parts.headers.get_all(HEADER).iter();
    let (timestamp, signature) = values
        .next()
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.split_once('.'))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let timestamp = timestamp
        .parse::<i64>()
        .map_err(|_| StatusCode::UNAUTHORIZED)?;
    if values.next().is_some()
        || Utc::now().timestamp().abs_diff(timestamp) > MAX_AGE_SECONDS
        || signature.len() != 43
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let signature = URL_SAFE_NO_PAD
        .decode(signature)
        .map_err(|_| StatusCode::UNAUTHORIZED)?;
    let bytes = to_bytes(body, MAX_BODY_BYTES)
        .await
        .map_err(|_| StatusCode::PAYLOAD_TOO_LARGE)?;
    let target = parts.uri.path_and_query().ok_or(StatusCode::UNAUTHORIZED)?;
    let scope = format!("api\n{}\n{target}", parts.method);
    hmac::verify(
        &auth.key,
        &auth.message(timestamp, &scope, &bytes),
        &signature,
    )
    .map_err(|_| StatusCode::UNAUTHORIZED)?;
    Ok(next
        .run(Request::from_parts(parts, Body::from(bytes)))
        .await)
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::routing::post;
    use tower::ServiceExt;

    #[test]
    fn refuses_an_empty_configuration() {
        assert!(ServiceAuth::new("usenet", " ").is_err());
    }

    #[tokio::test]
    async fn only_the_named_service_can_process_a_fresh_signed_request() {
        let auth = ServiceAuth::new("usenet", "fixture").unwrap();
        let other = ServiceAuth::new("torrent", "fixture").unwrap();
        let router = auth.protect(Router::new().route(
            "/api/jobs",
            post(|body: String| async move {
                assert_eq!(body, "{}");
                StatusCode::CREATED
            }),
        ));
        let now = Utc::now().timestamp();
        let sign = |a: &ServiceAuth, time: i64, scope: &str, body: &[u8]| {
            let tag = hmac::sign(&a.key, &a.message(time, scope, body));
            format!("{time}.{}", URL_SAFE_NO_PAD.encode(tag))
        };
        let scope = "api\nPOST\n/api/jobs";
        for (signature, expected) in [
            (None, 401),
            (Some(auth.sign_webhook(b"{}").1), 401),
            (Some(sign(&other, now, scope, b"{}")), 401),
            (Some(sign(&auth, now - 301, scope, b"{}")), 401),
            (Some(sign(&auth, now + 600, scope, b"{}")), 401),
            (Some(sign(&auth, now, "api\nGET\n/api/jobs", b"{}")), 401),
            (
                Some(sign(&auth, now, "api\nPOST\n/api/jobs?q=1", b"{}")),
                401,
            ),
            (Some(sign(&auth, now, scope, b"[]")), 401),
            (Some(sign(&auth, now, scope, b"{}")), 201),
        ] {
            let mut request = Request::post("/api/jobs");
            if let Some(value) = signature {
                request = request.header(HEADER, value);
            }
            let response = router
                .clone()
                .oneshot(request.body(Body::from("{}")).unwrap())
                .await
                .unwrap();
            assert_eq!(response.status().as_u16(), expected);
        }
    }
}
