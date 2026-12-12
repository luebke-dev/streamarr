use super::{App, Code, Result, URL64, denied, unavailable};
use axum::{
    Form,
    extract::{Query, State},
    response::{Html, Redirect},
};
use axum_extra::extract::cookie::{Cookie, CookieJar, SameSite};
use base64::Engine;
use openidconnect::{
    AuthorizationCode, ClientId, ClientSecret, CsrfToken, EndpointMaybeSet, EndpointNotSet,
    EndpointSet, IssuerUrl, Nonce, PkceCodeChallenge, PkceCodeVerifier, RedirectUrl, Scope,
    TokenResponse,
    core::{CoreAuthenticationFlow, CoreClient, CoreProviderMetadata},
    reqwest,
};
use serde::Deserialize;
use std::{
    env,
    time::{Duration, Instant},
};
use tokio::sync::Mutex;
type Client = CoreClient<
    EndpointSet,
    EndpointNotSet,
    EndpointNotSet,
    EndpointNotSet,
    EndpointMaybeSet,
    EndpointMaybeSet,
>;
const COOKIE: &str = "__Host-streamarr-link";
pub struct Provider {
    client: Mutex<Option<(Instant, Client)>>,
    http: reqwest::Client,
    issuer: IssuerUrl,
    redirect: RedirectUrl,
    id: ClientId,
    secret: ClientSecret,
}

impl Provider {
    pub async fn new() -> std::result::Result<Self, Box<dyn std::error::Error>> {
        let origin = env::var("CLOUD_ORIGIN")?;
        let issuer = env::var("OIDC_ISSUER")?;
        if !origin.starts_with("https://") || !issuer.starts_with("https://") {
            return Err("HTTPS required".into());
        }
        let mut http = reqwest::Client::builder()
            .https_only(true)
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(5));
        if let Ok(path) = env::var("OIDC_CA_FILE") {
            http =
                http.add_root_certificate(reqwest::Certificate::from_pem(&std::fs::read(path)?)?);
        }
        Ok(Self {
            client: Mutex::new(None),
            http: http.build()?,
            issuer: IssuerUrl::new(issuer)?,
            redirect: RedirectUrl::new(format!("{origin}/callback"))?,
            id: ClientId::new(env::var("OIDC_CLIENT_ID")?),
            secret: ClientSecret::new(env::var("OIDC_CLIENT_SECRET")?),
        })
    }

    async fn client(&self) -> Result<Client> {
        let mut cache = self.client.lock().await;
        if let Some((at, client)) = cache.as_ref()
            && at.elapsed() < Duration::from_secs(300)
        {
            return Ok(client.clone());
        }
        let metadata = CoreProviderMetadata::discover_async(self.issuer.clone(), &self.http)
            .await
            .map_err(unavailable)?;
        if metadata.authorization_endpoint().url().scheme() != "https" {
            return Err(Code::BAD_GATEWAY);
        }
        let client = CoreClient::from_provider_metadata(
            metadata,
            self.id.clone(),
            Some(self.secret.clone()),
        )
        .set_redirect_uri(self.redirect.clone());
        *cache = Some((Instant::now(), client.clone()));
        Ok(client)
    }
}

#[derive(Deserialize)]
pub struct Start {
    key: String,
}
pub async fn connect(
    State(app): State<App>,
    jar: CookieJar,
    Query(q): Query<Start>,
) -> Result<(CookieJar, Redirect)> {
    if URL64.decode(&q.key).map_err(denied)?.len() != 32 {
        return Err(Code::BAD_REQUEST);
    }
    let (challenge, verifier) = PkceCodeChallenge::new_random_sha256();
    let (url, state, nonce) = app
        .oidc
        .client()
        .await?
        .authorize_url(
            CoreAuthenticationFlow::AuthorizationCode,
            CsrfToken::new_random,
            Nonce::new_random,
        )
        .add_scope(Scope::new("email".into()))
        .set_pkce_challenge(challenge)
        .url();
    app.pool
        .get()
        .await
        .map_err(unavailable)?
        .execute(
            "INSERT INTO linking(state,public_key,verifier,nonce) VALUES($1,$2,$3,$4)",
            &[state.secret(), &q.key, verifier.secret(), nonce.secret()],
        )
        .await
        .map_err(unavailable)?;
    let cookie = Cookie::build((COOKIE, state.secret().clone()))
        .path("/")
        .secure(true)
        .same_site(SameSite::Lax)
        .http_only(true)
        .build();
    Ok((jar.add(cookie), Redirect::to(url.as_str())))
}

#[derive(Deserialize)]
pub struct Callback {
    code: String,
    state: String,
}

pub async fn callback(
    State(app): State<App>,
    jar: CookieJar,
    Query(q): Query<Callback>,
) -> Result<Html<String>> {
    if jar.get(COOKIE).map(Cookie::value) != Some(&q.state) {
        return Err(Code::FORBIDDEN);
    }
    let row=app.pool.get().await.map_err(unavailable)?.query_opt(
        "UPDATE linking SET verifier=NULL FROM (SELECT state AS id,verifier AS pkce FROM linking WHERE state=$1) p
         WHERE linking.state=p.id AND linking.verifier IS NOT NULL AND expires>now() RETURNING public_key,nonce,p.pkce",
        &[&q.state]).await.map_err(unavailable)?.ok_or(Code::GONE)?;
    let client = app.oidc.client().await?;
    let token = client
        .exchange_code(AuthorizationCode::new(q.code))
        .map_err(unavailable)?
        .set_pkce_verifier(PkceCodeVerifier::new(row.get(2)))
        .request_async(&app.oidc.http)
        .await
        .map_err(denied)?;
    let claims = token
        .id_token()
        .ok_or(Code::UNAUTHORIZED)?
        .claims(&client.id_token_verifier(), &Nonce::new(row.get(1)))
        .map_err(denied)?;
    if claims.email_verified() != Some(true) {
        return Err(Code::FORBIDDEN);
    }
    let email = claims.email().ok_or(Code::FORBIDDEN)?.as_str();
    let approval = CsrfToken::new_random();
    app.pool
        .get()
        .await
        .map_err(unavailable)?
        .execute(
            "UPDATE linking SET subject=$2,issuer=$3,email=$4,approval=$5 WHERE state=$1",
            &[
                &q.state,
                &claims.subject().as_str(),
                &claims.issuer().as_str(),
                &email,
                approval.secret(),
            ],
        )
        .await
        .map_err(unavailable)?;
    let key: String = row.get(0);
    let digest = ring::digest::digest(&ring::digest::SHA256, key.as_bytes());
    let fingerprint = &URL64.encode(digest)[..16];
    Ok(Html(format!(
        r#"<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Streamarr Cloud</title>
<h1>Server verbinden</h1><p>Bestätige nur, wenn du die Verbindung selbst gestartet hast und dieser Fingerabdruck in deiner Streamarr-Verwaltung steht.</p>
<h2><code>{fingerprint}</code></h2>
<form method="post" action="/approve"><input type="hidden" name="approval" value="{}"><button>Server bestätigen</button></form></html>"#,
        approval.secret()
    )))
}

#[derive(Deserialize)]
pub struct Approval {
    approval: String,
}
pub async fn approve(
    State(app): State<App>,
    jar: CookieJar,
    Form(form): Form<Approval>,
) -> Result<(CookieJar, Html<&'static str>)> {
    let state = jar.get(COOKIE).ok_or(Code::FORBIDDEN)?.value();
    let n=app.pool.get().await.map_err(unavailable)?.execute(
        "UPDATE linking SET approved=true WHERE state=$1 AND approval=$2 AND expires>now() AND NOT approved",
        &[&state,&form.approval]).await.map_err(|_|Code::CONFLICT)?;
    if n != 1 {
        return Err(Code::GONE);
    }
    Ok((
        jar.remove(Cookie::build(COOKIE).path("/").secure(true).build()),
        Html(
            "<!doctype html><meta charset=utf-8><title>Streamarr Cloud</title><h1>Server bestätigt</h1><p>Zurück zur Streamarr-Verwaltung wechseln und dort das Konto bestätigen. Dieses Fenster kannst du schließen.</p>",
        ),
    ))
}
