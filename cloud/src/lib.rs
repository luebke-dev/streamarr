use uuid::Uuid;

pub async fn claim(
    tx: &tokio_postgres::Transaction<'_>,
    household: Uuid,
) -> Result<Option<i32>, tokio_postgres::Error> {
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
    Ok(slot)
}
