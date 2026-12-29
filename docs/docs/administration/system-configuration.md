---
description: Set the Streamarr server address, configure OpenID Connect, review access limits, enable automation and transfer settings safely.
---

# System settings

Open **Administration → Settings**. This page affects the whole server. Personal language, playback and controller options are in [your account settings](../user-guide/settings.md).

## General

- **Site name** appears in the application toolbar.
- **Server address** is the origin used for sign-in and invitations. Include the scheme and any nonstandard port. Omit the path. For example, use `https://media.example.org`. Save and try the address from a second device.
- **Public registration** is off by default. Turn it on to show **Register** on the sign-in page and let anyone who can reach the server create an account. Configure email delivery first so new users can verify their addresses.
- **Invitations** controls invitation links separately. To accept only invited users, enable this switch and leave public registration off. The link opens the form directly. Turning invitations off blocks both new invitations and redemption of existing links.
- **Subscriptions** enables subscription plans and payments on supported clients.
- **Friends** is off by default. Signed-in users can find all open [parties](../user-guide/watch-parties.md) for games and videos they can access. Enable it to limit discovery to accepted friends of the host. Existing memberships remain valid. A code lets other users join while library permissions and age limits still apply. Turning Friends off preserves friendships.
- **Keep favorites** protects favorites during automatic cleanup. Automatic downloads have separate switches under **Automation**.

## AI assistant

Use [AI assistant](assistant.md) to connect an optional model endpoint. You can enable translation of missing descriptions and game installation assistance independently. Both start off.

## Banners

Open **Banners** to [schedule a notice](banners.md) for all signed-in users. The **+** button opens the editor. Each banner has its own schedule and active switch.

## Sign-in

Local sign-in and OpenID Connect (OIDC) can coexist. Keep a working local administrator account while testing a new provider.

Streamarr checks the issuer and subject on every OIDC sign-in. Your provider must send a verified email address when creating an account or claiming a preconfigured OIDC-only account. To prepare an account, create it without a password using that address. An existing password account or an account linked to a different identity cannot be claimed by matching its email address. Check the original issuer before changing a provider or its public URL.

1. At your identity provider, register the Streamarr application. For a server at `https://media.example.org`, use `https://media.example.org/api/auth/callback` as the redirect URI. Register the intended post-logout URI too.
2. Open **Sign-in**. Fill in the client ID, secret, discovery URL, redirect URI and post-logout URI. Use the exact values registered at the provider. Scopes are space-separated, for example `openid profile email`.
3. Decide whether to **Create an account on first sign-in**. Enable OpenID Connect and keep **Allow local sign-in** enabled during the test.
4. Choose **Save sign-in settings** and try **Sign In with OIDC** in a private browser window. Check that the resulting account has the intended permissions.

If the provider accepts the login but the browser returns to the wrong host, compare the server address, callback and reverse proxy settings. Use the browser-facing HTTPS host for the redirect.

## Permissions

Set **Allowed Libraries**, streaming limits and video and audio quality limits. **Max Concurrent Streams**, **Max Game Streams** and **Max Concurrent Transcodings** control different resources. Check [user and group permissions](user-management.md) before raising a server limit for one person.

## Automation

Changes to automatic updates save immediately. Enable only the jobs you need.

| Setting | Also check |
| --- | --- |
| **Download favorites automatically** | Enable **Keep favorites** on the server and in user permissions. Configure [indexers](indexers.md) and [downloaders](downloaders.md). |
| **Download better versions of favorites** | Review each library’s quality profile, titles per search and concurrent upgrades. |
| **Check indexers for new releases via RSS** | Enable RSS on the individual indexers too. The interval is in minutes. |
| **Monitor library folders in real time** | Keep a scheduled scan for changes the filesystem watcher could miss. The scan interval is in hours. |

Under **Game sessions**, enable **Notify on Android after inactivity**, set the minutes without input and select **Save**. This applies to all hosts. Each player receives one reminder per idle period. Input from any connected device counts and the game keeps running.

Adjust [request limits, issue actions and imports](acquisition.md) in this section. Review individual cases in **Requests** or **Issues**. For naming rules, paths and on-demand settings, open the relevant [library](libraries.md).

## Backups

**Export settings** and **Export database** produce JSON for transferring settings or selected records. Keep exports private. For complete recovery, see [Maintenance and backups](maintenance.md).

!!! warning "Choose the correct restore action"
    **Check database only** previews database changes. **Apply settings** saves immediately. Leave **Skip redacted credentials** selected and **Delete missing rows** off for a routine transfer. Make a separate backup before writing to a live server.

## Proxy trust

Standalone API processes use the direct connection address. Compose and Helm trust one hop from the bundled frontend proxy. The same address controls login limits, remote access and WebSocket sessions.

If you put an additional reverse proxy in front, set `TRUSTED_PROXY_COUNT` to the total number of hops (usually `2`) and add only that proxy's source address or narrow CIDR to `TRUSTED_PROXY_IPS`. Use commas between addresses. Helm exposes `backend.proxy.trustedHops` and `backend.proxy.trustedIPs`. Keep the API private and have each proxy append the address of the connection it receives. Never trust a client subnet. A custom Uvicorn command must specify `--no-proxy-headers --no-access-log` so the application can check the original peer.

## Other configuration

- Configure [metadata providers](plugins.md), [transcoding](transcoding.md), [game launch defaults and TURN](game-streaming.md) and [Streamarr Link](link.md) on their own pages.
- Browser alerts use the toolbar bell. Native apps use [system notifications](../user-guide/devices.md#notifications). See [Android push](../developer-guide/android-push.md) for transport options.
- Mail delivery requires an SMTP service. The server settings include `email.enabled`, `email.smtp_host`, `email.smtp_port`, `email.smtp_user`, `email.smtp_password`, `email.smtp_use_tls`, `email.smtp_use_ssl` and `email.from_email`. These are server settings keys. Use a protected settings transfer and verify password-reset delivery with a test account.
