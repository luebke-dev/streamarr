//! Raw counters for the existing Streamarr metrics sampler. Never send the
//! contents of procfs, device names, network addresses or a machine ID.
use serde::Serialize;
use std::sync::LazyLock;
use uuid::Uuid;

#[derive(Default, Serialize)]
pub(super) struct Counters {
    ticks: Option<u64>,
    idle: Option<u64>,
    ram_total: Option<u64>,
    ram_used: Option<u64>,
    rx: Option<u64>,
    tx: Option<u64>,
    instance: Uuid,
}

fn counters(stat: &str, mem: &str, interfaces: &str) -> Counters {
    // Do not calculate rates across restarts or between different replicas.
    static INSTANCE: LazyLock<Uuid> = LazyLock::new(Uuid::new_v4);
    let mut sample = Counters {
        instance: *INSTANCE,
        ..Counters::default()
    };
    if let Some(line) = stat.lines().next().and_then(|l| l.strip_prefix("cpu ")) {
        // Guest time is already counted in user and nice.
        let fields = line
            .split_whitespace()
            .take(8)
            .map(str::parse::<u64>)
            .collect::<Result<Vec<_>, _>>();
        if let Ok(ticks) = fields {
            if ticks.len() >= 5 {
                sample.ticks = ticks.iter().copied().try_fold(0_u64, u64::checked_add);
                sample.idle = ticks[3].checked_add(ticks[4]);
            }
        }
    }

    let bytes = |key| {
        mem.lines().find_map(|line| {
            line.strip_prefix(key)?
                .split_whitespace()
                .next()?
                .parse::<u64>()
                .ok()?
                .checked_mul(1024)
        })
    };
    sample.ram_total = bytes("MemTotal:");
    sample.ram_used = sample
        .ram_total
        .and_then(|n| n.checked_sub(bytes("MemAvailable:")?));

    // Interfaces belong to this runner's network namespace. The Python API
    // and Coordinator can run in separate containers on the same machine.
    for (name, data) in interfaces.lines().filter_map(|line| line.split_once(':')) {
        if name.trim() == "lo" {
            continue;
        }
        let mut fields = data.split_whitespace();
        let rx = fields.next().and_then(|n| n.parse::<u64>().ok());
        let tx = fields.nth(7).and_then(|n| n.parse::<u64>().ok());
        if let (Some(rx), Some(tx)) = (rx, tx) {
            sample.rx = Some(sample.rx.unwrap_or_default().saturating_add(rx));
            sample.tx = Some(sample.tx.unwrap_or_default().saturating_add(tx));
        }
    }
    sample
}

pub(super) async fn read() -> Option<Counters> {
    tokio::task::spawn_blocking(|| {
        let read = |file: &str| std::fs::read_to_string(file).unwrap_or_default();
        counters(
            &read("/proc/stat"),
            &read("/proc/meminfo"),
            &read("/proc/net/dev"),
        )
    })
    .await
    .ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn skips_loopback_and_guest_ticks_and_keeps_unknown_values_missing() {
        let empty = counters("", "", "");
        assert!(empty.ticks.is_none() && empty.ram_used.is_none() && empty.rx.is_none());
        let data = counters(
            "cpu  5 5 20 60 10 0 0 0 4 2\ncpu0  90 0 0 10 0",
            "MemTotal: 1024 kB\nMemAvailable: 256 kB\n",
            "lo: 60 0 0 0 0 0 0 0 30\neth0: 10 0 0 0 0 0 0 0 5\neth1: 0 0 0 0 0 0 0 0 15\nbad: ?",
        );
        assert_eq!(data.instance, empty.instance);
        assert_eq!((data.ticks, data.idle), (Some(100), Some(70)));
        assert_eq!((data.rx, data.tx), (Some(10), Some(20)));
        assert_eq!(data.ram_used, Some(768 * 1024));
        assert!(!serde_json::to_string(&data).unwrap().contains("eth0"));
    }
}
