use crate::{
    jobs::{self, Job},
    provider::Failure,
    transfer::{self, Staging},
    Service,
};
use chrono::Utc;
use std::{sync::Arc, time::Duration};
use streamarr_downloader_common::{
    database,
    queue::{Slot, SlotState},
    webhooks::{WebhookClient, WebhookEvent},
};
use tokio::time::{sleep, timeout};

fn until(delay: Duration) -> i64 {
    Utc::now()
        .timestamp()
        .saturating_add(delay.as_secs().try_into().unwrap_or(i64::MAX))
}

pub fn cooldown(s: &Service, delay: Duration) -> rusqlite::Result<()> {
    database::lock(&s.db)?.execute(
        "INSERT INTO cooldown(singleton,until) VALUES(1,?1) ON CONFLICT(singleton)
        DO UPDATE SET until=MAX(cooldown.until,excluded.until)",
        [until(delay)],
    )?;
    Ok(())
}

fn cooldown_remaining(s: &Service) -> rusqlite::Result<Duration> {
    let end: i64 = database::lock(&s.db)?.query_row(
        "SELECT COALESCE(MAX(until), 0) FROM cooldown",
        [],
        |row| row.get(0),
    )?;
    Ok(Duration::from_secs(
        end.saturating_sub(Utc::now().timestamp()).max(0) as u64,
    ))
}

pub fn cooling(s: &Service) -> rusqlite::Result<bool> {
    Ok(!cooldown_remaining(s)?.is_zero())
}

pub async fn dispatch(s: Service) {
    let queue = &s.downloader.queue;
    loop {
        s.downloader.control.wait_if_paused().await;
        if !queue.is_empty() {
            // A retry can only extend the persisted cooldown. Recheck it
            // when it expires, and never query SQLite while the queue is idle.
            let delay = cooldown_remaining(&s).unwrap_or(Duration::from_secs(1));
            if !delay.is_zero() {
                sleep(delay).await;
                continue;
            }
        }
        if let Some(slot) = queue.next(1, true) {
            tokio::spawn(run(s.clone(), slot));
            continue;
        }
        queue.changed().await;
    }
}

fn claim(s: &Service, slot: &Slot) -> rusqlite::Result<Option<Job>> {
    let db = database::lock(&s.db)?;
    jobs::claim(&db, slot)
}

fn finish(s: &Service, job: &Job, finished: Result<Staging, Failure>) -> rusqlite::Result<()> {
    let db = database::lock(&s.db)?;
    // Serialize the last permission to publish with pause, resume and cancel.
    let Some(current) = jobs::get(&db, job.id)? else {
        return Ok(());
    };
    if current.status != "downloading" {
        return Ok(());
    }
    let failure = match finished {
        Ok(staged) if jobs::seal(&db, job.id, &staged.checksum)? && staged.publish().is_ok() => {
            jobs::state(&db, job.id, "completed", None)?;
            return Ok(());
        }
        Ok(_) => Failure::Storage,
        Err(failure) => failure,
    };
    match failure {
        Failure::Cancelled => {
            jobs::state(&db, job.id, "queued", None)?;
            s.downloader.queue.push(current.entry());
        }
        Failure::Retry(delay) if current.failures < 3 && delay <= Duration::from_secs(3600) => {
            jobs::retry(&db, job.id, until(delay))?;
            s.downloader.queue.push(current.entry());
        }
        _ => {
            jobs::state(&db, job.id, "failed", Some(failure.message()))?;
        }
    }
    Ok(())
}

async fn run(s: Service, slot: Slot) {
    let Ok(Some(job)) = claim(&s, &slot) else {
        return;
    };
    let finished = tokio::select! {
        biased;
        _ = s.downloader.wait_while(&slot, SlotState::Running) => Err(Failure::Cancelled),
        result=timeout(Duration::from_secs(3900),transfer::acquire(&s,&job))=>
            result.unwrap_or(Err(Failure::Storage)),
    };
    if let Err(Failure::Retry(delay)) = &finished {
        let delay = (*delay).max(Duration::from_secs(8 << job.failures.min(3)));
        if cooldown(&s, delay).is_err() {
            let _ = finish(&s, &job, Err(Failure::Storage));
            return;
        }
    }
    if finish(&s, &job, finished).is_err() {
        eprintln!("Could not record transfer result for {}", job.id);
    }
}

pub async fn receipts(s: Service, client: Arc<WebhookClient>) {
    loop {
        let next = database::lock(&s.db).and_then(|db| jobs::next_receipt(&db));
        let Ok(Some(job)) = next else {
            sleep(Duration::from_secs(1)).await;
            continue;
        };
        let success = job.status == "completed";
        let event = if success {
            WebhookEvent::JobCompleted
        } else {
            WebhookEvent::JobFailed
        };
        let path = success.then(|| format!("/downloads/{}", job.id));
        let files = if success {
            vec![job.kind().file().to_owned()]
        } else {
            Vec::new()
        };
        let accepted = client
            .send_terminal(
                event,
                job.id,
                &job.id.to_string(),
                &None,
                &None,
                path,
                files,
                job.error,
            )
            .await;
        if !accepted
            || database::lock(&s.db)
                .and_then(|db| jobs::ack(&db, job.id))
                .is_err()
        {
            sleep(Duration::from_secs(5)).await;
        }
    }
}
