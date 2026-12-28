---
description: Find the Streamarr administration pages for playback, downloads, libraries, permissions, game runtimes and server maintenance.
---

# Administration

Sign in with an administrator account. Select your initials or profile picture in the toolbar and choose **Administration**, or open `/admin`. The **Home** link returns to your personal library.

For a new server, follow the [setup assistant](../getting-started/quick-start.md). Completing it closes the installer. Make subsequent changes in the administration pages below.

## Check the server

| Menu | Use it to |
| --- | --- |
| [Dashboard](dashboard.md) | Check what is playing, what is downloading and how much of the catalog has files. |
| [Active Sessions](dashboard.md#active-playbacks) | Inspect playback details and stop a media or game session. |
| [Downloads](downloaders.md#monitoring-the-download-queue) | Inspect queued transfers and control the download queue. |
| [System health](monitoring.md) | Review recent resource usage, disks and service checks. |
| [Tasks and Logs](maintenance.md) | Inspect scheduled jobs, run a task or investigate a failure. |

## Manage content

Under **Libraries**, choose [Movies, Shows, Games, Music or Books](libraries.md). Each built-in library has its own options. Set a path that the server container can read before scanning.

| Content | What you control |
| --- | --- |
| [Requests and issues](acquisition.md) | Review requests, investigate reported issues, find missing titles and restore replaced files. |
| [Lists](../user-guide/lists.md) and [Smart Collections](smart-collections.md) | Curate titles or fill lists from rules and sources. |
| [Library poster overlays](smart-collections.md#poster-overlays) | Select badges and artwork templates in each library. |
| Mass Operations | Apply changes to multiple items. Review the selection and take a backup first. |
| [Settings → Banners](banners.md) | Post notices for signed-in users. |

## Manage access

- [Users, Groups and Invites](user-management.md) control who can sign in and what they can use.
- Select an account in **Users** to inspect its [devices and sessions](user-management.md#devices-and-sessions).
- [Subscription Packages and Vouchers](membership.md) appear when subscriptions are enabled.

## Configure services

Manage [runners, launchers and emulator firmware](game-streaming.md#pc-games-and-launch-profiles) under **Libraries → Games**.

In **Playback & Streaming**, open [Coordinator](coordinator.md) for hosts, GPUs and [transcoding settings](transcoding.md), or [Streamarr Link](link.md) for optional hosted services.

In **System**, use [Settings](system-configuration.md) for the server address, sign-in, permissions, automation and backups. [Metadata](plugins.md) supplies catalog information. [Indexers](indexers.md) find releases. [Downloaders](downloaders.md) transfer files. Configure only the services you intend to use.

## Advanced

[Kubernetes with Helm](advanced/helm.md) is experimental and untested on a cluster. The guide covers the migration hook, credentials, storage and a test deployment.
