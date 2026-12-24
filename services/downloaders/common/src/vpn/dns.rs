//! Resolve downloader hosts exclusively against DNS servers inside the tunnel.
//! There is deliberately no OS fallback, including on invalid/truncated replies.
use super::tunnel::{offline, Tunnel};
use hickory_proto::{
    op::{Message, MessageType, Query, ResponseCode},
    rr::{Name, RData, RecordType},
};
use std::{
    io,
    net::{IpAddr, SocketAddr},
    time::Duration,
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    time::timeout,
};

fn invalid() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "invalid tunnel DNS response")
}

fn response(buf: &[u8], request: &Message) -> io::Result<Message> {
    let reply = Message::from_vec(buf).map_err(|_| invalid())?;
    if reply.id() != request.id()
        || reply.message_type() != MessageType::Response
        || reply.queries() != request.queries()
        || reply.response_code() != ResponseCode::NoError
    {
        return Err(invalid());
    }
    Ok(reply)
}

impl Tunnel {
    async fn lookup(
        &self,
        server: IpAddr,
        name: &Name,
        kind: RecordType,
    ) -> io::Result<Vec<IpAddr>> {
        let endpoint = SocketAddr::new(server, 53);
        let mut request = Message::new();
        request
            .set_id(uuid::Uuid::new_v4().as_u128() as u16)
            .set_recursion_desired(true)
            .add_query(Query::query(name.clone(), kind));
        let raw = request.to_vec().map_err(|_| invalid())?;
        let socket = self.udp(server.is_ipv4()).await?;
        socket.send_to(&raw, endpoint).await?;
        let mut buffer = [0; 4096];
        let (size, from) = socket.recv_from(&mut buffer).await?;
        if from != endpoint {
            return Err(invalid());
        }
        let mut reply = response(&buffer[..size], &request)?;
        if reply.truncated() {
            let mut stream = self.net(server)?.tcp_connect(endpoint).await?;
            stream.write_u16(raw.len() as u16).await?;
            stream.write_all(&raw).await?;
            let mut buffer = vec![0; stream.read_u16().await? as usize];
            stream.read_exact(&mut buffer).await?;
            reply = response(&buffer, &request)?;
            if reply.truncated() {
                return Err(invalid());
            }
        }

        let mut canonical = name;
        for _ in 0..8 {
            let mut alias = None;
            let mut found = Vec::new();
            for record in reply.answers().iter().filter(|r| r.name() == canonical) {
                match record.data() {
                    RData::A(a) if kind == RecordType::A => found.push(IpAddr::V4(a.0)),
                    RData::AAAA(a) if kind == RecordType::AAAA => found.push(IpAddr::V6(a.0)),
                    RData::CNAME(cname) => alias = Some(&cname.0),
                    _ => {}
                }
            }
            if !found.is_empty() {
                return Ok(found);
            }
            let Some(target) = alias else {
                return Ok(found);
            };
            canonical = target;
        }
        Err(invalid())
    }

    async fn records(&self, name: &Name, kind: RecordType) -> Vec<IpAddr> {
        if !self.has_family(kind == RecordType::A) {
            return Vec::new();
        }
        for &server in &self.dns {
            if let Ok(Ok(ips)) =
                timeout(Duration::from_secs(3), self.lookup(server, name, kind)).await
            {
                return ips;
            }
        }
        Vec::new()
    }

    pub async fn resolve(&self, host: &str, port: u16) -> io::Result<Vec<SocketAddr>> {
        if !self.connected() {
            return Err(offline());
        }
        let ips = if let Ok(address) = host.parse::<IpAddr>() {
            vec![address]
        } else {
            let mut name = Name::from_ascii(host).map_err(|_| invalid())?;
            name.set_fqdn(true);
            let (mut ipv4, ipv6) = tokio::join!(
                self.records(&name, RecordType::A),
                self.records(&name, RecordType::AAAA)
            );
            ipv4.extend(ipv6);
            ipv4
        };
        let addrs: Vec<_> = ips
            .into_iter()
            .filter(|ip| {
                self.has_family(ip.is_ipv4())
                    && !ip.is_unspecified()
                    && !ip.is_multicast()
                    && !ip.is_loopback()
            })
            .map(|ip| SocketAddr::new(ip, port))
            .collect();
        if addrs.is_empty() {
            return Err(io::ErrorKind::AddrNotAvailable.into());
        }
        Ok(addrs)
    }
}
