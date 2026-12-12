//! Consume append-only coturn verbose logs. Commit each cursor with its deltas.
use deadpool_postgres::Pool;
use std::{
    collections::BTreeMap,
    fs::File,
    io::{BufRead, BufReader, Read, Seek, SeekFrom},
    time::Duration,
};
use uuid::Uuid;

// Both usage and peer usage are deltas. Count outgoing bytes on each leg only.
fn sent(line: &str) -> Option<(Uuid, i64)> {
    let (_, fields) = line.split_once("usage: realm=<")?;
    let (_, fields) = fields.split_once(">, username=<")?;
    let (username, counts) = fields.split_once(">, rp=")?;
    let (expiry, id) = username.split_once(':')?;
    expiry.parse::<u64>().ok()?;
    if id.len() != 32 {
        return None;
    }
    let bytes = counts.split_once(", sb=")?.1.trim().parse::<i64>().ok()?;
    (bytes > 0).then_some((Uuid::parse_str(id).ok()?, bytes))
}

pub async fn read_batch(
    pool: &Pool,
    source: &str,
    path: &str,
) -> Result<bool, Box<dyn std::error::Error>> {
    let mut db = pool.get().await?;
    let tx = db.transaction().await?;
    tx.execute(
        "INSERT INTO relay_sources(source) VALUES($1) ON CONFLICT DO NOTHING",
        &[&source],
    )
    .await?;
    let start: i64 = tx
        .query_one(
            "SELECT cursor_bytes FROM relay_sources WHERE source=$1 FOR UPDATE",
            &[&source],
        )
        .await?
        .get(0);
    let mut file = File::open(path)?;
    if file.metadata()?.len() < start as u64 {
        return Err("Relay log truncated, use a unique source per log".into());
    }
    file.seek(SeekFrom::Start(start as u64))?;
    let mut reader = BufReader::new(file);
    let mut cursor = start;
    let mut sums = BTreeMap::<Uuid, i64>::new();
    let mut line = Vec::new();
    for _ in 0..4096 {
        line.clear();
        let size = reader.by_ref().take(65536).read_until(b'\n', &mut line)?;
        if size == 65536 {
            return Err("Oversize relay log line".into());
        }
        if !line.ends_with(b"\n") {
            break;
        }
        cursor += size as i64;
        if let Some((id, bytes)) = sent(&String::from_utf8_lossy(&line)) {
            let count = sums.entry(id).or_default();
            *count = count.checked_add(bytes).ok_or("Counter overflow")?;
        }
    }
    for (id, bytes) in sums {
        tx.execute("INSERT INTO relay_usage(household,month,sent_bytes)
            SELECT household,date_trunc('month',now() AT TIME ZONE 'UTC')::date,$2 FROM accounts WHERE household=$1
            ON CONFLICT(household,month) DO UPDATE SET sent_bytes=relay_usage.sent_bytes+excluded.sent_bytes,updated_at=now()",
            &[&id,&bytes]).await?;
    }
    tx.execute(
        "UPDATE relay_sources SET cursor_bytes=$2,checked_at=now() WHERE source=$1",
        &[&source, &cursor],
    )
    .await?;
    tx.commit().await?;
    Ok(start != cursor)
}

pub async fn run(pool: Pool, once: bool) -> Result<(), Box<dyn std::error::Error>> {
    let source = std::env::var("RELAY_LOG_ID")?;
    let path = std::env::var("RELAY_LOG_PATH")?;
    if source.is_empty() {
        return Err("Missing relay log identity".into());
    }
    loop {
        if read_batch(&pool, &source, &path).await? {
            continue;
        }
        if once {
            return Ok(());
        }
        tokio::time::sleep(Duration::from_secs(15)).await;
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn only_sent_bytes_for_cloud_users() {
        let line = "session 123: usage: realm=<cloud>, username=<1800000000:123456781234123412341234567890ab>, rp=7, rb=7500, sp=6, sb=180";
        assert_eq!(super::sent(line).unwrap().1, 180);
        assert_eq!(
            super::sent(&line.replace("usage", "peer usage")).unwrap().1,
            180
        );
        assert!(super::sent(&line.replace("1800000000:", "")).is_none());
        assert!(super::sent(&line.replace("sb=180", "sb=-1")).is_none());
    }
}
