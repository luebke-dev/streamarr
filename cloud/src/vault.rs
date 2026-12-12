//! Encrypted PostgreSQL archives. Keep the quota check and write under the same account lock.
use super::*;

pub async fn handle(
    db: &mut deadpool_postgres::Client,
    action: &str,
    proof: &Proof,
) -> Result<Json<Value>> {
    let tx = db.transaction().await.map_err(unavailable)?;
    let account: Uuid = tx
        .query_opt(
            "SELECT household FROM accounts WHERE public_key=$1 FOR UPDATE",
            &[&proof.key],
        )
        .await
        .map_err(unavailable)?
        .ok_or(Code::UNAUTHORIZED)?
        .get(0);
    if tx
        .execute(
            "INSERT INTO relay_requests(household,nonce) VALUES($1,$2) ON CONFLICT DO NOTHING",
            &[&account, &proof.nonce],
        )
        .await
        .map_err(unavailable)?
        != 1
    {
        return Err(Code::UNAUTHORIZED);
    }
    let mut fields = proof.approval.split('.');
    let id = fields.next().and_then(|v| Uuid::parse_str(v).ok());
    let index = fields.next().and_then(|v| v.parse::<i32>().ok());
    let result = match action {
        "backup-list" => {
            let rows = tx
                .query(
                    "SELECT id,extract(epoch FROM created)::bigint,bytes,parts
                FROM link_dumps WHERE household=$1 AND received=parts ORDER BY created DESC",
                    &[&account],
                )
                .await
                .map_err(unavailable)?;
            let items: Vec<_> = rows
                .iter()
                .map(|r| {
                    json!({
                        "id":r.get::<_,Uuid>(0).to_string(),"created":r.get::<_,i64>(1),
                        "size":r.get::<_,i64>(2),"parts":r.get::<_,i32>(3)
                    })
                })
                .collect();
            json!({"items":items})
        }
        "backup-start" => {
            let id = id.ok_or(Code::BAD_REQUEST)?;
            let parts = index
                .filter(|v| (1..=4096).contains(v))
                .ok_or(Code::PAYLOAD_TOO_LARGE)?;
            if tx.execute("INSERT INTO link_dumps(household,id,parts) VALUES($1,$2,$3) ON CONFLICT DO NOTHING",
                &[&account,&id,&parts]).await.map_err(unavailable)?!=1{return Err(Code::CONFLICT)}
            json!({"id":id.to_string()})
        }
        "backup-put" => {
            let id = id.ok_or(Code::BAD_REQUEST)?;
            let part = index.ok_or(Code::BAD_REQUEST)?;
            let bytes = URL64
                .decode(fields.next().ok_or(Code::BAD_REQUEST)?)
                .map_err(|_| Code::BAD_REQUEST)?;
            if !(29..=524316).contains(&bytes.len()) {
                return Err(Code::PAYLOAD_TOO_LARGE);
            }
            let size = bytes.len() as i64;
            let row = tx
                .query_opt(
                    "UPDATE link_dumps SET received=received+1,bytes=bytes+$4::bigint
                WHERE household=$1 AND id=$2 AND received=$3 AND received<parts
                  AND (received+1=parts OR $4::bigint=524316) RETURNING received=parts",
                    &[&account, &id, &part, &size],
                )
                .await
                .map_err(unavailable)?
                .ok_or(Code::CONFLICT)?;
            tx.execute(
                "INSERT INTO link_parts VALUES ($1,$2,$3,$4)",
                &[&account, &id, &part, &bytes],
            )
            .await
            .map_err(unavailable)?;
            let complete: bool = row.get(0);
            if complete {
                tx.execute("DELETE FROM link_dumps WHERE household=$1 AND id IN (
                    SELECT id FROM link_dumps WHERE household=$1 AND received=parts ORDER BY created DESC OFFSET 3)",
                    &[&account]).await.map_err(unavailable)?;
            }
            json!({"complete":complete})
        }
        "backup-get" => {
            let id = id.ok_or(Code::BAD_REQUEST)?;
            let part = index.ok_or(Code::BAD_REQUEST)?;
            let row = tx
                .query_opt(
                    "SELECT payload,parts FROM link_parts JOIN link_dumps USING(household,id)
                WHERE household=$1 AND id=$2 AND part=$3 AND received=parts",
                    &[&account, &id, &part],
                )
                .await
                .map_err(unavailable)?
                .ok_or(Code::NOT_FOUND)?;
            json!({"payload":URL64.encode(row.get::<_,Vec<u8>>(0)),"parts":row.get::<_,i32>(1)})
        }
        "backup-delete" | "backup-abort" => {
            let id = id.ok_or(Code::BAD_REQUEST)?;
            let abort = action == "backup-abort";
            if tx
                .execute(
                    "DELETE FROM link_dumps WHERE household=$1 AND id=$2 AND (received<parts)=$3",
                    &[&account, &id, &abort],
                )
                .await
                .map_err(unavailable)?
                != 1
            {
                return Err(Code::NOT_FOUND);
            }
            json!({"deleted":true})
        }
        _ => return Err(Code::NOT_FOUND),
    };
    tx.commit().await.map_err(unavailable)?;
    Ok(Json(result))
}
