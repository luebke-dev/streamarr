//! Set STREAMARR_CHECK_SERVER to the target URL. Optionally set
//! STREAMARR_CHECK_RESOLVE to an IP:port override for split DNS.

use streamarr_desktop_player::profile::ServerAddress;
use streamarr_media_lib::api::{ApiClient, RawBody, RawRequest};

fn main() {
    let url = std::env::var("STREAMARR_CHECK_SERVER").expect("Set STREAMARR_CHECK_SERVER");
    let mut server = ServerAddress::new(url);
    server.resolve_override = std::env::var("STREAMARR_CHECK_RESOLVE").ok();
    let client = ApiClient::new(&server).expect("Client");
    let rt = tokio::runtime::Runtime::new().unwrap();

    let request = RawRequest {
        method: "GET".to_string(),
        path: "/api/auth/status".to_string(),
        base_url: None,
        headers: vec![("Accept".to_string(), "application/json".to_string())],
        body: None,
        timeout_ms: Some(15000),
    };

    let started = std::time::Instant::now();
    match rt.block_on(client.raw_request(&request)) {
        Ok(response) => {
            println!("Dauer:  {:.0?}", started.elapsed());
            println!("Status: {} {}", response.status, response.status_text);
            match response.body {
                RawBody::Text(text) => println!("Body:   {}", &text[..120.min(text.len())]),
                RawBody::Base64(data) => println!("Body:   <{} Bytes base64>", data.len()),
                RawBody::Empty => println!("Body:   <leer>"),
            }
        }
        Err(err) => println!("FEHLER: {err}"),
    }

    // Und die Gegenprobe: ein fremder Host muss abgelehnt werden, damit eine
    // kompromittierte Seite die Zugangsdaten nicht woandershin schicken kann.
    let foreign = RawRequest {
        base_url: Some("https://example.com".to_string()),
        ..request.clone()
    };
    match rt.block_on(client.raw_request(&foreign)) {
        Ok(response) => println!("FREMDER HOST AKZEPTIERT: {}", response.status),
        Err(err) => println!("Fremder Host abgelehnt: {err}"),
    }
}
