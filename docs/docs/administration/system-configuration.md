---
description: Configure server-wide settings in Streamarr, including public access, storage and scheduled cleanup.
---

# System Settings

Server-wide configuration lives in **Admin → Settings** (`/admin/settings`). Almost everything is stored in the database and edited at runtime — environment variables are only used for connection-level settings such as `DATABASE_URL`, `REDIS_URL`, and `SECRET_KEY` (see the [Installation Guide](../getting-started/installation.md)).

!!! note "Superusers only"
    The admin area requires superuser privileges — see the [Administration Overview](overview.md).

## The Settings page

Use the tabs at the top or the section selector on a phone. You can switch sections without losing unsaved changes. Save each form before leaving the page.

| Section | What it configures |
|---------|--------------------|
| **General** | Site name, public URL, [invitations and friends](../user-guide/friends.md), [subscriptions](membership.md) and protection of favorites during cleanup |
| **Sign-in** | OpenID Connect, local sign-in, user creation, discovery URL, redirect URIs, scopes and client credentials. An empty secret field keeps the existing secret. |
| **Permissions** | Allowed libraries and server-wide limits for playback, game sessions, transcodes, video and audio quality |
| **Automation** | Favorites downloads, upgrades, RSS sync, intervals, batch sizes and concurrency |
| **Backups** | [Export and restore](maintenance.md) settings or database snapshots |

!!! tip "Feature toggles hide UI"
    Disabling subscriptions gives all users unrestricted access and hides membership UI; disabling invites or friends hides those pages entirely.

The automation switches are all **off by default** and require "Protect Favorites from Cleanup" plus the per-user "keep favorites" permission; RSS sync is additionally enabled per indexer → [Indexers](indexers.md). Group- and user-level permissions can never exceed the Global Permission Defaults → [Users & Groups](user-management.md).

## Localization and public URL

- **System locale** (`de-DE` or `en-US`) is chosen in the setup wizard and controls the default metadata language (localized titles and descriptions). It can be changed later via `PUT /api/settings/system`.
- **UI language** is a per-user preference (English/German) → [User Settings](../user-guide/settings.md).
- **Public app URL** is the base for links in outbound emails and OIDC redirects. Set it under **General**. The saved URL takes priority over `APP_URL`. If neither is set, the server falls back to the first CORS origin and logs a warning at startup.

## Branding and theming

Branding is server-driven and applied on every client at app start. There is currently **no admin page** for it — superusers configure it through the REST API:

=== "Configuration — `GET`/`PUT /api/branding/configuration`"

    | Field | Purpose |
    |-------|---------|
    | `server_name` | Branding display name (default `streamarr.media`) |
    | `login_disclaimer` | Text shown on the login page |
    | `logo_url` | Custom logo URL |
    | `custom_css` | Global CSS injected into every client |
    | `splashscreen_enabled` | Toggle the splash screen |
    | `active_theme_id` | Which theme is active |

=== "Themes — `GET`/`PUT /api/branding/themes`"

    Up to 50 themes, each with `id`, `name`, `enabled`, a **`dark`** flag (switches the client into dark or light mode), **`colors`** (Quasar color tokens, applied as `--q-*` CSS variables — e.g. `primary`, `secondary`), **`variables`** (custom `--streamarr-*` CSS variables), and per-theme `custom_css`. Activate one with `PUT /api/branding/themes/active`.

## Notifications

Users receive **in-app notifications** (bell icon). Admins can create them for one user (`POST /api/notifications/admin/send`) or many (`POST /api/notifications/bulk`), optionally with an email copy.

**Outbound providers** forward server events (e.g. `task.failed`, `task.completed`, `library.scan`, `activity.created`) to external services. Supported types: **Webhook**, **Slack**, **Discord**, and **Email**. Providers and their event subscriptions are managed via `GET`/`PUT /api/notifications/admin/settings`; `POST /api/notifications/admin/dispatch-event` sends a test event.

### Email delivery (SMTP)

Verification, password-reset, and notification emails are sent through SMTP, configured by the `email.*` settings keys: `enabled` (default off), `smtp_host`, `smtp_port` (587), `smtp_user`, `smtp_password`, `smtp_use_tls` (on), `smtp_use_ssl` (off), `from_email`, `from_name`, `reply_to`.

!!! warning "No dedicated email settings page"
    Write these keys with the **Restore Settings** box on the Settings page (paste a JSON object such as `{"email.enabled": true, "email.smtp_host": "mail.example.com"}`) or via `POST /api/backups/settings/restore`. Email settings are loaded at startup — restart the backend and worker afterwards.

## Network

Network settings (`GET`/`PUT /api/settings/network`) cover public hostname, bind host/port, HTTPS certificate/key paths, and a remote-access flag; `GET /api/settings/network/runtime` reports the effective configuration and whether a restart is pending. They are API-only — in the standard deployments TLS and external access are handled by the bundled reverse proxy instead → [Deployment Overview](../deployment/overview.md).

## Game runtimes

Open **Admin → Game Runtimes** to inspect the images reported by your Lightrays host. Select an installed image to prepare a runner. If its repository matches exactly one built-in runner, Streamarr suggests the kind, launch profile and state scope even if the image tag differs. Choose these fields manually for a private mirror or an ambiguous match. Environment variables and mounts are never copied by this shortcut.

Use **Per game** for isolated installations. Use **Per user** for games that share a launcher and the same user data. Check the image tag, host paths and any CPU or memory limits before saving. Test a new runner on one game before assigning the rest of the library.

### Vulkan Video

In **Admin → Game Runtimes → Game launch defaults**, enable **Prefer Vulkan Video (experimental)** to try GPU capture and encoding through Vulkan. Save the settings and start a new game. Current sessions keep their original capture path. You can switch back in the same place without restarting the runner.

The list of codecs comes from the runner. At launch, Lightrays verifies the selected GPU, output size and encoders with actual frames. If the check fails, it retries with the existing capture settings before starting the game. Expand a session under **Active playback** to check its capture path.

Try this first at the resolution and frame rate you use. Vulkan can be slower than CUDA on NVIDIA cards, especially on ultrawide displays. The native path currently uses 8-bit SDR. The Vulkan AV1 encoder supports widths up to 4096 pixels. Additional viewers, resized streams and broadcasts use a shared copy in system memory.

## Storage cleanup

A scheduled cleanup job runs **every 6 hours** and removes stale transcode temp files, old download records, orphaned media files, and duplicates. Tune it via `GET`/`PUT /api/settings/storage`:

| Setting | Default | Effect |
|---------|---------|--------|
| `temp_max_age_hours` | 2 | Delete transcode temp files older than this |
| `temp_max_size_gb` | unset | Optional size cap for the temp directory |
| `download_record_max_age_days` | 30 | Prune old download records |
| `cleanup_orphaned_files` | on | Remove media files no longer referenced by the library |
| `cleanup_duplicates` | on | Remove duplicate media files |

Run it on demand as **Full Storage Cleanup** in **Admin → Tasks** (smaller tasks exist for temp files and stale transcoding sessions) → [Maintenance & Backups](maintenance.md). Disk usage per library, downloads, and temp space is shown on the [Dashboard](dashboard.md). Enable **Protect Favorites from Cleanup** on the Settings page to keep favorited media safe from cleanup.
