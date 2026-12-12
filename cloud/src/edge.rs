//! Route a bounded TLS ClientHello by SNI. Only the home gateway terminates client TLS.
use super::*;
use ring::digest::{SHA256, digest};
use rustls::{
    pki_types::{CertificateDer, PrivateKeyDer, pem::PemObject},
    server::Acceptor,
};
use std::{
    collections::{HashMap, HashSet, VecDeque},
    io,
    sync::Mutex,
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    sync::{Semaphore, oneshot, watch},
    time::{sleep, timeout},
};
use tokio_rustls::TlsAcceptor;

type Incoming = (TcpStream, Vec<u8>);
type Queue = VecDeque<oneshot::Sender<Incoming>>;
type Routes = Arc<Mutex<HashMap<String, Queue>>>;
type Accounts = watch::Receiver<Arc<HashSet<String>>>;

fn hostname(key: &str, domain: &str) -> String {
    let hash = digest(&SHA256, key.as_bytes());
    let prefix = u128::from_be_bytes(hash.as_ref()[..16].try_into().unwrap());
    format!("{prefix:032x}.{domain}")
}

pub fn advertise(key: &str) -> Value {
    let (Ok(domain), Ok(edges)) = (env::var("LINK_DOMAIN"), env::var("LINK_EDGES")) else {
        return Value::Null;
    };
    json!({"host":hostname(key,&domain),"edges":edges.split(',').map(str::trim).collect::<Vec<_>>()})
}

async fn route(mut socket: TcpStream, routes: Routes) -> io::Result<()> {
    let mut tls = Acceptor::default();
    let mut prefix = Vec::new();
    let mut buf = [0; 4096];
    while prefix.len() < 32768 {
        let n = socket.read(&mut buf).await?;
        if n == 0 {
            break;
        }
        prefix.extend_from_slice(&buf[..n]);
        tls.read_tls(&mut &buf[..n])?;
        match tls.accept() {
            Ok(None) => continue,
            Ok(Some(hello)) => {
                let Some(host) = hello
                    .client_hello()
                    .server_name()
                    .map(str::to_ascii_lowercase)
                else {
                    break;
                };
                let mut map = routes.lock().unwrap();
                if let Some(q) = map.get_mut(&host) {
                    let mut incoming = (socket, prefix);
                    while let Some(tx) = q.pop_front() {
                        match tx.send(incoming) {
                            Ok(()) => return Ok(()),
                            Err(v) => incoming = v,
                        }
                    }
                }
                break;
            }
            Err(_) => break,
        }
    }
    Ok(())
}

async fn tunnel(
    socket: TcpStream,
    tls: TlsAcceptor,
    domain: Arc<str>,
    routes: Routes,
    mut accounts: Accounts,
) -> io::Result<()> {
    let (mut stream, key) = timeout(Duration::from_secs(8), async {
        let mut stream = tls.accept(socket).await?;
        let challenge = Uuid::new_v4().simple().to_string();
        stream.write_all(challenge.as_bytes()).await?;
        let len = stream.read_u16().await?;
        if len > 1024 {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let mut body = vec![0; len as usize];
        stream.read_exact(&mut body).await?;
        let proof: Proof = serde_json::from_slice(&body)?;
        if proof.approval != challenge
            || proof.check("edge").is_err()
            || !accounts.borrow().contains(&proof.key)
        {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        Ok::<_, io::Error>((stream, proof.key))
    })
    .await??;
    let host = hostname(&key, &domain);
    let (tx, mut rx) = oneshot::channel();
    {
        let mut map = routes.lock().unwrap();
        let q = map.entry(host.clone()).or_default();
        q.retain(|v| !v.is_closed());
        if q.len() >= 12 {
            return Ok(());
        }
        q.push_back(tx);
    }
    let serve = async {
        stream.write_all(b"R").await?;
        let (mut client, prefix) = loop {
            tokio::select! {
                incoming=&mut rx=>break incoming.map_err(io::Error::other)?,
                _=stream.read_u8()=>return Ok(()),
                _=sleep(Duration::from_secs(15))=>stream.write_all(b"P").await?,
            }
        };
        stream.write_all(b"S").await?;
        stream.write_all(&prefix).await?;
        tokio::io::copy_bidirectional(&mut client, &mut stream).await?;
        Ok::<_, io::Error>(())
    };
    let revoked = async {
        while accounts.changed().await.is_ok() {
            if !accounts.borrow().contains(&key) {
                break;
            }
        }
    };
    tokio::select! { _=revoked=>(), _=timeout(Duration::from_secs(86400),serve)=>() }
    drop(rx);
    let mut map = routes.lock().unwrap();
    if let Some(q) = map.get_mut(&host) {
        q.retain(|v| !v.is_closed());
        if q.is_empty() {
            map.remove(&host);
        }
    }
    Ok(())
}

pub async fn serve(pool: Pool) -> std::result::Result<(), Box<dyn std::error::Error>> {
    let domain: Arc<str> = env::var("LINK_DOMAIN")?.into();
    let cert = CertificateDer::pem_file_iter(env::var("EDGE_CERT")?)?
        .collect::<std::result::Result<Vec<_>, _>>()?;
    let key = PrivateKeyDer::from_pem_file(env::var("EDGE_KEY")?)?;
    let tls = TlsAcceptor::from(Arc::new(
        rustls::ServerConfig::builder_with_provider(Arc::new(
            rustls::crypto::aws_lc_rs::default_provider(),
        ))
        .with_safe_default_protocol_versions()?
        .with_no_client_auth()
        .with_single_cert(cert, key)?,
    ));
    let public = TcpListener::bind(env::var("EDGE_PUBLIC")?).await?;
    let private = TcpListener::bind(env::var("EDGE_CONNECT")?).await?;
    let routes = Routes::default();
    let (updates, accounts) = watch::channel(Arc::new(HashSet::new()));
    tokio::spawn(async move {
        loop {
            let fetch = async {
                let db = pool.get().await.map_err(unavailable)?;
                db.query(
                    "SELECT public_key FROM accounts WHERE public_key IS NOT NULL",
                    &[],
                )
                .await
                .map_err(unavailable)
            };
            let rows = timeout(Duration::from_secs(4), fetch)
                .await
                .ok()
                .and_then(|r| r.ok())
                .unwrap_or_default();
            updates.send_replace(Arc::new(rows.into_iter().map(|r| r.get(0)).collect()));
            sleep(Duration::from_secs(5)).await;
        }
    });
    let front = Arc::new(Semaphore::new(1024));
    let back = Arc::new(Semaphore::new(8192));
    loop {
        tokio::select! {
            result=public.accept()=>{
                let (s,_)=result?;
                if let Ok(permit)=front.clone().try_acquire_owned(){
                    let task=route(s,routes.clone());
                    tokio::spawn(async move{let _guard=permit;let _=timeout(Duration::from_secs(5),task).await;});
                }
            },
            result=private.accept()=>{
                let (s,_)=result?;
                if let Ok(permit)=back.clone().try_acquire_owned(){
                    let task=tunnel(s,tls.clone(),domain.clone(),routes.clone(),accounts.clone());
                    tokio::spawn(async move{let _guard=permit;let _=task.await;});
                }
            }
        }
    }
}
