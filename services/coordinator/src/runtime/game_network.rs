//! Game workloads never inherit the coordinator's Docker networks.
//! With host networking the coordinator can address a session by its bridge IP.
//! A containerized development coordinator uses a separate internal network
//! for the RetroArch UDP receiver only.
use anyhow::{ensure, Context, Result};
use bollard::{errors::Error, models::Network, network::CreateNetworkOptions, Docker};
use std::net::Ipv4Addr;

const SESSION: &str = "io.streamarr.coordinator.sessions";
const RETRO: &str = "io.streamarr.coordinator.retro";
const ICC: &str = "com.docker.network.bridge.enable_icc";

fn options(prefix: &str) -> CreateNetworkOptions<String> {
    CreateNetworkOptions {
        name: format!("{prefix}games"),
        driver: "bridge".into(),
        check_duplicate: true,
        labels: [(SESSION.into(), prefix.into())].into(),
        options: [(ICC.into(), "false".into())].into(),
        ..Default::default()
    }
}

fn approved_id(net: Network, prefix: &str, retro_only: bool) -> Result<String> {
    ensure!(
        net.driver.as_deref() == Some("bridge"),
        "A dedicated game bridge is required"
    );
    let labels = net.labels.unwrap_or_default();
    if retro_only {
        ensure!(
            net.internal == Some(true) && labels.get(RETRO).is_some_and(|s| s == "true"),
            "RetroArch requires a dedicated internal network"
        );
    } else {
        ensure!(
            labels.get(SESSION).is_some_and(|s| s == prefix)
                && net
                    .options
                    .unwrap_or_default()
                    .get(ICC)
                    .is_some_and(|s| s == "false"),
            "Reserved game bridge name is already in use"
        );
    }
    net.id
        .filter(|id| !id.is_empty())
        .context("Docker bridge has no ID")
}

pub(super) async fn session_bridge(docker: &Docker, prefix: &str, retro: bool) -> Result<String> {
    if retro {
        if let Ok(name) = std::env::var("COORDINATOR_RETRO_NETWORK") {
            let net = docker.inspect_network::<String>(name.trim(), None).await?;
            return approved_id(net, prefix, true);
        }
    }
    let spec = options(prefix);
    let name = spec.name.clone();
    let net = match docker.inspect_network::<String>(&name, None).await {
        Ok(net) => net,
        Err(Error::DockerResponseServerError {
            status_code: 404, ..
        }) => {
            match docker.create_network(spec).await {
                Ok(_)
                | Err(Error::DockerResponseServerError {
                    status_code: 409, ..
                }) => {}
                Err(e) => return Err(e.into()),
            }
            docker.inspect_network::<String>(&name, None).await?
        }
        Err(e) => return Err(e.into()),
    };
    approved_id(net, prefix, false)
}

pub(super) fn address<'a>(ips: impl IntoIterator<Item = &'a str>) -> Result<Ipv4Addr> {
    let mut values = ips.into_iter();
    let ip = values
        .next()
        .context("Missing gamepad receiver")?
        .parse::<Ipv4Addr>()?;
    ensure!(
        values.next().is_none()
            && !ip.is_unspecified()
            && !ip.is_loopback()
            && !ip.is_multicast()
            && !ip.is_broadcast(),
        "Invalid session endpoint"
    );
    Ok(ip)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn network() -> Network {
        let config = options("test-");
        Network {
            id: Some("selected".into()),
            driver: Some(config.driver),
            internal: Some(false),
            options: Some(config.options),
            labels: Some(config.labels),
            ..Default::default()
        }
    }

    #[test]
    fn only_a_dedicated_non_peer_bridge_can_host_games() {
        assert_eq!(approved_id(network(), "test-", false).unwrap(), "selected");
        assert!(approved_id(network(), "other-", false).is_err());
        assert!(approved_id(network(), "test-", true).is_err());
        let mut existing = network();
        existing.options = None;
        assert!(approved_id(existing, "test-", false).is_err());
    }

    #[test]
    fn development_gamepad_network_has_to_be_internal() {
        let mut net = network();
        net.labels = Some([(RETRO.into(), "true".into())].into());
        assert!(approved_id(net.clone(), "test-", true).is_err());
        net.internal = Some(true);
        assert!(approved_id(net, "test-", true).is_ok());
    }

    #[test]
    fn only_use_the_ip_of_a_single_session_endpoint() {
        assert_eq!(address(["192.0.2.10"]).unwrap().octets(), [192, 0, 2, 10]);
        assert!(address(["localhost"]).is_err());
        assert!(address(["127.0.0.1"]).is_err());
        assert!(address(["192.0.2.10", "192.0.2.11"]).is_err());
        assert!(address([]).is_err());
    }
}
