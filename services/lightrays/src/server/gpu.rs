use std::time::{Duration, Instant};
use tokio::sync::Mutex;

// Cache across viewers, including unavailable readings. Never attribute a
// different card's utilization to a session on a multi-GPU host.
fn gpu_percent(output: &str) -> Option<u8> {
    output.trim().parse::<u8>().ok().filter(|v| *v <= 100)
}

#[derive(Clone, serde::Serialize)]
pub(super) struct GpuSample {
    name: String,
    busy: Option<u8>,
    used: Option<u64>,
    total: Option<u64>,
}

fn parse_gpu_samples(text: &str) -> Vec<GpuSample> {
    text.lines()
        .filter_map(|line| {
            let mut fields = line.rsplitn(4, ',').map(str::trim);
            let bytes = |s: &str| s.parse::<u64>().ok()?.checked_mul(1024 * 1024);
            let total = bytes(fields.next()?);
            let used = bytes(fields.next()?);
            let busy = gpu_percent(fields.next()?);
            let name = fields.next()?.to_owned();
            Some(GpuSample {
                name,
                busy,
                used,
                total,
            })
        })
        .collect()
}

pub(super) async fn gpu_samples() -> Vec<GpuSample> {
    static CACHE: Mutex<Option<(Instant, Vec<GpuSample>)>> = Mutex::const_new(None);
    let mut cache = CACHE.lock().await;
    if let Some((at, value)) = cache.as_ref() {
        if at.elapsed() < Duration::from_secs(4) {
            return value.clone();
        }
    }
    let value = tokio::time::timeout(
        Duration::from_millis(800),
        tokio::process::Command::new("nvidia-smi")
            .args([
                "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ])
            .kill_on_drop(true)
            .output(),
    )
    .await
    .ok()
    .and_then(Result::ok)
    .filter(|r| r.status.success())
    .map(|r| parse_gpu_samples(&String::from_utf8_lossy(&r.stdout)))
    .unwrap_or_default();
    *cache = Some((Instant::now(), value.clone()));
    value
}

pub(super) async fn server_gpu_percent() -> Option<u8> {
    match gpu_samples().await.as_slice() {
        [gpu] => gpu.busy,
        _ => None,
    }
}

#[test]
fn gpu_memory_and_load_are_separate_for_each_card() {
    let rows = parse_gpu_samples("Card A, 74, 512, 2048\nCard B, N/A, 0, 4096\n");
    assert_eq!(rows.len(), 2);
    assert_eq!(rows[0].busy, Some(74));
    assert_eq!(rows[0].used, Some(512 * 1024 * 1024));
    assert_eq!(rows[1].busy, None);
    assert_eq!(rows[1].total, Some(4096 * 1024 * 1024));
}

#[test]
fn gpu_readings_require_a_single_valid_device() {
    assert_eq!(gpu_percent(" 98\n"), Some(98));
    assert_eq!(gpu_percent("N/A"), None);
    assert_eq!(gpu_percent("101"), None);
    assert_eq!(gpu_percent("13\n99\n"), None);
}
