---
description: Choose a Streamarr client or plan a Linux server for your library, transcoding and games. Compare CPU, GPU, memory, storage and network needs.
---

# Choose your setup

## Someone else runs the server

Ask for the **server address** and either an account or an invitation. Open the address in a browser or enter it in an app. A Streamarr Link account is optional for the administrator. It is separate from the account you use to watch or play.

The user guide explains [how to sign in](../user-guide/account.md) and [where to find your library](../user-guide/dashboard.md).

## Clients

- **Browser**. Open your server URL. The web player uses the formats your browser supports.
- **[Android](../user-guide/android.md)**. Choose a signed APK for the native video and game players, system media controls and offline files.
- **[Desktop](../user-guide/desktop.md)**. Get a Linux or Windows build and check its playback dependencies. Both the desktop and Android apps can [save movies, episodes, music and books offline](../user-guide/devices.md#offline-downloads).
- **Apple platforms**. [iPhone, iPad, Mac and Apple TV builds](https://github.com/luebke-dev/streamarr/blob/main/apps/client/native/apple/README.md) are experimental and have different feature sets.

The guides use English button names. To change the language for your account, open **Settings → Languages**.

## Run your own server

The [guided installation](installation.md) sets up the web app, API, database and background services on **64-bit x86 Linux** (`x86_64` or `amd64`). You bring your own media and any third-party accounts. ARM phones and tablets can connect as clients.

For music, books and compatible movies, try the computer you already have. With **direct play**, your phone, TV or computer decodes the video. The server just sends the file.

## What will you run?

These are starting points for a home server. Size it for the most demanding combination of streams you expect to run at once.

| What you want to do | What to set up | Hardware to start with |
| --- | --- | --- |
| Watch movies and shows, play music or read books | Enable the relevant [libraries](../administration/libraries.md) and [try one local file](quick-start.md). Tag [music](../administration/libraries.md#music) by artist and album. Follow the [books and audiobooks guide](../administration/libraries.md#books-and-audiobooks) for book folders. | A mini PC or NAS with a recent 4-core CPU, 8 GB of RAM and an SSD for Streamarr data. Direct play works without a GPU. |
| Convert video for a client | Configure [transcoding](../administration/transcoding.md) for files the client cannot play directly. | For frequent conversions, try 4–8 CPU cores, 16 GB of RAM and integrated graphics that support your codecs. |
| Stream games | Enable **Games** and configure a [game runner](../administration/game-streaming.md) in Coordinator. | Meet the game's recommended specs for the target resolution, leave room for video encoding and [prefer a local SSD for games](#where-to-install-games). |
| Play together | Use one stream for a [shared game](../user-guide/watch-parties.md) or start separate games for split screens. | A game with built-in multiplayer runs once. Each independent game needs its own CPU, RAM, video memory and encoding capacity. |
| Find missing media | Configure [indexers](../administration/indexers.md), [downloaders](../administration/downloaders.md) and [acquisition rules](../administration/acquisition.md). | Leave [working space](#storage) for simultaneous downloads and extraction. |

To share your library, [set permissions and invite users](../administration/user-management.md). For access outside your home, use [Streamarr Link](../administration/link.md) or an HTTPS reverse proxy. Check the [upload speed](#network-and-client) before adding remote streams.

## Check an existing server

Run these commands on the Linux host from the directory where you plan to install Streamarr.

```bash
uname -m   # CPU architecture
nproc      # Available logical CPUs
free -h    # Total and available RAM
df -h .    # Free space on this filesystem
```

If `uname -m` reports `aarch64`, use an x86-64 machine for the prebuilt server. An ARM NAS can still host the media files.

## When a GPU helps

The same file may play directly on a TV and need conversion in a browser. A container change or audio conversion can leave the video untouched. Resizing video or burning subtitles into the picture requires video encoding.

In Compose, share the GPU with the Coordinator service. It passes the selected device to the media worker. On Kubernetes, the Job uses the same storage node as Coordinator.

For example, converting a 4K HEVC movie to 1080p H.264 uses **HEVC decoding** and **H.264 encoding**. Check both directions. A GPU that supports one may lack the other. The bundled Coordinator host can also run FFmpeg on the CPU.

1. [Give Coordinator access to the GPU](../administration/coordinator.md#give-docker-access-to-a-gpu) if you want acceleration. The guide covers Intel, AMD and NVIDIA.
2. Check the detected codecs in **Administration → Coordinator**. Choose a device separately for gaming and transcoding.
3. Play a representative file on your usual client. Check **Active Sessions** to see whether it plays directly or converts. Try a lower playback quality to test [transcoding](../administration/transcoding.md).
4. Open [Dashboard → System usage](../administration/dashboard.md#system-usage) and watch CPU, RAM and GPU use on that host. Start a second stream if that's how you expect to use it.

### Check GPU drivers

The installer lists supported adapters and asks which ones to share. After you confirm, it tests each selected card in a temporary container using the Coordinator image. The test has no network connection, media mounts or Docker socket. CPU-only installations skip it. The installer leaves your drivers and Docker runtime settings alone.

| Hardware | Prepare on the Linux host | What the container checks |
| --- | --- | --- |
| NVIDIA | Check that `nvidia-smi` lists the card. [Configure NVIDIA Container Toolkit for Docker](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html). | The selected GPU UUID, CUDA initialization, video libraries and a short H.264 encode and decode with synthetic frames. |
| AMD or Intel | Check for a render node with `ls -l /dev/dri/renderD*`. | VA-API access and video profiles on the selected render node. |

NVIDIA's kernel driver runs on the host. The toolkit [makes the matching driver libraries available inside the container](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/docker-specialized.html#driver-capabilities). No separate driver volume is needed.

With game containers enabled, the test also loads the Wayland plugin and transfers three synthetic frames through Vulkan. The check never launches a game.

For **NVIDIA gaming**, the installer selects the NVIDIA runtime so Docker provides the Vulkan driver manifest. Coordinator also selects this runtime for NVIDIA game containers when Docker offers it. Check that the `nvidia_drm` module is loaded with modesetting enabled if the render node is missing. Older Windows games and launchers can require matching 32-bit graphics libraries on the host. A missing 32-bit library triggers a warning.

If a driver check fails, choose GPUs again, decline all cards to continue on the CPU, or stop before the installer writes the project. An H.264 warning alone lets you continue because codec support varies. Check the full list in **Administration → Coordinator**.

To retest after a driver change, use **Check GPU drivers** in the [management menu](../administration/updates.md#manage-a-server) or run this command when the GPU is idle.

```bash
sudo bash /opt/streamarr/streamarr.sh check-gpu
```

Choose the cards to test. The command uses the installed image and leaves running services and device grants unchanged.

## Storage

### How much space do you need?

With a fast internet connection, you can get started with a smaller disk. Set up [on-demand downloads](../administration/acquisition.md) with your own indexers and downloaders. When you press **Play** on a missing movie, TV episode or song, Streamarr looks for a matching release. Some videos can start during the download. Music waits for the selected track to be imported.

Budget for the files you want to keep, such as your favorite albums or series, plus room for your largest simultaneous downloads, extraction and transcoding. For example, unpacking a 20 GB archive into 20 GB of video can briefly take 40 GB before you count the rest of the library. Downloaded files still use space until you remove them or your cleanup rules do.

### Where to store each kind of data

Keep the database, artwork and preview caches on an SSD when possible. The guided setup defaults to `/var/lib/streamarr`. Manual Compose defaults to `./data`. You can split the following folders during [installation](installation.md#before-you-confirm). Check free space on the disk that holds Docker images as well. You can keep movies and shows on a NAS and choose a separate folder for games.

- **PostgreSQL and Redis** benefit from low latency. Use local SSD storage for the database and queue. Keep your settings and keys private.
- **Cache and transcoding** can share an SSD. Use a separate fast disk for temporary segments if several people often transcode at once.
- **Usenet and torrents** need space for large transfers and the unpacked files. An SSD speeds up extraction. A large HDD works well for sustained transfers and seeding.
- **Game state** holds runner configuration, game profiles and saves. Keep it on reliable local storage and include it in backups.
- **Media libraries**. Local disks and mounted NAS shares work well for movies, shows, music and books. If you add [more Coordinator hosts](../administration/coordinator.md), make the same files available to each host that needs them.
- **Working space**. Allow for incomplete downloads, unpacking, imported files and temporary video segments. An archive and its extracted files can coexist. Size this space for the largest jobs you run together.
- **Backups**. Use a different disk or mounted NAS and keep a separate copy of the data you need to restore. [Link backups](../administration/link.md) cover the database. Keep your own backup of media and game saves.

### Where to install games

Use a **local SSD** for game installations on the Coordinator host that runs them. An HDD or a slow network share can increase load times and cause stuttering when you enter a new area.

A **high-speed NAS** can work well if it delivers both high throughput and low latency for small reads. Try loading the same save from the NAS and a local SSD, then follow the same route through the game. If load times are similar and movement stays smooth, the NAS is a good fit. If you use [split screen](../user-guide/watch-parties.md#split-screen), repeat the test with your usual number of games running at once.

## Network and client

Use wired Ethernet for the server when possible. A gigabit connection is a useful starting point for a home network. For remote playback, check the server's **upload** speed and the client's download speed. Add the bitrates of all simultaneous streams and leave room for peaks.

For example, a 25 Mbit/s game stream plus a 10 Mbit/s movie needs at least **35 Mbit/s** before overhead. Playing both remotely for an hour transfers roughly **15.8 GB** of media at those rates. A relay still uses your home upload.

For [game streaming](../administration/game-streaming.md), test one session on the local network first. Check latency, packet loss and whether the client can decode and display your chosen frame rate. Increase resolution or frame rate one step at a time.

[Install the server :material-arrow-right:](installation.md){ .md-button .md-button--primary }
