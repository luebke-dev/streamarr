use crate::media::gpu::{discover, Gpu};
use std::time::{Duration, Instant};
use tokio::sync::Mutex;

// Cache across viewers, including unavailable readings. Never attribute a
// different card's utilization to a session on a multi-GPU host.
fn gpu_percent(output: &str) -> Option<u8> {
    output.trim().parse::<u8>().ok().filter(|v| *v <= 100)
}

#[derive(Clone, serde::Serialize)]
pub(super) struct GpuSample {
    #[serde(skip)]
    render: Option<String>,
    id: String,
    name: String,
    busy: Option<u8>,
    used: Option<u64>,
    total: Option<u64>,
}

fn parse_gpu_samples(text: &str, devices: &[Gpu]) -> Vec<GpuSample> {
    text.lines()
        .filter_map(|line| {
            let (uuid, stats) = line.split_once(',')?;
            // NVML can expose metrics for GPUs that Docker did not grant to this runner.
            let card = devices
                .iter()
                .find(|d| d.nvidia_uuid.as_deref() == Some(uuid.trim()))?;
            let mut fields = stats.rsplitn(4, ',').map(str::trim);
            let bytes = |s: &str| s.parse::<u64>().ok()?.checked_mul(1024 * 1024);
            let total = bytes(fields.next()?);
            let used = bytes(fields.next()?);
            let busy = gpu_percent(fields.next()?);
            let name = fields.next()?.to_owned();
            Some(GpuSample {
                render: card.render.clone(),
                id: card.id.clone(),
                name,
                busy,
                used,
                total,
            })
        })
        .collect()
}

fn drm_samples(root: &std::path::Path, devices: &[Gpu]) -> Vec<GpuSample> {
    devices
        .iter()
        .filter(|d| d.vendor != "NVIDIA")
        .filter_map(|g| {
            let path = root
                .join("sys/class/drm")
                .join(std::path::Path::new(g.render.as_deref()?).file_name()?)
                .join("device");
            let read = |key| std::fs::read_to_string(path.join(key)).unwrap_or_default();
            Some(GpuSample {
                render: g.render.clone(),
                id: g.id.clone(),
                name: g.name.clone(),
                busy: gpu_percent(&read("gpu_busy_percent")),
                used: read("mem_info_vram_used").trim().parse().ok(),
                total: read("mem_info_vram_total").trim().parse().ok(),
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
    let (cards, mut value) = tokio::task::spawn_blocking(|| {
        let root = std::path::Path::new("/");
        let cards = discover(root);
        let samples = drm_samples(root, &cards);
        (cards, samples)
    })
    .await
    .unwrap_or_default();
    if cards.iter().any(|d| d.nvidia_uuid.is_some()) {
        let samples = tokio::time::timeout(
            Duration::from_millis(800),
            tokio::process::Command::new("nvidia-smi")
                .args([
                    "--query-gpu=uuid,name,utilization.gpu,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ])
                .kill_on_drop(true)
                .output(),
        )
        .await
        .ok()
        .and_then(Result::ok)
        .filter(|r| r.status.success())
        .map(|r| parse_gpu_samples(&String::from_utf8_lossy(&r.stdout), &cards))
        .unwrap_or_default();
        value.extend(samples);
        // A missing NVML reading is not a measurement of 0% or a removed GPU.
        for card in cards.iter().filter(|c| c.nvidia_uuid.is_some()) {
            if !value.iter().any(|sample| sample.id == card.id) {
                value.push(GpuSample {
                    render: card.render.clone(),
                    id: card.id.clone(),
                    name: card.name.clone(),
                    busy: None,
                    used: None,
                    total: card.memory.and_then(|mib| mib.checked_mul(1_048_576)),
                });
            }
        }
    }
    *cache = Some((Instant::now(), value.clone()));
    value
}

fn load_for_render_node(samples: &[GpuSample], render: &str) -> Option<u8> {
    samples
        .iter()
        .find(|s| s.render.as_deref() == Some(render))?
        .busy
}

pub(super) async fn server_gpu_percent(render: &str) -> Option<u8> {
    if render == "software" {
        return None;
    }
    load_for_render_node(&gpu_samples().await, render)
}

#[test]
fn gpu_memory_and_load_are_separate_for_each_card() {
    let card = |id: &str, render: &str| {
        let mut gpu = Gpu::new("NVIDIA", id, "Card".into());
        gpu.nvidia_uuid = Some(id.into());
        gpu.render = Some(render.into());
        gpu
    };
    let allowed = [
        card("GPU-b", "/dev/dri/renderD129"),
        card("GPU-a", "/dev/dri/renderD128"),
    ];
    let rows = parse_gpu_samples(
        "GPU-other, Card, 100, 1, 2\nGPU-a, Card, 74, 512, 2048\nGPU-b, Card, N/A, 0, 4096\n",
        &allowed,
    );
    assert_eq!(load_for_render_node(&rows, "/dev/dri/renderD128"), Some(74));
    assert_eq!(load_for_render_node(&rows, "/dev/dri/renderD129"), None);
    assert_eq!(load_for_render_node(&rows, "/dev/dri/renderD130"), None);
    assert_eq!(load_for_render_node(&rows, "software"), None);
    let response = serde_json::to_string(&rows).unwrap();
    assert!(!response.contains("renderD") && !response.contains("GPU-"));
    assert_eq!(rows.len(), 2);
    assert_eq!(rows[0].id, allowed[1].id);
    assert_eq!(rows[1].id, allowed[0].id);
    assert_ne!(rows[0].id, rows[1].id);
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
