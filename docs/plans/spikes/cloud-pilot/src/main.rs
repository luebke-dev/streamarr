//! Disposable database experiment. Run only against an isolated loopback PostgreSQL.
use deadpool_postgres::{Manager, Pool};
use std::env;
use tokio::task::JoinSet;
use tokio_postgres::{Config, NoTls, config::Host, error::SqlState};
use uuid::Uuid;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;

async fn claim(pool: &Pool, household: Uuid) -> Result<Option<i32>> {
    let mut client = pool.get().await?;
    let tx = client
        .build_transaction()
        .isolation_level(tokio_postgres::IsolationLevel::ReadCommitted)
        .start()
        .await?;
    let phase: String = tx
        .query_one("SELECT phase FROM pilot WHERE id=1 FOR UPDATE", &[])
        .await?
        .get(0);
    // Recheck after acquiring the lock, including retries after the pilot fills.
    let slot = if let Some(row) = tx
        .query_opt("SELECT slot FROM grants WHERE household=$1", &[&household])
        .await?
    {
        Some(row.get(0))
    } else if phase == "open" {
        let n: i32 = tx
            .query_one(
                "UPDATE pilot SET issued=issued+1,
            phase=CASE WHEN issued+1=capacity THEN 'full' ELSE phase END
            WHERE id=1 AND issued<capacity RETURNING issued",
                &[],
            )
            .await?
            .get(0);
        tx.execute(
            "INSERT INTO grants(household,slot) VALUES ($1,$2)",
            &[&household, &n],
        )
        .await?;
        Some(n)
    } else {
        None
    };
    tx.commit().await?;
    Ok(slot)
}

async fn race(pools: &[Pool], ids: impl Iterator<Item = Uuid>) -> Result<Vec<(Uuid, Option<i32>)>> {
    let mut tasks = JoinSet::new();
    for (i, id) in ids.enumerate() {
        let pool = pools[i % pools.len()].clone();
        tasks.spawn(async move { claim(&pool, id).await.map(|slot| (id, slot)) });
    }
    let mut results = Vec::new();
    while let Some(task) = tasks.join_next().await {
        results.push(task??);
    }
    Ok(results)
}

async fn check(config: Config) -> Result<()> {
    let pools = (0..3)
        .map(|_| {
            Pool::builder(Manager::new(config.clone(), NoTls))
                .max_size(4)
                .build()
        })
        .collect::<std::result::Result<Vec<_>, _>>()?;
    let db = pools[0].get().await?;
    db.batch_execute("CREATE TABLE pilot(id int PRIMARY KEY CHECK(id=1), capacity int NOT NULL,
        issued int NOT NULL CHECK(issued BETWEEN 0 AND capacity), phase text NOT NULL);
        INSERT INTO pilot VALUES(1,100,0,'open');
        CREATE TABLE grants(household uuid PRIMARY KEY CHECK(household <> '00000000-0000-0000-0000-000000000000'),
        slot int UNIQUE NOT NULL CHECK(slot BETWEEN 1 AND 100));").await?;
    drop(db);
    let first = Uuid::new_v4();
    let retries = race(&pools, std::iter::repeat_n(first, 20)).await?;
    assert!(retries.iter().all(|(_, slot)| *slot == Some(1)));
    // Force a constraint failure between advancing the counter and committing.
    let err = claim(&pools[0], Uuid::nil()).await.unwrap_err();
    assert_eq!(
        err.downcast_ref::<tokio_postgres::Error>()
            .and_then(|e| e.code()),
        Some(&SqlState::CHECK_VIOLATION)
    );
    let mut slots = race(&pools, (2..100).map(|_| Uuid::new_v4()))
        .await?
        .into_iter()
        .map(|(_, slot)| slot.unwrap())
        .collect::<Vec<_>>();
    slots.sort_unstable();
    assert_eq!(slots, (2..100).collect::<Vec<_>>());
    let last = race(&pools, (0..50).map(|_| Uuid::new_v4())).await?;
    let winners = last
        .iter()
        .filter(|(_, slot)| slot.is_some())
        .collect::<Vec<_>>();
    assert_eq!(last.len(), 50);
    assert_eq!(winners.len(), 1);
    assert_eq!(winners[0].1, Some(100));
    assert_eq!(claim(&pools[1], winners[0].0).await?, Some(100));
    assert_eq!(claim(&pools[2], first).await?, Some(1));
    pools[0]
        .get()
        .await?
        .query_one(
            "SELECT id FROM pilot WHERE issued=100 AND phase='full'
        AND (SELECT count(*) FROM grants)=100",
            &[],
        )
        .await?;
    Ok(())
}

#[tokio::main(worker_threads = 4)]
async fn main() -> Result<()> {
    let mut config: Config = env::var("PILOT_TEST_DATABASE_URL")?.parse()?;
    if !matches!(config.get_hosts(),[Host::Tcp(h)] if h=="127.0.0.1")
        || !config.get_hostaddrs().is_empty()
    {
        return Err("Use a disposable PostgreSQL on 127.0.0.1".into());
    }
    let (admin, connection) = config.connect(NoTls).await?;
    tokio::spawn(connection);
    let schema = format!("pilot_{}", Uuid::new_v4().simple());
    admin
        .batch_execute(&format!("CREATE SCHEMA {schema}"))
        .await?;
    config.options(format!("-c search_path={schema}"));
    let result = tokio::spawn(check(config)).await;
    admin
        .batch_execute(&format!("DROP SCHEMA {schema} CASCADE"))
        .await?;
    result??;
    println!("OK: 3 pools, 20 retries, rollback, 1/50 won slot 100, 100 unique grants");
    Ok(())
}
