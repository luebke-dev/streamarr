//! Device authority lives on the runner. Never accept device paths from the API.
use super::executor::{Executor, Work};
use futures::{
    future::{BoxFuture, Shared},
    FutureExt, StreamExt,
};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::Path;
use std::sync::{Arc, OnceLock};
use std::time::Duration;

#[derive(Clone, Debug, Serialize)]
pub(crate) struct Gpu {
    pub id: String,
    pub aliases: Vec<String>,
    pub name: String,
    pub vendor: &'static str,
    pub roles: Vec<&'static str>,
    pub encoders: Vec<&'static str>,
    pub decode: BTreeMap<&'static str, bool>,
    pub tested: Option<u64>,
    pub probing: bool,
    pub memory: Option<u64>,
    pub encoder: Option<&'static str>,
    #[serde(skip)]
    pub render: Option<String>,
    #[serde(skip)]
    pub nvidia: Option<String>,
    #[serde(skip)]
    pub nvidia_uuid: Option<String>,
    #[serde(skip)]
    use_vaapi: bool,
}

impl Gpu {
    pub(crate) fn new(vendor: &'static str, key: &str, name: String) -> Self {
        // Match the IDs in existing setup selections, even if renderD numbers change.
        let id = format!("{:x}", Sha256::digest(format!("{vendor}/{key}")));
        Self {
            id: id[..16].to_owned(),
            aliases: Vec::new(),
            name,
            vendor,
            roles: vec![],
            encoders: vec![],
            decode: Default::default(),
            tested: None,
            probing: false,
            memory: None,
            encoder: None,
            render: None,
            nvidia: None,
            nvidia_uuid: None,
            use_vaapi: false,
        }
    }

    pub fn engine(&self) -> &'static str {
        match self.vendor {
            "NVIDIA" => "nvenc",
            "Intel" if !self.use_vaapi => "qsv",
            _ => "vaapi",
        }
    }
}

fn read(p: impl AsRef<Path>) -> String {
    fs::read_to_string(p)
        .unwrap_or_default()
        .trim()
        .chars()
        .take(512)
        .collect()
}

fn number(name: &str, prefix: &str) -> bool {
    name.strip_prefix(prefix)
        .is_some_and(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()))
}

fn accessible(path: &Path) -> bool {
    // sysfs alone includes unassigned GPUs on most container hosts.
    fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open(path)
        .is_ok()
}

// Use the distribution's PCI names rather than shipping a list of cards.
fn pci_model(vendor: &str, product: &str) -> Option<String> {
    static IDS: OnceLock<String> = OnceLock::new();
    let ids = IDS.get_or_init(|| {
        ["/usr/share/misc/pci.ids", "/usr/share/hwdata/pci.ids"]
            .iter()
            .find_map(|p| fs::read_to_string(p).ok())
            .unwrap_or_default()
    });
    let manufacturer = vendor.strip_prefix("0x")?;
    let device = product.strip_prefix("0x")?;
    if manufacturer.len() != 4 || device.len() != 4 {
        return None;
    }
    ids.split_once(&format!("\n{manufacturer}  "))?
        .1
        .lines()
        .skip(1)
        .take_while(|line| line.starts_with(['\t', '#']) || line.is_empty())
        .find_map(|line| line.strip_prefix(&format!("\t{device}  ")))
        .map(|name| name.trim().chars().take(105).collect())
}

fn vendor(device: &Path) -> Option<&'static str> {
    match read(device.join("vendor")).as_str() {
        "0x8086" => Some("Intel"),
        "0x1002" => Some("AMD"),
        "0x10de" => Some("NVIDIA"),
        _ => None,
    }
}

/// Sysfs identifies the physical card even when Docker renumbers NVIDIA devices.
pub(crate) fn render_device(node: &str) -> Option<(&'static str, String)> {
    let name = node.strip_prefix("/dev/dri/")?;
    if !number(name, "renderD") {
        return None;
    }
    let path = Path::new("/sys/class/drm")
        .join(name)
        .join("device")
        .canonicalize()
        .ok()?;
    Some((vendor(&path)?, path.file_name()?.to_str()?.to_owned()))
}

pub(crate) fn discover(root: &Path) -> Vec<Gpu> {
    let mut devices: BTreeMap<String, Gpu> = BTreeMap::new();
    for dir in fs::read_dir(root.join("proc/driver/nvidia/gpus"))
        .into_iter()
        .flatten()
        .flatten()
    {
        let info = fs::read_to_string(dir.path().join("information")).unwrap_or_default();
        let field = |key| {
            info.lines()
                .filter_map(|line| line.split_once(':'))
                .find_map(|(k, v)| (k.trim() == key).then(|| v.trim().to_owned()))
        };
        let Some(minor) = field("Device Minor").filter(|s| number(s, "")) else {
            continue;
        };
        if !accessible(&root.join(format!("dev/nvidia{minor}"))) {
            continue;
        }
        let key = dir.file_name().to_string_lossy().to_string();
        let mut card = Gpu::new(
            "NVIDIA",
            &key,
            field("Model").unwrap_or_else(|| "NVIDIA".into()),
        );
        card.nvidia = Some(minor);
        card.nvidia_uuid = field("GPU UUID").filter(|s| s.starts_with("GPU-"));
        devices.insert(key, card);
    }
    // Some toolkit configurations expose device nodes without a driver procfs.
    for node in fs::read_dir(root.join("dev"))
        .into_iter()
        .flatten()
        .flatten()
    {
        let name = node.file_name().to_string_lossy().to_string();
        if !number(&name, "nvidia") || !accessible(&node.path()) {
            continue;
        }
        let minor = &name[6..];
        if devices.values().any(|g| g.nvidia.as_deref() == Some(minor)) {
            continue;
        }
        let mut gpu = Gpu::new("NVIDIA", &name, format!("NVIDIA {minor}"));
        gpu.nvidia = Some(minor.to_owned());
        devices.insert(name, gpu);
    }
    for node in fs::read_dir(root.join("dev/dri"))
        .into_iter()
        .flatten()
        .flatten()
    {
        let name = node.file_name().to_string_lossy().to_string();
        if !number(&name, "renderD") || !accessible(&node.path()) {
            continue;
        }
        let dev = root.join(format!("sys/class/drm/{name}/device"));
        let Some(vendor) = vendor(&dev) else { continue };
        let key = dev
            .canonicalize()
            .ok()
            .and_then(|p| p.file_name().map(|s| s.to_string_lossy().to_string()))
            .filter(|s| s != "device")
            .unwrap_or_else(|| name.clone());
        let mut product = read(dev.join("product_name"));
        if product.is_empty() {
            product = pci_model(&read(dev.join("vendor")), &read(dev.join("device")))
                .map(|product| format!("{vendor} {product}"))
                .unwrap_or_else(|| format!("{vendor} ({name})"));
        }
        let entry = devices
            .entry(key.clone())
            .or_insert_with(|| Gpu::new(vendor, &key, product));
        entry.render = Some(format!("/dev/dri/{name}"));
        entry.memory = read(dev.join("mem_info_vram_total"))
            .parse::<u64>()
            .ok()
            .map(|n| n / 1_048_576);
    }
    for card in devices.values_mut() {
        // Old Streamarr instances stored device paths or NVIDIA minors. The
        // authenticated control plane maps them to a PCI-stable ID on upgrade.
        let alias =
            |key: &str| format!("{:x}", Sha256::digest(format!("legacy/{key}")))[..16].to_owned();
        if let Some(node) = card.render.as_ref() {
            card.aliases.extend([
                alias(node),
                alias(&format!("vaapi:{node}")),
                alias(&format!("qsv:{node}")),
            ]);
        }
        if let Some(minor) = card.nvidia.as_ref() {
            card.aliases.push(alias(&format!("nvidia:{minor}")));
        }
        if card.render.is_some() && (card.vendor != "NVIDIA" || card.nvidia.is_some()) {
            card.roles.push("gaming");
        }
        if card.nvidia.is_some() {
            card.roles.push("ai");
        }
    }
    devices.into_values().collect()
}

pub(super) type Pending = Shared<BoxFuture<'static, Arc<Encoding>>>;

#[derive(Default)]
pub(super) struct Probes {
    // A changed device path needs a fresh test. The tests run once for each
    // grant, with concurrent callers sharing the same in-flight operation.
    checked: parking_lot::Mutex<BTreeMap<String, Pending>>,
}

#[derive(Default)]
pub(super) struct Encoding {
    retry_at: Option<std::time::Instant>,
    vaapi: bool,
    codecs: Vec<&'static str>,
    decode: BTreeMap<&'static str, bool>,
    tested: Option<u64>,
    memory: Option<u64>,
}

const CODECS: [&str; 4] = ["h264", "hevc", "av1", "vp9"];

impl Encoding {
    fn parse(results: &[u8]) -> Self {
        let mut result = Self::default();
        for line in String::from_utf8_lossy(results).lines() {
            let mut fields = line.split_whitespace();
            let kind = fields.next();
            let Some(name) = fields.next() else { continue };
            let Some(codec) = CODECS.into_iter().find(|c| *c == name) else {
                continue;
            };
            match (kind, fields.next()) {
                (Some("encode"), Some(engine @ ("vaapi" | "nvenc" | "qsv"))) => {
                    result.vaapi = engine == "vaapi";
                    result.codecs.push(codec);
                }
                (Some("decode"), Some(status @ ("yes" | "no"))) => {
                    result.decode.insert(codec, status == "yes");
                }
                _ => (),
            }
        }
        result
    }
}

impl Gpu {
    // All probes use the ordinary recipes, serialized as length-prefixed
    // arguments. Codecs that cannot be encoded still get a CPU test frame.
    pub(super) fn select_engine(&mut self, engine: &str) -> bool {
        self.use_vaapi = self.vendor == "Intel" && engine == "vaapi";
        self.engine() == engine
    }

    pub(super) fn probe_arguments(&self, compiled: &HashSet<String>) -> Vec<String> {
        let mut args = vec![];
        let mut add =
            |step: &str, codec: &str, engine: &str, recipe: Result<Vec<String>, &'static str>| {
                if let Ok(cmd) = recipe {
                    args.extend([
                        step.into(),
                        codec.into(),
                        engine.into(),
                        cmd.len().to_string(),
                    ]);
                    args.extend(cmd);
                }
            };
        for codec in CODECS {
            if codec != "vp9" {
                for fallback in [false, true] {
                    if fallback && self.vendor != "Intel" {
                        break;
                    }
                    let mut card = self.clone();
                    card.use_vaapi = fallback;
                    let engine = card.engine();
                    if compiled.contains(&format!("{codec}_{engine}")) {
                        add(
                            "encode",
                            codec,
                            engine,
                            super::recipe::encoder_probe(Some(&card), codec),
                        );
                    }
                }
            }
            add(
                "encode",
                codec,
                "cpu",
                super::recipe::encoder_probe(None, codec),
            );
            add(
                "decode",
                codec,
                self.engine(),
                super::recipe::decoder_probe(self, codec),
            );
        }
        args
    }

    async fn test_encoding(&self, work: Work, executor: &Arc<Executor>) -> Encoding {
        let Ok(results) = executor.capture(work).await else {
            return Encoding::default();
        };
        let mut result = Encoding::parse(&results);
        if let Some(id) = self.nvidia_id() {
            if let Ok(Ok(out)) = tokio::time::timeout(
                Duration::from_secs(1),
                tokio::process::Command::new("nvidia-smi")
                    .kill_on_drop(true)
                    .args([
                        "--id",
                        id,
                        "--query-gpu=memory.total",
                        "--format=csv,noheader,nounits",
                    ])
                    .output(),
            )
            .await
            {
                result.memory = String::from_utf8_lossy(&out.stdout).trim().parse().ok();
            }
        }
        result.tested = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .ok()
            .map(|d| d.as_secs());
        result
    }
}

impl Probes {
    fn key(card: &Gpu) -> String {
        format!("{}:{:?}:{:?}", card.id, card.render, card.nvidia_id())
    }

    pub(super) fn start(card: Gpu, compiled: &HashSet<String>, executor: Arc<Executor>) -> Pending {
        let work = Work::new(
            super::executor::Plan::Codecs {
                compiled: compiled.clone(),
            },
            None,
            Some(card.clone()),
            None,
        );
        // A slow driver must not make the entire host unavailable. Spawn once
        // per grant and finish checking even when the caller has disconnected.
        static SLOTS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(2);
        let task = tokio::spawn(async move {
            let Ok(_slot) = SLOTS.acquire().await else {
                return Encoding::default();
            };
            let Ok(work) = work else {
                return Encoding::default();
            };
            card.test_encoding(work, &executor).await
        });
        async move {
            let mut result = task.await.unwrap_or_default();
            if result.tested.is_none() {
                result.retry_at = Some(std::time::Instant::now() + Duration::from_secs(30));
            }
            Arc::new(result)
        }
        .boxed()
        .shared()
    }

    pub(super) async fn populate(&self, cards: &mut [Gpu], start: impl Fn(Gpu) -> Pending + Sync) {
        self.checked.lock().retain(|id, pending| {
            cards.iter().any(|g| Self::key(g) == *id)
                && pending
                    .peek()
                    .and_then(|e| e.retry_at)
                    .is_none_or(|t| t > std::time::Instant::now())
        });
        // The API health check has a two-second budget for the complete host.
        // Return the detected device immediately after this shared deadline
        // and advertise codecs only once the real encoder checks have passed.
        let deadline = tokio::time::Instant::now() + Duration::from_millis(850);
        let start = &start;
        futures::stream::iter(cards.iter_mut())
            .for_each_concurrent(None, |card| async move {
                if card.vendor == "NVIDIA" && card.nvidia.is_none() {
                    return;
                }
                let task = self
                    .checked
                    .lock()
                    .entry(Self::key(card))
                    .or_insert_with(|| start(card.clone()))
                    .clone();
                let Ok(support) = tokio::time::timeout_at(deadline, task).await else {
                    card.probing = true;
                    return;
                };
                card.probing = false;
                card.decode.clone_from(&support.decode);
                card.tested = support.tested;
                card.memory = support.memory.or(card.memory);
                if !support.codecs.is_empty() {
                    card.use_vaapi = support.vaapi;
                    card.encoder = Some(card.engine());
                    card.encoders.clone_from(&support.codecs);
                    card.roles.push("video");
                }
            })
            .await;
    }
}

pub(crate) fn choose<'a>(
    gpus: &'a [Gpu],
    selection: &str,
    role: &str,
    codec: Option<&str>,
) -> Result<Option<&'a Gpu>, &'static str> {
    if matches!(selection, "cpu" | "software") {
        return Ok(None);
    }
    let compatible =
        |gpu: &&Gpu| gpu.roles.contains(&role) && codec.is_none_or(|c| gpu.encoders.contains(&c));
    if selection == "auto" {
        return Ok(gpus.iter().find(compatible));
    }
    gpus.iter()
        .filter(compatible)
        .find(|card| {
            selection.strip_prefix("gpu:").unwrap_or(selection) == card.id
                || selection
                    .strip_prefix("nvidia:")
                    .is_some_and(|minor| card.nvidia.as_deref() == Some(minor))
                || selection
                    .strip_prefix("vaapi:")
                    .or_else(|| selection.strip_prefix("qsv:"))
                    .is_some_and(|node| card.render.as_deref() == Some(node))
        })
        .map(Some)
        .ok_or("Selected GPU is unavailable or incompatible")
}

/// Resolve an opaque host-local GPU ID once for both the compositor and game.
/// A missing pinned device must not silently select a different user's GPU.
pub(crate) fn game_device(request: &str, cards: &[Gpu]) -> Result<Option<Gpu>, &'static str> {
    let choice = request.strip_prefix("gpu:").unwrap_or(request);
    if choice == "auto" {
        return Ok(cards
            .iter()
            .filter(|g| g.roles.contains(&"gaming"))
            .min_by_key(|g| (g.nvidia.is_none(), g.vendor == "Intel"))
            .cloned());
    }
    if choice.starts_with("/dev/dri/renderD") {
        return cards
            .iter()
            .find(|g| g.render.as_deref() == Some(choice))
            .cloned()
            .map(Some)
            .ok_or("Unavailable render device");
    }
    if !matches!(choice, "software" | "cpu")
        && (choice.len() != 16 || !choice.bytes().all(|v| v.is_ascii_hexdigit()))
    {
        return Err("Invalid graphics device");
    }
    choose(cards, choice, "gaming", None).map(|card| card.cloned())
}

impl Gpu {
    pub fn nvidia_id(&self) -> Option<&str> {
        self.nvidia_uuid.as_deref().or(self.nvidia.as_deref())
    }
    pub fn request(&self) -> Option<bollard::models::DeviceRequest> {
        Some(bollard::models::DeviceRequest {
            driver: Some("nvidia".into()),
            device_ids: Some(vec![self.nvidia_id()?.to_string()]),
            capabilities: Some(vec![vec!["gpu".into()]]),
            ..Default::default()
        })
    }
}

pub(super) async fn encoder_busy(card: &Gpu, active: usize) -> bool {
    let Some(id) = card.nvidia_id() else {
        return false;
    };
    let sample = tokio::time::timeout(
        std::time::Duration::from_millis(300),
        tokio::process::Command::new("nvidia-smi")
            .kill_on_drop(true)
            .args([
                "-i",
                id,
                "--query-gpu=utilization.encoder",
                "--format=csv,noheader,nounits",
            ])
            .output(),
    )
    .await;
    if let Ok(Ok(out)) = sample {
        if let Ok(load) = String::from_utf8_lossy(&out.stdout).trim().parse::<u8>() {
            return load >= 80;
        }
    }
    active >= 2
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn transient_worker_failures_can_be_retested() {
        let probes = Probes::default();
        let mut cards = [Gpu::new("AMD", "first", "GPU".into())];
        probes
            .populate(&mut cards, |_| {
                futures::future::ready(Arc::new(Encoding {
                    retry_at: Some(std::time::Instant::now()),
                    ..Default::default()
                }))
                .boxed()
                .shared()
            })
            .await;
        probes
            .populate(&mut cards, |_| {
                futures::future::ready(Arc::new(Encoding {
                    tested: Some(12),
                    ..Default::default()
                }))
                .boxed()
                .shared()
            })
            .await;
        assert_eq!(cards[0].tested, Some(12));
        probes.populate(&mut cards, |_| unreachable!()).await;
    }

    #[tokio::test]
    async fn a_delayed_driver_does_not_hide_the_host_or_other_cards() {
        let probes = Probes::default();
        let mut cards = [
            Gpu::new("AMD", "first", "GPU".into()),
            Gpu::new("Intel", "next", "iGPU".into()),
        ];
        let (ready, pending) = tokio::sync::oneshot::channel::<Arc<Encoding>>();
        let mut first = Encoding::default();
        first.codecs.push("h264");
        let later = Arc::new(first);
        {
            let mut queue = probes.checked.lock();
            queue.insert(
                Probes::key(&cards[0]),
                async move { pending.await.unwrap() }.boxed().shared(),
            );
            queue.insert(
                Probes::key(&cards[1]),
                futures::future::ready(later.clone()).boxed().shared(),
            );
        }
        tokio::time::timeout(
            Duration::from_secs(2),
            probes.populate(&mut cards, |_| unreachable!()),
        )
        .await
        .unwrap();
        assert!(cards[0].roles.is_empty() && cards[0].probing);
        assert_eq!(cards[1].encoders, ["h264"]);
        assert!(ready.send(later).is_ok());
        probes.populate(&mut cards[..1], |_| unreachable!()).await;
        assert!(!cards[0].probing);
        assert_eq!(cards[0].encoders, ["h264"]);
        assert_eq!(probes.checked.lock().len(), 1);
    }

    #[test]
    fn one_nvidia_card_is_not_counted_twice_or_lost_when_render_nodes_change() {
        use std::os::unix::fs::symlink;
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let pci = "0000:03:00.0";
        let info = root.join(format!("proc/driver/nvidia/gpus/{pci}"));
        let hardware = root.join(format!("sys/devices/{pci}"));
        for dir in [root.join("dev/dri"), info.clone(), hardware.clone()] {
            fs::create_dir_all(dir).unwrap();
        }
        fs::write(
            info.join("information"),
            "Model: Card\nDevice Minor: 2\nGPU UUID: GPU-test\n",
        )
        .unwrap();
        fs::write(hardware.join("vendor"), "0x10de").unwrap();
        // Merely advertising a device in procfs should not make it selectable.
        assert!(discover(&root).is_empty());
        fs::write(root.join("dev/nvidia2"), "").unwrap();
        let id = Gpu::new("NVIDIA", pci, "Card".into()).id;
        for n in [128, 131] {
            let path = root.join(format!("dev/dri/renderD{n}"));
            let sys = root.join(format!("sys/class/drm/renderD{n}"));
            fs::write(&path, "").unwrap();
            fs::create_dir_all(&sys).unwrap();
            symlink(&hardware, sys.join("device")).unwrap();
            let cards = discover(&root);
            assert_eq!(cards.len(), 1);
            let chosen = game_device(&format!("gpu:{id}"), &cards).unwrap().unwrap();
            assert_eq!(
                chosen.render.as_ref().unwrap(),
                &format!("/dev/dri/renderD{n}")
            );
            assert_eq!(chosen.nvidia_id(), Some("GPU-test"));
            assert_eq!(
                chosen.request().unwrap().device_ids,
                Some(vec!["GPU-test".to_string()])
            );
            assert!(game_device("software", &cards).unwrap().is_none());
            assert!(game_device("gpu:0000000000000000", &cards).is_err());
            fs::remove_file(path).unwrap();
        }
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn only_exposed_physical_devices_can_be_selected() {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        fs::create_dir_all(root.join("dev/dri")).unwrap();
        for (number, vendor) in [
            (128, "0x1002"),
            (129, "0x8086"),
            (130, "0x1af4"),
            (131, "0x10de"),
        ] {
            let device = root.join(format!("sys/class/drm/renderD{number}/device"));
            fs::create_dir_all(&device).unwrap();
            fs::write(device.join("vendor"), vendor).unwrap();
            if number != 129 {
                fs::write(root.join(format!("dev/dri/renderD{number}")), "").unwrap();
            }
        }
        fs::write(root.join("dev/nvidia0"), "").unwrap();
        let mut gpus = discover(&root);
        assert!(gpus.iter().all(|g| g.encoders.is_empty()));
        for gpu in &mut gpus {
            if gpu.vendor == "AMD" {
                gpu.encoders.push("h264");
            } else if gpu.nvidia.is_some() {
                gpu.encoders.push("hevc");
            } else {
                continue;
            }
            gpu.roles.push("video");
        }
        let amd = choose(&gpus, "auto", "video", Some("h264"))
            .unwrap()
            .unwrap();
        assert_eq!(amd.vendor, "AMD");
        assert!(choose(&gpus, &amd.id, "video", Some("av1")).is_err());
        assert!(choose(&gpus, "nvidia:0", "video", Some("hevc"))
            .unwrap()
            .is_some());
        assert!(!gpus.iter().any(|g| g.vendor == "Intel"));
        assert!(!serde_json::to_string(&gpus).unwrap().contains("/dev/"));
        assert!(choose(&gpus, "/dev/dri/renderD128", "gaming", None).is_err());
        fs::remove_dir_all(root).unwrap();
    }
}
