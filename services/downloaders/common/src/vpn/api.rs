use super::{
    fetch,
    store::{Policy, Store},
    Network, Resources, Route,
};
use axum::{extract::State, http::StatusCode, routing::get, Json, Router};
use serde::{Deserialize, Serialize};
use std::net::IpAddr;

#[derive(Serialize)]
struct Status {
    device_id: Option<String>,
    configured: bool,
    enabled: bool,
    state: &'static str,
    endpoint: Option<String>,
    last_handshake_at: Option<i64>,
    sent_bytes: u64,
    received_bytes: u64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Update {
    enabled: bool,
    sealed: Option<String>,
    other_device_id: Option<String>,
    #[serde(default)]
    confirm_direct: bool,
    #[serde(default)]
    remove: bool,
}

type Error = (StatusCode, &'static str);
const UNAVAILABLE: Error = (StatusCode::SERVICE_UNAVAILABLE, "unavailable");
fn invalid(reason: &'static str) -> Error {
    (StatusCode::UNPROCESSABLE_ENTITY, reason)
}

impl<R: Resources> Network<R> {
    /// Mount inside the existing authenticated service router only.
    pub fn private_routes(&self) -> Router {
        Router::new()
            .route("/api/wireguard", get(status::<R>).put(update::<R>))
            .route(
                "/api/wireguard/check-ip",
                axum::routing::post(check_ip::<R>),
            )
            .with_state(self.clone())
    }

    async fn apply(&self, update: Update) -> Result<Status, Error> {
        let store = &self.0.store;
        // A cheap status read or queue tick should not produce a spurious
        // conflict. Keep this bounded when a real transfer holds a lease.
        let mut active =
            tokio::time::timeout(std::time::Duration::from_millis(350), self.0.access.write())
                .await
                .map_err(|_| (StatusCode::CONFLICT, "busy"))?;
        if !update.enabled && active.policy.enabled && !update.confirm_direct {
            return Err(invalid("confirm_direct"));
        }
        if update.remove && (update.enabled || update.sealed.is_some() || !update.confirm_direct) {
            return Err(invalid("confirm_direct"));
        }
        let policy = Policy {
            enabled: update.enabled,
            sealed: if update.remove {
                None
            } else if let Some(raw) = update.sealed {
                Some(Store::import(&raw).map_err(invalid)?)
            } else {
                active.policy.sealed.clone()
            },
        };
        if policy.enabled || policy.sealed.is_some() {
            let profile = store.unseal(&policy).map_err(invalid)?;
            if policy.enabled && update.other_device_id.as_ref() == Some(&store.device(&profile)) {
                return Err(invalid("duplicate_device"));
            }
        }
        // No requests can enter during this transition. A failed write or
        // a failed tunnel start must leave the route blocked.
        active.resources.shutdown().await;
        active.resources = R::default();
        if store.save(&policy).is_err() {
            // A partial write may already have set the safety marker.
            active.activate(store, Policy::BLOCKED).await;
            return Err(UNAVAILABLE);
        }
        active.activate(store, policy).await;
        Ok(self.describe(&active))
    }

    fn describe(&self, active: &super::Access<R>) -> Status {
        let store = &self.0.store;
        let profile = store.unseal(&active.policy).ok();
        let stats = if let Route::Protected { proxy, .. } = &active.route {
            proxy.tunnel().stats()
        } else {
            Default::default()
        };
        Status {
            device_id: profile.as_ref().map(|p| store.device(p)),
            enabled: active.policy.enabled,
            configured: active.policy.sealed.is_some(),
            endpoint: profile.map(|p| p.endpoint.to_string()),
            state: match &active.route {
                Route::Direct(_) => "direct",
                Route::Blocked => "blocked",
                Route::Protected { proxy, .. } if proxy.connected() => "connected",
                Route::Protected { .. } if stats.handshake.is_some() => "offline",
                Route::Protected { .. } => "connecting",
            },
            last_handshake_at: stats.handshake,
            sent_bytes: stats.sent,
            received_bytes: stats.received,
        }
    }
}

async fn status<R: Resources>(State(net): State<Network<R>>) -> Json<Status> {
    let active = net.acquire().await;
    Json(net.describe(&active))
}

async fn update<R: Resources>(
    State(net): State<Network<R>>,
    Json(body): Json<Update>,
) -> Result<Json<Status>, Error> {
    // Finish switching even if the admin closes the app during the request.
    tokio::spawn(async move { net.apply(body).await })
        .await
        .map_err(|_| UNAVAILABLE)?
        .map(Json)
}

#[derive(Serialize, Deserialize)]
struct Address {
    ip: IpAddr,
}

async fn check_ip<R: Resources>(State(net): State<Network<R>>) -> Result<Json<Address>, Error> {
    // Explicit, one-shot opt-in. Never called by background health checks.
    let active = net.acquire().await;
    let Route::Protected { proxy, http } = &active.route else {
        return Err(UNAVAILABLE);
    };
    if !proxy.connected() {
        return Err(UNAVAILABLE);
    }
    let bytes = fetch(http, "https://api64.ipify.org?format=json", 256)
        .await
        .map_err(|_| UNAVAILABLE)?;
    serde_json::from_slice(&bytes)
        .map(Json)
        .map_err(|_| UNAVAILABLE)
}
