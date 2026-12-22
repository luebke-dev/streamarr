---
description: Pair your Streamarr server with Link, check its connection, enable remote access or a game relay, and make encrypted database backups.
---

# Streamarr Link

Link provides optional remote access, a game relay and encrypted database backups. It is free for everyone during the pilot. Self-hosting works independently of Link. You can use any combination of the three services.

## Server owner account

The administrator who connects a server needs a [Streamarr Link account](https://api.streamarr.luebke.dev/account). Public sign-up is currently closed. Existing account holders can sign in. People watching or playing on that server continue to use their usual local or OpenID Connect login.

Each Link account can have one server. Link identifies the owner by the sign-in provider and the unique account ID it issues. Matching email addresses alone never grant access to a server.

## Connect a server

1. Use a trusted local connection. Open **Administration → Streamarr Link**, or choose the **Streamarr Link** step during [initial setup](../getting-started/quick-start.md).
2. Select **Connect server** and **Sign in to Streamarr Link**. Follow the prompts in your browser.
3. Compare the fingerprint with the one displayed on your server. Check the account and approve only if both match.
4. Return to the server. Under **Connection diagnostics**, select **Check connection**. Enable the services you need individually.

The default service address is `https://api.streamarr.luebke.dev`. Only operators of a different control service need to set `STREAMARR_CLOUD_URL` to another HTTPS origin.

## Check or disconnect your server

Open **Administration → Streamarr Link → Manage Link account**. If the local server is unavailable, you can still open the [account page](https://api.streamarr.luebke.dev/account) in a browser. Installations using a different Link provider should open `/account` at that provider’s HTTPS origin.

Compare the displayed fingerprint with the one in **Connection diagnostics**. To remove the connection, expand **Disconnect this server**, select the confirmation box and choose **Disconnect server**. Reopen the account page if the form has been open for more than ten minutes.

Disconnecting stops Link remote access and prevents new relay credentials. Existing relay credentials can remain valid until they expire. Your local users, media and account history stay on the server.

## Remote access

The current Compose stack starts the local gateway automatically. It listens internally on `link-gateway:443`. Set `STREAMARR_LINK_GATEWAY` only to override that destination.

Select **Allow access over the internet** and confirm. When the status reads **Tunnel connected**, open the assigned HTTPS address on a second network. Sign in with an account on your own server. Use the local address for administration. Turning off access closes the current tunnels.

If the tunnel stays pending, check **Connection diagnostics**, the health of the `link-gateway` container, the server's remote access policy and name resolution. If you restrict `ALLOWED_HOSTS`, include the assigned hostname. The gateway requests a certificate on the first visit.

## Relay for games

Enable **Allow the Link relay for games** when a direct game connection fails across networks. Your [own TURN server](../getting-started/installation.md#your-own-turn-server) takes precedence. Direct connections remain available.

**Monthly relay usage (UTC)** shows measured outbound Link relay traffic. A dash means measurements are missing. Check the timestamp before relying on an estimate. Traffic on your local network or a private relay does not count towards this graph.

## Backups via Link

Open the full administration page after finishing setup. Select **Generate key**, then **Save key as file**. Keep the recovery key outside the server. Anyone restoring a backup needs the matching key.

- **Back up now** uploads an encrypted PostgreSQL dump. This can include accounts, credentials, settings, watch history and catalog metadata. Media files are excluded.
- **Enable daily backups** lets the scheduled backup job use a locally stored key. Stopping daily backups removes that local key.
- **Retrieve backup** decrypts the selected dump to the server's backup directory. Protect the downloaded file. Retrieval does not overwrite your running database.

Link keeps the three most recent completed backups, up to 2 GiB per dump. Maintain a separate [deployment snapshot](../getting-started/installation.md#updates-and-recovery), including your installation keys, and separate copies of your media and game data. For a replacement host, follow the [recovery procedure](../getting-started/installation.md#streamarr-link).
