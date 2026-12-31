pub(crate) mod offline;

use super::*;
use axum::{
    body::{to_bytes, Body},
    http::{Request, StatusCode},
    Router,
};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use chrono::Utc;
use ring::hmac;
use serde_json::{json, Value};
use tower::ServiceExt;
use uuid::Uuid;

const SECRET: &str = "non-production fixture secret";

async fn setup(root: &Path) -> (Service, Router) {
    let auth = ServiceAuth::new("ytdlp", SECRET).unwrap();
    let db = Arc::new(Mutex::new(
        database::open(&root.join("fixture.sqlite")).unwrap(),
    ));
    let svc = Service::open(db, root, &auth).await.unwrap();
    let router = api::router(svc.clone());
    (svc, router)
}

async fn call(router: &Router, method: &str, url: &str, input: Value, expect: StatusCode) -> Value {
    let now = Utc::now().timestamp();
    let body = if input.is_null() {
        String::new()
    } else {
        input.to_string()
    };
    let scope = format!("streamarr-v1\nytdlp\n{now}\napi\n{method}\n{url}\n{body}");
    let tag = hmac::sign(
        &hmac::Key::new(hmac::HMAC_SHA256, SECRET.as_bytes()),
        scope.as_bytes(),
    );
    let sign = format!("{now}.{}", URL_SAFE_NO_PAD.encode(tag));
    let req = Request::builder()
        .method(method)
        .uri(url)
        .header("x-streamarr-signature", sign)
        .header("content-type", "application/json")
        .body(Body::from(body))
        .unwrap();
    let res = router.clone().oneshot(req).await.unwrap();
    assert_eq!(res.status(), expect);
    if !expect.is_success() {
        return Value::Null;
    }
    serde_json::from_slice(&to_bytes(res.into_body(), 1024 * 1024).await.unwrap()).unwrap()
}

fn payload(id: Uuid) -> Value {
    json!({"job_id":id,"priority":5,"selection":{"source":{"kind":"trailer","source_id":"USERFIX1234"},"fingerprint":"f".repeat(64)}})
}

#[tokio::test]
async fn private_routes_and_strict_inputs() {
    let root = tempfile::tempdir().unwrap();
    let (_, router) = setup(root.path()).await;
    for url in ["/api/status", "/api/jobs", "/api/wireguard", "/api/control"] {
        let res = router
            .clone()
            .oneshot(Request::get(url).body(Body::empty()).unwrap())
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
    }
    let id = Uuid::new_v4();
    for field in ["url", "target", "cookies", "webhook_url", "path", "args"] {
        let mut v = payload(id);
        v[field] = json!("rejected");
        call(
            &router,
            "POST",
            "/api/jobs",
            v,
            StatusCode::UNPROCESSABLE_ENTITY,
        )
        .await;
    }
    let mut invalid = payload(id);
    invalid["selection"]["source"]["source_id"] = json!("not/an/path");
    call(
        &router,
        "POST",
        "/api/jobs",
        invalid,
        StatusCode::UNPROCESSABLE_ENTITY,
    )
    .await;
    let mut missing = payload(id);
    missing["selection"]["source"]
        .as_object_mut()
        .unwrap()
        .remove("kind");
    call(
        &router,
        "POST",
        "/api/jobs",
        missing,
        StatusCode::UNPROCESSABLE_ENTITY,
    )
    .await;
    let rows = call(&router, "GET", "/api/jobs", Value::Null, StatusCode::OK).await;
    assert_eq!(rows, json!([]));
}

#[tokio::test]
async fn same_receipt_survives_queue_and_restart() {
    let root = tempfile::tempdir().unwrap();
    let id = Uuid::new_v4();
    let path = format!("/api/jobs/{id}");
    {
        let (s, router) = setup(root.path()).await;
        for _ in 0..2 {
            let record = call(&router, "POST", "/api/jobs", payload(id), StatusCode::OK).await;
            assert_eq!(record["id"], id.to_string());
            assert!(record.get("selection").is_none());
        }
        let mut conflict = payload(id);
        conflict["selection"]["fingerprint"] = json!("e".repeat(64));
        call(&router, "POST", "/api/jobs", conflict, StatusCode::CONFLICT).await;
        assert_eq!(s.downloader.queue.len(), 1);
        for (command, state) in [("pause", "paused"), ("resume", "queued")] {
            let job = call(
                &router,
                "POST",
                &format!("{path}/{command}"),
                Value::Null,
                StatusCode::OK,
            )
            .await;
            assert_eq!(job["status"], state);
        }
        let job = call(
            &router,
            "POST",
            &format!("{path}/promote?priority=play_now"),
            Value::Null,
            StatusCode::OK,
        )
        .await;
        assert_eq!(job["priority"], 10);
        let control = call(
            &router,
            "POST",
            "/api/control/pause",
            Value::Null,
            StatusCode::OK,
        )
        .await;
        assert_eq!(control["paused"], true);
        call(
            &router,
            "POST",
            "/api/control/speedlimit",
            json!({"kbps":80}),
            StatusCode::OK,
        )
        .await;
        let slot = s.downloader.queue.next(1, true).unwrap();
        assert_eq!(
            jobs::claim(&s.db.lock().unwrap(), &slot)
                .unwrap()
                .unwrap()
                .id,
            id
        );
    }
    let (s, router) = setup(root.path()).await;
    assert_eq!(s.downloader.queue.len(), 1);
    let status = call(&router, "GET", "/api/status", Value::Null, StatusCode::OK).await;
    assert_eq!(status["paused"], true);
    assert_eq!(status["speed_limit_kbps"], 80);
    assert_eq!(status["counts"]["queued"], 1);
    let job = call(&router, "DELETE", &path, Value::Null, StatusCode::OK).await;
    assert_eq!(job["status"], "cancelled");
    assert_eq!(s.downloader.queue.len(), 0);
    call(
        &router,
        "POST",
        &format!("{path}/resume"),
        Value::Null,
        StatusCode::CONFLICT,
    )
    .await;
}

#[tokio::test]
async fn lost_policy_blocks_inspection_and_transfer() {
    let root = tempfile::tempdir().unwrap();
    let id = Uuid::new_v4();
    {
        let (s, _) = setup(root.path()).await;
        s.db.lock()
            .unwrap()
            .execute("DELETE FROM wireguard_policy", [])
            .unwrap();
    }
    let (s, router) = setup(root.path()).await;
    assert!(!s.downloader.network.acquire().await.ready());
    let v = payload(id);
    call(
        &router,
        "POST",
        "/api/inspect",
        v["selection"]["source"].clone(),
        StatusCode::SERVICE_UNAVAILABLE,
    )
    .await;
    call(&router, "POST", "/api/jobs", v, StatusCode::OK).await;
    let job = jobs::get(&s.db.lock().unwrap(), id).unwrap().unwrap();
    assert!(matches!(
        transfer::acquire(&s, &job).await,
        Err(provider::Failure::Retry(_))
    ));
    assert!(!root.path().join(id.to_string()).exists());
}

#[tokio::test]
async fn restart_only_recovers_a_complete_sealed_file() {
    use ring::digest::{digest, SHA256};
    let root = tempfile::tempdir().unwrap();
    let ids = [Uuid::new_v4(), Uuid::new_v4(), Uuid::new_v4()];
    let bytes = b"fixture";
    {
        let (s, router) = setup(root.path()).await;
        for (i, id) in ids.into_iter().enumerate() {
            call(&router, "POST", "/api/jobs", payload(id), StatusCode::OK).await;
            let db = s.db.lock().unwrap();
            let slot = s.downloader.queue.next(1, true).unwrap();
            assert_eq!(jobs::claim(&db, &slot).unwrap().unwrap().id, id);
            assert!(!jobs::seal(&db, id, &[0; 32]).unwrap());
            jobs::progress(&db, id, 7, 7, 0).unwrap();
            let directory = root.path().join(id.to_string());
            std::fs::create_dir(&directory).unwrap();
            std::fs::write(
                directory.join("trailer.mp4"),
                if i == 1 { b"changed" } else { bytes },
            )
            .unwrap();
            if i != 2 {
                assert!(jobs::seal(&db, id, digest(&SHA256, bytes).as_ref()).unwrap());
            }
        }
    }
    let (s, _) = setup(root.path()).await;
    assert_eq!(s.downloader.queue.len(), 2);
    let db = s.db.lock().unwrap();
    assert_eq!(jobs::next_receipt(&db).unwrap().unwrap().id, ids[0]);
    assert_eq!(jobs::ack(&db, ids[0]).unwrap(), 1);
    assert!(jobs::next_receipt(&db).unwrap().is_none());
    for id in &ids[1..] {
        assert_eq!(jobs::get(&db, *id).unwrap().unwrap().status, "queued");
    }
}
