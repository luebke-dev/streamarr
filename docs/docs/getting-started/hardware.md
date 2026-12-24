---
description: Choose a Linux server for Streamarr. Size CPU, memory, GPU, storage and network capacity for direct play, transcoding and game streaming.
---

# Hardware guide

For music, books and compatible movies, try the computer you already have. With **direct play**, your phone, TV or computer decodes the video. The server just sends the file. It can do this without a GPU.

The [Docker Compose server](installation.md) requires **64-bit x86 Linux** (`x86_64` or `amd64`) with the current prebuilt images. ARM64 phones and tablets can still use Streamarr as clients.

## What will you run?

Use these estimates to plan a home server. Actual capacity depends on your files, clients and simultaneous sessions.

| Workload | Suggested starting point |
| --- | --- |
| Music, books and direct play | A mini PC or NAS with a recent 4-core CPU, 8 GB of RAM and an SSD for Streamarr data. |
| Frequent transcoding | 4–8 CPU cores, 16 GB of RAM and a GPU with the right video codecs. Try integrated graphics first. |
| Game streaming | Start with the game's recommended CPU, RAM and GPU for your target resolution. Leave room for Streamarr and video encoding. |
| Multiple players | Budget CPU, RAM and video memory for each running game. You can assign gaming and transcoding to different GPUs or hosts. |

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

Keep the database, artwork and preview caches on an SSD when possible. The guided setup defaults to `/var/lib/streamarr`. Manual Compose defaults to `./data`. You can split the following folders during [installation](installation.md#before-you-confirm). Check free space on the disk that holds Docker images as well. If you have a NAS and a small PC, you can run Streamarr on the PC and mount just the library from the NAS.

- **PostgreSQL and Redis** benefit from low latency. Use local SSD storage for the database and queue. Keep your settings and keys private.
- **Cache and transcoding** can share an SSD. Use a separate fast disk for temporary segments if several people often transcode at once.
- **Usenet and torrents** need space for large transfers and the unpacked files. An SSD speeds up extraction. A large HDD works well for sustained transfers and seeding.
- **Game state** holds runner configuration, game profiles and saves. Keep it on reliable local storage and include it in backups.
- **Library**. Use local disks or a mounted NAS. If you add [more Coordinator hosts](../administration/coordinator.md), make the same media available to each host that needs it.
- **Working space**. Allow for incomplete downloads, unpacking, imported files and temporary video segments. An archive and its extracted files can coexist. Size this space for the largest jobs you run together.
- **Backups**. Use a different disk or mounted NAS and keep a separate copy of the data you need to restore. [Link backups](../administration/link.md) cover the database. Keep your own backup of media and game saves.

## Network and client

Use wired Ethernet for the server when possible. A gigabit connection is a useful starting point for a home network. For remote playback, check the server's **upload** speed and the client's download speed. Add the bitrates of all simultaneous streams and leave room for peaks.

For example, a 25 Mbit/s game stream plus a 10 Mbit/s movie needs at least **35 Mbit/s** before overhead. Playing both remotely for an hour transfers roughly **15.8 GB** of media at those rates. A relay still uses your home upload.

For [game streaming](../administration/game-streaming.md), test one session on the local network first. Check latency, packet loss and whether the client can decode and display your chosen frame rate. Increase resolution or frame rate one step at a time.

[Install the server :material-arrow-right:](installation.md){ .md-button .md-button--primary }
