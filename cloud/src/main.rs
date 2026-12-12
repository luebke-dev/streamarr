mod browser;
mod edge;
mod meter;
mod vault;
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Path, State},
    http::StatusCode as Code,
    response::IntoResponse,
    routing::{get, post},
};
use base64::{
    Engine,
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD as URL64},
};
use deadpool_postgres::{Manager, Pool};
use ring::{hmac, signature};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    env,
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tokio_postgres::NoTls;
use tower::ServiceBuilder;
use uuid::Uuid;

type App = Arc<Config>;
struct Config {
    pool: Pool,
    oidc: browser::Provider,
    relay: String,
    secret: hmac::Key,
}
type Result<T> = std::result::Result<T, Code>;
fn unavailable<E>(_: E) -> Code {
    Code::SERVICE_UNAVAILABLE
}
fn denied<E>(_: E) -> Code {
    Code::UNAUTHORIZED
}
fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Proof {
    key: String,
    timestamp: u64,
    signature: String,
    nonce: String,
    #[serde(default)]
    approval: String,
}

impl Proof {
    fn check(&self, action: &str) -> Result<()> {
        if now().abs_diff(self.timestamp) > 60
            || URL64.decode(&self.nonce).map_err(denied)?.len() != 16
        {
            return Err(Code::UNAUTHORIZED);
        }
        let message = format!(
            "streamarr-cloud-v1\n{action}\n{}\n{}\n{}\n{}",
            self.key, self.timestamp, self.nonce, self.approval
        );
        signature::UnparsedPublicKey::new(
            &signature::ED25519,
            URL64.decode(&self.key).map_err(denied)?,
        )
        .verify(
            message.as_bytes(),
            &URL64.decode(&self.signature).map_err(denied)?,
        )
        .map_err(denied)
    }
}

async fn signed(
    State(app): State<App>,
    Path(action): Path<String>,
    Json(proof): Json<Proof>,
) -> Result<Json<Value>> {
    proof.check(&action)?;
    let mut db = app.pool.get().await.map_err(unavailable)?;
    if action.starts_with("backup-") {
        return vault::handle(&mut db, &action, &proof).await;
    }
    let key = &proof.key;
    if action == "disconnect" {
        let tx = db.transaction().await.map_err(unavailable)?;
        tx.execute("DELETE FROM linking WHERE public_key=$1", &[key])
            .await
            .map_err(unavailable)?;
        tx.execute(
            "UPDATE accounts SET public_key=NULL,linked_email=NULL WHERE public_key=$1",
            &[key],
        )
        .await
        .map_err(unavailable)?;
        tx.commit().await.map_err(unavailable)?;
        return Ok(Json(json!({"connected":false})));
    }
    let linked = db
        .query_opt(
            "SELECT household,linked_email FROM accounts WHERE public_key=$1",
            &[key],
        )
        .await
        .map_err(unavailable)?;
    if let Some(row) = linked {
        let household: Uuid = row.get(0);
        match action.as_str() {
            "status" | "activate" => {
                let email: Option<String> = row.get(1);
                return Ok(Json(
                    json!({"connected":true, "email":email, "plan":"pilot","backups":true,"remote":edge::advertise(key)}),
                ));
            }
            "usage" => {
                let rows=db.query("SELECT to_char(m,'YYYY-MM'),coalesce(u.sent_bytes,0),extract(epoch FROM u.updated_at)::bigint,
                    EXISTS(SELECT 1 FROM relay_sources WHERE checked_at>now()-interval '1 minute')
                    FROM generate_series(date_trunc('month',now() AT TIME ZONE 'UTC')-interval '5 months',
                    date_trunc('month',now() AT TIME ZONE 'UTC'),interval '1 month') m
                    LEFT JOIN relay_usage u ON u.month=m::date AND u.household=$1 ORDER BY m DESC",&[&household]).await.map_err(unavailable)?;
                let months:Vec<Value>=rows.iter().map(|r|json!({"month":r.get::<_,String>(0),"bytes":r.get::<_,i64>(1),"updated":r.get::<_,Option<i64>>(2)})).collect();
                return Ok(Json(
                    json!({"months":months,"collecting":rows[0].get::<_,bool>(3)}),
                ));
            }
            "turn" => {
                let accepted = db
                    .execute(
                        "INSERT INTO relay_requests(household,nonce)
                     SELECT household,$2 FROM accounts WHERE public_key=$1 AND household=$3
                     ON CONFLICT DO NOTHING",
                        &[key, &proof.nonce, &household],
                    )
                    .await
                    .map_err(unavailable)?;
                if accepted != 1 {
                    return Err(Code::UNAUTHORIZED);
                }
                // Bucket issuance so retries don't create unbounded distinct relay users.
                let expiry = (now() / 60) * 60 + 3600;
                let username = format!("{expiry}:{}", household.simple());
                let mac = hmac::sign(&app.secret, username.as_bytes());
                return Ok(Json(
                    json!({"urls":format!("turn:{}",app.relay),"username":username,
                    "credential":STANDARD.encode(mac.as_ref()),"expires_at":expiry}),
                ));
            }
            _ => return Err(Code::NOT_FOUND),
        }
    }
    if action == "status" {
        let row=db.query_opt("SELECT approval,email FROM linking WHERE public_key=$1 AND approved AND expires>now()", &[key]).await.map_err(unavailable)?;
        return Ok(Json(match row {
            Some(row) => {
                json!({"connected":false,"approval":row.get::<_,String>(0),"email":row.get::<_,String>(1)})
            }
            None => json!({"connected":false}),
        }));
    }
    if action != "activate" {
        return Err(Code::UNAUTHORIZED);
    }
    let tx = db
        .build_transaction()
        .isolation_level(tokio_postgres::IsolationLevel::ReadCommitted)
        .start()
        .await
        .map_err(unavailable)?;
    let row=tx.query_opt("DELETE FROM linking WHERE approved AND public_key=$1 AND approval=$2 AND expires>now() RETURNING issuer,subject,email", &[key,&proof.approval]).await.map_err(unavailable)?.ok_or(Code::FORBIDDEN)?;
    let issuer: String = row.get(0);
    let subject: String = row.get(1);
    let email: String = row.get(2);
    let row=tx.query_opt("INSERT INTO accounts(household,issuer,subject,public_key,linked_email) VALUES($1,$2,$3,$4,$5)
        ON CONFLICT(issuer,subject) DO UPDATE SET public_key=excluded.public_key,linked_email=excluded.linked_email WHERE accounts.public_key IS NULL RETURNING household",
        &[&Uuid::new_v4(),&issuer,&subject,key,&email]).await.map_err(unavailable)?.ok_or(Code::CONFLICT)?;
    if streamarr_cloud::claim(&tx, row.get(0))
        .await
        .map_err(unavailable)?
        .is_none()
    {
        return Err(Code::INSUFFICIENT_STORAGE);
    }
    tx.commit().await.map_err(unavailable)?;
    Ok(Json(json!({"connected":true})))
}

async fn ready(State(app): State<App>) -> Result<Code> {
    app.pool
        .get()
        .await
        .map_err(unavailable)?
        .query_one("SELECT id FROM pilot WHERE id=1", &[])
        .await
        .map_err(unavailable)?;
    Ok(Code::OK)
}

#[tokio::main]
async fn main() -> std::result::Result<(), Box<dyn std::error::Error>> {
    let provider = rustls::crypto::aws_lc_rs::default_provider();
    let _ = provider.clone().install_default();
    let mut db: tokio_postgres::Config = env::var("DATABASE_URL")?.parse()?;
    db.connect_timeout(Duration::from_secs(3));
    let manager = if let Ok(path) = env::var("PG_CA_FILE") {
        use rustls::{
            ClientConfig, RootCertStore,
            pki_types::{CertificateDer, pem::PemObject},
        };
        let mut roots = RootCertStore::empty();
        for cert in CertificateDer::pem_file_iter(path)? {
            roots.add(cert?)?
        }
        if roots.is_empty() {
            return Err("PG_CA_FILE contains no certificates".into());
        }
        let tls = ClientConfig::builder_with_provider(Arc::new(provider))
            .with_safe_default_protocol_versions()?
            .with_root_certificates(roots)
            .with_no_client_auth();
        db.ssl_mode(tokio_postgres::config::SslMode::Require);
        Manager::new(db, tokio_postgres_rustls::MakeRustlsConnect::new(tls))
    } else {
        if !matches!(db.get_hosts(),[tokio_postgres::config::Host::Tcp(host)] if host=="127.0.0.1" || host=="::1")
            || !db.get_hostaddrs().is_empty()
        {
            return Err("Set PG_CA_FILE for remote PostgreSQL".into());
        }
        Manager::new(db, NoTls)
    };
    let pool = Pool::builder(manager).max_size(12).build()?;
    if env::args().nth(1).as_deref() == Some("migrate") {
        pool.get()
            .await?
            .batch_execute(include_str!("../schema.sql"))
            .await?;
        return Ok(());
    }
    if let Some(mode @ ("meter" | "meter-once")) = env::args().nth(1).as_deref() {
        return meter::run(pool, mode == "meter-once").await;
    }
    if env::args().nth(1).as_deref() == Some("edge") {
        return edge::serve(pool).await;
    }
    let secret = env::var("TURN_SECRET")?;
    let relay = env::var("TURN_SERVER")?;
    if secret.trim().len() < 32
        || !relay.split_once(':').is_some_and(|(host, port)| {
            !host.is_empty()
                && host
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b".-".contains(&c))
                && port.parse::<u16>().is_ok_and(|v| v > 0)
        })
    {
        return Err("Configure TURN_SERVER=host:port and TURN_SECRET (32+ characters)".into());
    }
    let app = Arc::new(Config {
        pool: pool.clone(),
        oidc: browser::Provider::new().await?,
        relay,
        secret: hmac::Key::new(hmac::HMAC_SHA1_FOR_LEGACY_USE_ONLY, secret.as_bytes()),
    });
    tokio::spawn(async move {
        loop {
            if let Ok(db) = pool.get().await {
                let _ = db
                    .batch_execute("DELETE FROM link_dumps WHERE received<parts AND created<now()-interval '6 hours'; DELETE FROM linking WHERE expires<=now(); DELETE FROM relay_requests WHERE expires<=now();")
                    .await;
            }
            tokio::time::sleep(Duration::from_secs(60)).await;
        }
    });
    let limits = ServiceBuilder::new()
        .layer(axum::error_handling::HandleErrorLayer::new(
            |_: tower::BoxError| async { Code::SERVICE_UNAVAILABLE },
        ))
        .load_shed()
        .layer(tower::limit::GlobalConcurrencyLimitLayer::new(256))
        .timeout(Duration::from_secs(10));
    let router = Router::new()
        .route("/live", get(|| async { Code::OK }))
        .route("/ready", get(ready))
        .route("/connect", get(browser::connect))
        .route("/callback", get(browser::callback))
        .route("/approve", post(browser::approve))
        .route("/v1/{action}", post(signed))
        .layer(DefaultBodyLimit::max(4096))
        .route(
            "/v1/backup-put",
            post(|state, proof| signed(state, Path("backup-put".to_owned()), proof))
                .layer::<_, std::convert::Infallible>(DefaultBodyLimit::max(705000))
                .layer(tower::limit::GlobalConcurrencyLimitLayer::new(8)),
        )
        .layer(limits)
        .layer(axum::middleware::map_response(security_headers))
        .with_state(app);
    let listener = tokio::net::TcpListener::bind(
        env::var("LISTEN").unwrap_or_else(|_| "127.0.0.1:8080".into()),
    )
    .await?;
    axum::serve(listener, router)
        .with_graceful_shutdown(async {
            let mut term =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).unwrap();
            tokio::select! {_=term.recv()=>(),_=tokio::signal::ctrl_c()=>()}
        })
        .await?;
    Ok(())
}

async fn security_headers(mut response: axum::response::Response) -> impl IntoResponse {
    for (name, value) in [
        ("cache-control", "no-store"),
        ("referrer-policy", "no-referrer"),
        (
            "content-security-policy",
            "default-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
        ),
    ] {
        response
            .headers_mut()
            .insert(name, axum::http::HeaderValue::from_static(value));
    }
    response
}
