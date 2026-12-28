//! Full search → signed service → isolated extractor → stream → SQLite test.
//! Substitute only the actual HTTP I/O. Run via tests/transfer.sh.

use super::*;
use std::fs;
use std::path::PathBuf;
use tokio::process::Command;

fn input(name: &str) -> Vec<u8> {
    let path = PathBuf::from(std::env::var_os("STREAMARR_FIXTURE_DIR").unwrap());
    fs::read(path.join(name)).unwrap()
}

pub(crate) fn extractor() -> Command {
    let mut command = Command::new(std::env::var_os("STREAMARR_TEST_PYTHON").unwrap());
    command.args([
        "-I",
        "-B",
        concat!(env!("CARGO_MANIFEST_DIR"), "/extract.py"),
    ]);
    command
}

pub(crate) fn response(req: reqwest::Request) -> reqwest::Response {
    let address = req.url();
    let (body, mime) = match address.path() {
        "/youtubei/v1/search" => (input("search.json"), "application/json"),
        "/watch" => (input("watch.html"), "text/html"),
        "/youtubei/v1/player" => (input("player.json"), "application/json"),
        "/videoplayback" => {
            assert_eq!(address.host_str(), Some("fixture.googlevideo.com"));
            match address.query() {
                Some("audio") => (input("recording.m4a"), "audio/mp4"),
                Some("video") => (input("trailer.mp4"), "video/mp4"),
                _ => panic!("unexpected source"),
            }
        }
        _ => (b"{}".to_vec(), "application/json"),
    };
    axum::http::Response::builder()
        .header("Content-Type", mime)
        .header("Content-Length", body.len())
        .body(body)
        .unwrap()
        .into()
}

#[tokio::test]
#[ignore = "tests/transfer.sh supplies a pinned Python and generated fixtures"]
async fn offline_pipeline() {
    let dir = tempfile::tempdir().unwrap();
    let (s, router) = setup(dir.path()).await;
    let runner = tokio::spawn(worker::dispatch(s.clone()));
    let results = call(
        &router,
        "POST",
        "/api/search",
        json!({"query":"Lab Calibration"}),
        StatusCode::OK,
    )
    .await;
    assert_eq!(results["items"][0]["source_id"], "USERFIX1234");
    for (kind, name) in [
        ("audio", "recording.m4a"),
        ("trailer", "trailer.mp4"),
        ("changed", "recording.m4a"),
    ] {
        let id = Uuid::new_v4();
        let kind_id = if kind == "changed" { "audio" } else { kind };
        let source = json!({"kind":kind_id,"source_id":"USERFIX1234"});
        let inspected = call(
            &router,
            "POST",
            "/api/inspect",
            source.clone(),
            StatusCode::OK,
        )
        .await;
        assert_eq!(inspected["metadata"]["duration_ms"], 12000);
        let fingerprint = if kind == "changed" {
            json!("1".repeat(64))
        } else {
            inspected["fingerprint"].clone()
        };
        let body = json!({"job_id":id, "priority":10,"selection":{"source":source,"fingerprint":fingerprint}});
        call(&router, "POST", "/api/jobs", body, StatusCode::OK).await;
        let row = tokio::time::timeout(std::time::Duration::from_secs(30), async {
            loop {
                let ready = jobs::next_receipt(&database::lock(&s.db).unwrap()).unwrap();
                if let Some(row) = ready {
                    break row;
                }
                tokio::time::sleep(std::time::Duration::from_millis(40)).await;
            }
        })
        .await
        .expect("transfer did not finish");
        assert_eq!(row.id, id);
        let path = dir.path().join(id.to_string()).join(name);
        if kind == "changed" {
            assert!(!path.exists());
            assert_eq!(row.status, "failed");
        } else {
            assert_eq!(row.status, "completed", "{:?}", row.error);
            assert_eq!(input(name), fs::read(path).unwrap());
            assert_eq!(row.downloaded_bytes, row.total_bytes);
        }
        jobs::ack(&database::lock(&s.db).unwrap(), id).unwrap();
    }
    runner.abort();
}
