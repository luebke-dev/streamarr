---
description: Pair your Streamarr server with Link, check its connection, enable remote access or a game relay, and make encrypted database backups.
---

# Streamarr Link

Streamarr is free to self-host. Link is optional. Every existing and new Link account automatically gets the full Streamarr Link plan for free until we end the pilot. Its normal feature and usage rules apply. Public registration is closed until email verification is available.

When the pilot ends, accounts switch to **Link Base** for free unless their owners choose a paid plan. Base includes Easy Login for Streamarr apps, Android push notifications and 50 GB of combined relay traffic per registered server per UTC month. The paid **Streamarr Link** plan adds encrypted database backups. Its relay allowance will be announced after the pilot. [Compare plans](https://streamarr.luebke.dev/link/#pricing).

## Server owner account

The administrator who connects a server needs a [Streamarr Link account](https://account.streamarr.luebke.dev/). Choose **Link login** in the website menu to manage it. The account page redirects you to `login.streamarr.luebke.dev` for sign-in. Public sign-up is currently closed.

Each Link account can have one server. Link identifies the owner by the sign-in provider and the unique account ID it issues. Matching email addresses alone never grant access to a server.

## Connect a server

1. Use a trusted local connection. Open **Administration → Streamarr Link**, or choose the **Streamarr Link** step during [initial setup](../getting-started/quick-start.md).
2. Select **Connect server** and **Sign in to Streamarr Link**. Follow the prompts in your browser.
3. Compare the fingerprint with the one displayed on your server. Check the account and approve only if both match.
4. Return to the server. Under **Connection diagnostics**, select **Check connection**. Enable the services you need individually.

The default service address is `https://api.streamarr.luebke.dev`. Only operators of a different control service need to set `STREAMARR_CLOUD_URL` to another HTTPS origin.

## Check or disconnect your server

Open **Administration → Streamarr Link → Manage Link account**. If the local server is unavailable, you can still open the [account page](https://account.streamarr.luebke.dev/) in a browser. Installations using a different Link provider should open `/account` at that provider’s HTTPS origin.

Compare the displayed fingerprint with the one in **Connection diagnostics**. To remove the connection, expand **Disconnect this server**, select the confirmation box and choose **Disconnect server**. Reopen the account page if the form has been open for more than ten minutes.

Disconnecting stops Link remote access, QR sign-in, delivery through the official push bridge and new game relay credentials. Existing credentials can remain valid until they expire. Local users, media and account history stay on the server.

## Easy Login for Streamarr apps

Registering the server enables [QR sign-in](../user-guide/account.md#sign-in-with-a-qr-code) for its local and OpenID Connect users. They do not need individual Link accounts. Remote access and the game relay can stay off. The Link account administration site has its own sign-in and does not accept app QR codes.

The phone approves a short-lived sign-in on your server. Link checks the server registration and can forward an encrypted, single-use message to the new device. Your server checks registration again before issuing a session. If Link is unavailable, users can still sign in directly with the methods configured on the server.

## Remote access

Use the assigned HTTPS address to stream movies, episodes, music and audiobooks. Link relays the encrypted connection back to your server, including playback controls and seeking. Your server still enforces the user's library and playback permissions. Devices that use the local address stay on the local network.

The current Compose stack starts the local gateway automatically. It listens internally on `link-gateway:443`. Set `STREAMARR_LINK_GATEWAY` only to override that destination.

Select **Allow access over the internet** and confirm. When the status reads **Tunnel connected**, open the assigned HTTPS address on a second network. Sign in with an account on your own server. Turning off access closes the current tunnels.

If the tunnel stays pending, check **Connection diagnostics**, the health of the `link-gateway` container, the server's remote access policy and name resolution. If you restrict `ALLOWED_HOSTS`, include the assigned hostname. The gateway requests a certificate on the first visit.

### Administration over Link

By default, administrators use the direct server address for management. The Link relay forwards the encrypted connection to your local HTTPS gateway. Your Streamarr server checks each administrator request separately.

1. On the local network, sign in as an administrator using the server’s direct HTTPS address.
2. Open **Administration → Streamarr Link** and enable remote access.
3. Turn on **Allow administration over Link** and confirm. This grants full administration over the tunnel to all administrators of this server, including existing sessions. Regular accounts keep their existing permissions.

Only a direct connection from the local network can change this switch. Check your trusted proxy settings if the server cannot identify your local connection. Turning off the switch blocks subsequent administrator requests while media access continues. Disabling remote access or disconnecting Link clears the grant. Connecting again requires a new local approval. The first-run assistant stays local.

This option requires the updated server, gateway and client. The original Beta 3 release requires direct access for administration.

## Android push notifications

The [Firebase app](../user-guide/android.md) can receive session updates through the official push bridge once the server is linked. This works even if you leave both relays off. Only the server owner needs a Link account. The Direct Android app uses your server's WebSocket and works independently of Link.

## Relay for games

Enable **Allow the Link relay for games** when a direct game connection fails across networks. Your [own TURN server](../getting-started/installation.md#your-own-turn-server) takes precedence. Direct connections remain available.

## Monthly relay usage

**Monthly relay usage (UTC)** shows six months of outgoing traffic for this server. **HTTPS** includes encrypted media streams and other app traffic over Link. **Games** counts data sent by Link's TURN servers. The total excludes direct connections and your own TURN server. Link stores monthly counters without media titles or individual viewing histories.

A dash means no measurements are available. Counters update in batches. The timestamp shows when a measurement was recorded. Delayed reports can appear in the next month.

After the pilot, Base will pause both relay paths when the total reaches 50 GB (50,000,000,000 bytes). They become available again at 00:00 UTC on the first day of the next month. QR sign-in, push notifications and direct connections remain available throughout.

## Backups via Link

New backups are included during the pilot and will require the paid plan afterwards. You can still retrieve or delete existing backups on Base.

Open the full administration page after finishing setup. Select **Generate key**, then **Save key as file**. Keep the recovery key outside the server. Anyone restoring a backup needs the matching key.

- **Back up now** uploads an encrypted PostgreSQL dump. This can include accounts, credentials, settings, watch history and catalog metadata. Media files are excluded.
- **Enable daily backups** lets the scheduled backup job use a locally stored key. Stopping daily backups removes that local key.
- **Retrieve backup** decrypts the selected dump to the server's backup directory. Protect the downloaded file. Retrieval does not overwrite your running database.

Link keeps the three most recent completed backups, up to 2 GiB per dump. Maintain a separate [deployment snapshot](updates.md), including your installation keys, and separate copies of your media and game data. For a replacement host, follow the [recovery procedure](../getting-started/installation.md#streamarr-link).
