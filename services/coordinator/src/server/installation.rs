//! One job can observe and control only its own disposable setup session.
//! The caller needs the regular action scope and a second job-specific grant.
//! Manual takeover permanently revokes the grant before issuing a player ticket.

use super::{auth::Principal, state::AppState};
use crate::runtime::installation::Build;
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    Json,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::sync::Arc;
use tokio::{
    sync::watch,
    time::{Duration, Instant},
};

const PREFIX: &str = "coordinator:automation:";

pub(crate) struct Gate {
    scope: Option<String>,
    deadline: Instant,
    hard_stop: Instant,
    testing: bool,
    manual: watch::Sender<bool>,
}

impl Gate {
    pub fn from_build(build: Option<&Build>, session: &str) -> Option<Self> {
        let target = build.filter(|b| b.private())?;
        let (manual, _) = watch::channel(target.grant.is_none());
        Some(Self {
            testing: target.phase == crate::runtime::installation::Phase::Test,
            scope: target
                .grant
                .map(|grant| format!("{PREFIX}{}:{grant}:{session}", target.attempt)),
            deadline: Instant::now() + Duration::from_secs(target.seconds.into()),
            hard_stop: Instant::now()
                + Duration::from_secs(
                    if target.phase == crate::runtime::installation::Phase::Setup {
                        10800
                    } else {
                        900
                    },
                ),
            manual,
        })
    }

    pub fn active(&self) -> bool {
        !*self.manual.borrow() && Instant::now() < self.deadline
    }

    pub(super) fn expired(&self) -> bool {
        Instant::now() >= self.hard_stop
    }

    pub fn revoke(&self) {
        self.manual.send_replace(true);
    }

    pub async fn ended(&self) {
        let mut signal = self.manual.subscribe();
        if self.active() {
            tokio::select! {
                _=tokio::time::sleep_until(self.deadline)=>{},
                _=signal.changed()=>{},
            }
        }
    }
}

pub(super) fn allowed(gate: Option<&Gate>, principal: &Principal, action: &str) -> bool {
    let agent = principal.scopes.iter().any(|v| v.starts_with(PREFIX));
    match gate {
        None => !agent && action != "installation",
        Some(_) if !agent => action == "installation",
        Some(value) => {
            matches!(action, "snapshot" | "keyboard-mouse")
                && value.active()
                && value
                    .scope
                    .as_ref()
                    .is_some_and(|scope| principal.has_scope(scope))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Command {
    takeover: bool,
}

pub(super) async fn control(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(cmd): Json<Command>,
) -> Result<Json<Value>, StatusCode> {
    let session = state.owned_session(&headers, &id, "installation").await?;
    let gate = session.setup.as_ref().ok_or(StatusCode::FORBIDDEN)?;
    if cmd.takeover {
        gate.revoke();
        // Wait for RAII guards to release every held key and mouse button.
        drop(session.stream.gesture.lock().await);
    }
    let peers = session.peers.lock().await.len();
    let alive = session.container_dead_rx.borrow().is_none() && !*session.compositor_error.borrow();
    // A gamescope frame can exist during Wine initialization or a prerequisite.
    let ready = match (&state.runtime, &session.container_name) {
        (Some(runtime), Some(name)) if alive && gate.testing => {
            runtime.test_ready(name).await.unwrap_or(false)
        }
        _ => false,
    };
    Ok(Json(json!({
        "program_ready":ready,
        "agent":gate.active(),"peers":peers,"alive":alive,
        "viewed":session.had_first_connect.load(std::sync::atomic::Ordering::Relaxed),
        "age":session.created_at.elapsed().as_secs(),
        "frame":session.stream.latest_frame().is_some()
    })))
}

#[cfg(test)]
mod control_test;

#[cfg(test)]
mod tests {
    use super::*;
    use crate::runtime::installation::Phase;
    use uuid::Uuid;

    #[tokio::test]
    async fn job_grants_do_not_cross_owners_sessions_attempts_or_takeover() {
        let mut build = Build {
            attempt: Uuid::new_v4(),
            phase: Phase::Setup,
            stamp: "0".repeat(64),
            runner_pin: None,
            grant: Some(Uuid::new_v4()),
            seconds: 60,
            private_data: false,
        };
        let gate = Gate::from_build(Some(&build), "one").unwrap();
        let mut caller = Principal::anonymous();
        caller.scopes.push(gate.scope.clone().unwrap());
        for command in ["keyboard-mouse", "snapshot"] {
            assert!(allowed(Some(&gate), &caller, command));
            assert!(!allowed(None, &caller, command));
            assert!(!allowed(
                Gate::from_build(Some(&build), "two").as_ref(),
                &caller,
                command
            ));
        }
        assert!(!allowed(Some(&gate), &caller, "input"));
        assert!(!allowed(Some(&gate), &caller, "installation"));
        build.attempt = Uuid::new_v4();
        assert!(!allowed(
            Gate::from_build(Some(&build), "one").as_ref(),
            &caller,
            "snapshot"
        ));
        let held = gate.ended();
        gate.revoke();
        tokio::time::timeout(Duration::from_millis(100), held)
            .await
            .unwrap();
        assert!(!allowed(Some(&gate), &caller, "keyboard-mouse"));
        assert!(!allowed(Some(&gate), &caller, "snapshot"));
    }
}
