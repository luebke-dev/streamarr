# Streamarr Cloud

The Rust service links one self-hosted installation to a verified OpenID Connect identity, issues temporary coturn credentials and reports relay usage. The operator provides the identity provider, HTTPS ingress, PostgreSQL and a dedicated TURN service. This is a pre-release integration. It does not expose a home server to the internet or handle subscription payments.

## Connect a Streamarr server

1. Set `STREAMARR_CLOUD_URL` to the operator's HTTPS origin in the [Compose environment](../deployment/docker/.env.example). Recreate the backend and use the matching Lightrays and web builds. Without the variable, local Streamarr keeps working independently.
2. As a local superuser open **Admin → Streamarr Cloud**. Choose **Connect server**, then **Sign in**. Sign in with the cloud identity provider, compare the fingerprint with the one in Streamarr and approve within ten minutes.
3. Return to Streamarr and confirm the verified email address. Refresh if the tab did not regain focus. Enabling relay access is a separate choice. Local TURN configuration always takes priority.
4. The local Ed25519 key is stored under `DATA_DIR/secrets/cloud` with file mode 0600. Protect this directory and Compose key backups. Use a single shared persistent directory across backend processes. Other installations can override `STREAMARR_CLOUD_DIR`. Never clone this identity onto a second live server. The Cloud stores the verified email for display while linked and clears it on disconnect. Disconnect before moving to a new identity. A failed disconnect disables future local relay requests and retains the key to retry revocation.

The client requests credentials on launch, join and reconnection. Lightrays checks the session owner and a dedicated scope. WebRTC receives the temporary username and password. The signing secret stays with the operator. New leases require a valid installation signature, an unused nonce and clocks within 60 seconds. Existing credentials expire within an hour. Live renewal during uninterrupted long games still requires validation. Direct play can continue when the cloud is unavailable.

## Run the control API

Build from the repository root with `cargo build --locked --manifest-path cloud/Cargo.toml` or `docker build -f cloud/Containerfile -t streamarr-cloud:local cloud`. Register a confidential authorization-code client with PKCE S256, client secret basic, scopes openid and email, and the exact callback `https://<cloud-host>/callback`. The ID token must include a verified email. The account identifier is the issuer and subject pair.

| Environment variable | Purpose |
| --- | --- |
| DATABASE_URL | Dedicated PostgreSQL database. Use separate migration and runtime roles. |
| PG_CA_FILE | PEM trust roots for PostgreSQL, required outside loopback. Use a hostname covered by the server certificate. |
| CLOUD_ORIGIN | Public HTTPS origin without a trailing slash. |
| OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET | Trusted provider and confidential application. OIDC_CA_FILE optionally adds a private CA. |
| TURN_SERVER | Public DNS name or IPv4 address and listener port, e.g. relay.example.org:3478. |
| TURN_SECRET | Random secret of at least 32 characters shared only with the operator's coturn server. |
| LISTEN | HTTP socket behind HTTPS termination. Defaults to loopback port 8080 outside the container. |

Run `streamarr-cloud migrate` before starting replicas. Run `streamarr-cloud` for the HTTP service. Use encrypted private networking between ingress and the service. Exclude query strings, cookies, headers and request bodies from logs. Apply request rate limits at the ingress, especially on /connect and /callback. Keep /live and /ready internal. Account activation atomically claims one of 100 pilot slots. Re-linking the same account reuses its slot. There is no automatic conversion to paid service.

For Kubernetes, create the application Secret and a ConfigMap with key `ca.crt` as specified in the [chart values](../deployment/helm/streamarr-cloud/values.yaml). Supply an immutable image reference via `helm upgrade --install streamarr-cloud deployment/helm/streamarr-cloud --set-string image="$IMAGE"`. The chart provides the internal API service, probes, disruption budget and at least three replicas on distinct hosts. Plan for 12 PostgreSQL connections per replica plus rolling updates and collectors. External ingress, database failover, backup, TURN redundancy, monitoring and secrets provisioning are operator responsibilities.

## Relay usage

Configure a dedicated coturn instance with `use-auth-secret`, `static-auth-secret`, a realm, correct advertised relay addresses, restricted peer networks, quotas and bandwidth limits. The [coturn manual](https://github.com/coturn/coturn/blob/master/man/man1/turnserver.1) describes REST authentication. Never pass the shared secret to a home server or browser. Use separate infrastructure for self-hosted static TURN credentials.

Run `streamarr-cloud meter` separately with database access, `RELAY_LOG_PATH` pointing to an append-only verbose coturn log, and `RELAY_LOG_ID` identifying that specific log across collector restarts. Polling is every 15 seconds when caught up. Use a fresh ID for every new log file, never truncate in place, and finish the old file with `meter-once` before removing it. Restrict log permissions and retention because raw relay logs can contain addresses. The collector needs no OIDC or TURN secrets.

The collector counts sent-byte deltas on both legs of a relay. Received bytes are excluded. It commits the file offset and monthly increments together. The admin screen shows six UTC months by ingestion time. A delayed import can cross a month boundary. An active collector indicates recent polling by at least one source. Missing logs, interrupted allocations or a failed second source can undercount traffic. Use this estimate for visibility only. Do not bill against it. Direct traffic and separately operated TURN servers are outside this measurement.

## Verification

Run the following with a fresh disposable PostgreSQL database on 127.0.0.1 in `PILOT_TEST_DATABASE_URL`. The integration test applies schema.sql and writes test accounts. It uses the backend Python environment, OpenSSL, stdbuf, turnserver and turnutils_uclient. The test provider and relay run only on loopback. Never copy their settings to a public service.

```sh
cargo test --locked --manifest-path cloud/Cargo.toml
cargo build --locked --manifest-path cloud/Cargo.toml
cloud/target/debug/pilot-check
backend/.venv/bin/python cloud/tests/integration.py
```

Release gates include a real OIDC tenant, multi-zone failover under load, recovery of lost installation keys, end-to-end testing with all game clients, credential refresh during long streams, port exhaustion and matching log formats for each deployed coturn version. See the [availability plan](../docs/plans/cloud-backend.md).
