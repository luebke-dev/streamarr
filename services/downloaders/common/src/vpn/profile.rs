//! Parse the data fields of a wg-quick client profile. Nothing is executed.
use base64::{engine::general_purpose::STANDARD, Engine};
use boringtun::x25519::{PublicKey, StaticSecret};
use ipnet::IpNet;
use std::collections::{BTreeMap, HashSet};
use std::net::{IpAddr, SocketAddr};
use zeroize::Zeroizing;

pub const MAX_PROFILE: usize = 16 * 1024;

// Deliberately neither Debug nor Serialize. Only Status may cross the API boundary.
pub(super) struct Profile {
    pub private: StaticSecret,
    pub peer: PublicKey,
    pub preshared: Option<Zeroizing<[u8; 32]>>,
    pub endpoint: SocketAddr,
    pub addresses: Vec<IpAddr>,
    pub dns: Vec<IpAddr>,
    pub mtu: usize,
    pub keepalive: Option<u16>,
    pub listen_port: u16,
}

type Result<T> = std::result::Result<T, &'static str>;

fn key(value: &str) -> Result<Zeroizing<[u8; 32]>> {
    let mut secret = Zeroizing::new([0; 32]);
    if STANDARD.decode_slice(value, &mut secret[..]) != Ok(32) || *secret == [0; 32] {
        return Err("invalid_key");
    }
    Ok(secret)
}

fn usable(ip: IpAddr) -> bool {
    !ip.is_multicast() && !ip.is_unspecified() && !matches!(ip, IpAddr::V4(a) if a.is_broadcast())
}

impl Profile {
    pub fn parse(text: &str) -> Result<Self> {
        if text.is_empty() || text.len() > MAX_PROFILE || text.contains('\0') {
            return Err("invalid_profile");
        }
        let mut section = "";
        let mut single = BTreeMap::new();
        let mut addresses = Vec::new();
        let mut dns = Vec::new();
        let mut routes = HashSet::new();
        for line in text.trim_start_matches('\u{feff}').lines() {
            let line = line.split('#').next().unwrap_or("").trim();
            if line.is_empty() {
                continue;
            }
            if line.starts_with('[') {
                section = match (section, line) {
                    ("", "[Interface]") | ("[Interface]", "[Peer]") => line,
                    _ => return Err("single_peer"),
                };
                continue;
            }
            let (name, value) = line.split_once('=').ok_or("invalid_profile")?;
            let (name, value) = (name.trim(), value.trim());
            match (section, name) {
                ("[Interface]", "Address") => {
                    for entry in value.split(',').map(str::trim) {
                        let ip = entry
                            .parse::<IpNet>()
                            .map(|n| n.addr())
                            .or_else(|_| entry.parse::<IpAddr>())
                            .map_err(|_| "invalid_address")?;
                        if !usable(ip)
                            || addresses
                                .iter()
                                .any(|a: &IpAddr| a.is_ipv4() == ip.is_ipv4())
                        {
                            return Err("invalid_address");
                        }
                        addresses.push(ip);
                    }
                }
                ("[Interface]", "DNS") => {
                    for item in value.split(',').map(str::trim) {
                        let ip = item.parse().map_err(|_| "invalid_dns")?;
                        if !usable(ip) || dns.len() >= 4 {
                            return Err("invalid_dns");
                        }
                        dns.push(ip);
                    }
                }
                ("[Peer]", "AllowedIPs") => {
                    for entry in value.split(',').map(str::trim) {
                        let net = entry.parse::<IpNet>().map_err(|_| "full_tunnel")?;
                        if net.prefix_len() != 0 || !net.addr().is_unspecified() {
                            return Err("full_tunnel");
                        }
                        routes.insert(net.addr().is_ipv4());
                    }
                }
                ("[Interface]", "PrivateKey" | "ListenPort" | "MTU")
                | ("[Peer]", "PublicKey" | "PresharedKey" | "Endpoint" | "PersistentKeepalive") => {
                    if single.insert(name, value).is_some() || value.is_empty() {
                        return Err("invalid_profile");
                    }
                }
                // Refuse hooks, policy routing, plugins and unknown fields. Silently
                // ignoring security directives could change the user's routing policy.
                _ => return Err("unsupported_option"),
            }
        }
        if section != "[Peer]" {
            return Err("single_peer");
        }
        if addresses.is_empty() || !addresses.iter().all(|ip| routes.contains(&ip.is_ipv4())) {
            return Err("full_tunnel");
        }
        dns.retain(|d: &IpAddr| addresses.iter().any(|a| a.is_ipv4() == d.is_ipv4()));
        if dns.is_empty() {
            return Err("invalid_dns");
        }
        // An endpoint hostname would require DNS *before* there is a tunnel.
        let endpoint: SocketAddr = single
            .get("Endpoint")
            .ok_or("endpoint_ip")?
            .parse()
            .map_err(|_| "endpoint_ip")?;
        if !usable(endpoint.ip()) || endpoint.port() == 0 {
            return Err("endpoint_ip");
        }
        let private = StaticSecret::from(*key(single.get("PrivateKey").ok_or("invalid_key")?)?);
        let peer = PublicKey::from(*key(single.get("PublicKey").ok_or("invalid_key")?)?);
        if peer == PublicKey::from(&private) {
            return Err("invalid_key");
        }
        let preshared = single.get("PresharedKey").map(|v| key(v)).transpose()?;
        let keepalive = single
            .get("PersistentKeepalive")
            .filter(|v| **v != "off")
            .map(|v| v.parse::<u16>())
            .transpose()
            .map_err(|_| "invalid_profile")?
            .filter(|v| *v != 0);
        let mtu = single
            .get("MTU")
            .unwrap_or(&"1380")
            .parse()
            .map_err(|_| "invalid_mtu")?;
        let min_mtu = if addresses.iter().any(IpAddr::is_ipv6) {
            1280
        } else {
            576
        };
        if !(min_mtu..=1420).contains(&mtu) {
            return Err("invalid_mtu");
        }
        let listen_port = single
            .get("ListenPort")
            .unwrap_or(&"0")
            .parse()
            .map_err(|_| "invalid_profile")?;
        Ok(Self {
            private,
            peer,
            preshared,
            endpoint,
            addresses,
            dns,
            mtu,
            keepalive,
            listen_port,
        })
    }
}
