---
description: Choose what each Coordinator host can do, share media storage and assign Docker GPUs to gaming and transcoding.
---

# Coordinator hosts

A standard [Compose installation](../getting-started/installation.md) includes one Coordinator host. It serves media and starts isolated jobs for analysis and transcoding on the CPU or a GPU. Compose starts two services from one image. They appear as a single host in Streamarr. Helm uses a Kubernetes service account. You can play compatible content without configuring hardware acceleration. Open **Administration → Coordinator** to see the host, available devices and active jobs.

Streamarr authorizes the user and tracks playback. The web proxy retrieves each authorized media file or segment from Coordinator. Keep the Coordinator API private. Clients connect to the usual Streamarr address.

## Choose tasks

With one host, its settings open directly. With several, select a host at the top. The overview shows reachability, the server address and active jobs. Use the pencil by the name to set a display name.

Under **Tasks**, enable the work this host should handle. Choose the GPU next to **Gaming** and **Transcoding** and set a limit for concurrent conversions. Expand **Host rules and FFmpeg** to [limit the output formats and tune this host](transcoding.md#rules-for-one-host). Select **Save** before switching hosts. Changes apply to new work. Existing sessions stay on their current host.

| Task | Work assigned to this host |
| --- | --- |
| File delivery | Direct playback, offline downloads, HLS segments and timeline images |
| Media analysis | Metadata probes, embedded covers, preview sheets and audio fingerprints |
| Transcoding | [Video and audio conversion](transcoding.md) for playback |
| Gaming | [Game containers and WebRTC sessions](game-streaming.md) |

A task needs both permission and an available runtime. Leave at least one reachable host enabled for each task you use. The per-host limit applies to concurrent conversions. Zero uses the runner limit. User and group limits still apply.

## Docker permissions

The installer starts both services automatically. A private Unix socket connects them. There is no new port, key or account to set up.

| Service | Access |
| --- | --- |
| `coordinator` | Management API, streaming, signing key, settings, read-only media and writable cache and temporary files. Gaming adds host networking, a private audio process per game and a socket directory. |
| `coordinator-runtime` | Docker socket, read-only copies of the media, cache and temporary mounts, and the private control socket. Gaming adds read-only access to the session sockets and write access to `apps_state`. No network connection or API signing key. |
| Game | Its home, approved game data, private session sockets and assigned devices. |
| Media job | Its input, job output and selected encoder. No network connection. |

Keep `runtime-control` private to the two services. The launch service checks the requested image, attachments and devices. It still has [control of the Docker daemon](https://docs.docker.com/engine/security/#docker-daemon-attack-surface). Keep its image and configuration under administrator control. For untrusted workloads, use a dedicated machine or VM.

The default Compose files drop all Linux capabilities from the launch service and give the streaming service `DAC_OVERRIDE` for file access and `CHOWN` to assign temporary results and preview directories to the FFmpeg worker. The gaming override adds `CHOWN`, `FOWNER` and `DAC_OVERRIDE` to the launch service for profile and launcher data. With gaming enabled, the streaming service also needs `FOWNER`, `SETUID`, `SETGID` and `KILL` to manage the session directories and audio processes.

For custom storage, mirror each input, cache and temporary path at the same container location in both services. Keep the runtime mounts read-only except for its control volume and the designated writable game data. For game images, custom paths and optional virtual controllers, see [runner configuration](../developer-guide/coordinator.md#docker-runtime).

The installer expects the local system Docker socket. A standalone runner with a [rootless daemon](https://docs.docker.com/engine/security/rootless/) and an explicit socket mount has passed the CPU isolation test. Treat rootless operation as experimental. Check user mappings and directory ownership first. GPU gaming, virtual controllers and the full installer have only been tested with system Docker.

## Give Docker access to a GPU

The guided installer [checks the drivers](../getting-started/overview.md#check-gpu-drivers) and writes selected GPUs to `compose.override.yaml`. Keep that file in `COMPOSE_FILE` when you update. Skip the manual steps below if your cards are already shared or you use CPU playback.

For a manual installation, grant the same selected GPU to `coordinator` and `coordinator-runtime`. The latter checks which devices it may assign to jobs. Keep GPUs out of the Python services. Save one of these examples as `gpu.yaml` next to your Compose file.

=== "AMD or Intel"

    Check `ls -l /dev/dri`. Replace the render node in the example with your device. If a game compositor requires the matching `cardN` node, add just that node to the same list. Add the device's numeric group ID to `group_add` on both services if required.

    ```yaml
    services:
      coordinator:
        devices: &render
          - /dev/dri/renderD128:/dev/dri/renderD128:rw
      coordinator-runtime:
        devices: *render
    ```

=== "NVIDIA"

    Install the driver and [configure NVIDIA Container Toolkit for Docker](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) on the host. Find the UUID with `nvidia-smi -L` and replace `GPU-REPLACE-ME` in this [GPU reservation](https://docs.docker.com/compose/how-tos/gpu-support/).

    ```yaml
    services:
      coordinator:
        environment:
          NVIDIA_DRIVER_CAPABILITIES: compute,video,utility,graphics
        deploy: &gpu
          resources:
            reservations:
              devices:
                - driver: nvidia
                  device_ids: ["GPU-REPLACE-ME"]
                  capabilities: [gpu]
      coordinator-runtime:
        environment:
          NVIDIA_DRIVER_CAPABILITIES: utility
        deploy: *gpu
    ```

    For **gaming**, check that `docker info` lists the `nvidia` runtime. Add the following settings under **both** `coordinator` and `coordinator-runtime`, alongside `environment`. Replace the example paths with those of the selected card. The runtime validates GPU access before it launches each game.

    ```yaml
    runtime: nvidia
    devices:
      - /dev/dri/card1:/dev/dri/card1:rw
      - /dev/dri/renderD129:/dev/dri/renderD129:rw
      - /dev/nvidia0:/dev/nvidia0:rw
      - /dev/nvidiactl:/dev/nvidiactl:rw
    ```

    Match the GPU UUID and `Device Minor` in `/proc/driver/nvidia/gpus/*/information`. A minor of `0` maps to `/dev/nvidia0`. Use the same PCI address to find the DRM nodes in `/sys/bus/pci/devices/<address>/drm/`. Recheck the mapping after hardware changes. [Explicit device mappings](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/troubleshooting.html#containers-losing-access-to-gpus-with-error-failed-to-initialize-nvml-unknown-error) help preserve access when Docker updates a container.

Include the override on every update. For example, set `COMPOSE_FILE=compose.yaml:gpu.yaml` in the project's `.env`. Keep the [game container](../getting-started/installation.md#game-containers) override if you use it.

```bash
docker compose config -q
docker compose up -d --wait --wait-timeout 300
```

Coordinator detects accessible devices and checks encoding and decoding in the background. In **Administration → Coordinator → Graphics devices**, expand a GPU to see its codec results. Setup and the host page refresh pending results automatically. File delivery stays available while a driver is starting. A check confirms a codec on a small synthetic sample. Test your actual resolution, HDR profile and frame rate on the target device.

- **Automatic** picks an available device for the job and can fall back to the CPU.
- **CPU only** requests software processing.
- Pick a specific GPU to reserve another for gaming. Only compatible devices appear for each task. When a pinned card is missing, restore the Docker grant or choose another device. Other eligible hosts can still accept new work.

If the list is empty, check device permissions inside Coordinator and the host driver. Recreate both services after changing Docker device grants, then refresh the page. Changing a task or GPU in the UI takes effect on the next job.

## Add a second host

Mount the same storage on every machine. Each host needs the same media and completed download files, plus read-write access to the shared `temp` and `cache` directories. The filesystem must support cross-host file locking and atomic renames. Use the same numeric file owners, including UID 1001 for generated files. For games, also keep the absolute host paths and game state consistent. Keep each runner's configuration and runtime sockets local.

1. Create a private directory on the new machine and download the runner definition for the same Streamarr version. For the preview, run the following commands once.

    ```bash
    mkdir -m 700 streamarr-runner && cd streamarr-runner
    curl -fsSLo runner.yaml https://streamarr.luebke.dev/runner.yaml
    (umask 077 && set -C && openssl rand -hex 32 > runner.key)
    ```

2. Create `.env` in this directory. Set `DATA_DIR` to the absolute path of the mounted storage. Use the same release's `runner.yaml` and leave `IMAGE_TAG` unset to keep its image digest. If the main server explicitly overrides `IMAGE_TAG`, use the same value here. Set `COMPOSE_FILE=runner.yaml`, adding `:gpu.yaml` if needed.

3. The runner listens on loopback by default. Put a TLS reverse proxy in front of `127.0.0.1:8009` with WebSocket support, or set `RUNNER_BIND` to a private interface address on a trusted network. Restrict access to the Streamarr API, workers and web proxy. All three must resolve and reach the same address.

4. Start Coordinator from this directory.

    ```bash
    docker compose config -q
    docker compose up -d --wait --wait-timeout 120
    ```

5. On the main server, open **Administration → Coordinator → Add host**. Enter the display name, the runner origin such as `https://runner.example.org` and the contents of `runner.key`. Use a unique key per host. Streamarr verifies access and stores the key encrypted. Keep the installation's `SECRET_KEY` and the runner's key in your protected backups.

6. Select the tasks and GPU assignments for the new host. Save, start a playback and check which host receives the job. A newly connected host starts with no tasks selected.

### Run games on an additional host

Before enabling **Gaming**, read the [Docker trust requirements](../getting-started/installation.md#game-containers). On that host, place `gaming.yaml` and `runner-gaming.yaml` next to `runner.yaml`. These files must come from the same version. For the preview, use the following downloads.

```bash
curl -fsSLo gaming.yaml https://streamarr.luebke.dev/gaming.yaml
curl -fsSLo runner-gaming.yaml https://streamarr.luebke.dev/runner-gaming.yaml
```

Set `COMPOSE_FILE=runner.yaml:runner-gaming.yaml:gpu.yaml` and run Compose from the runner directory. Omit `:gpu.yaml` for software rendering. This mode uses host networking. The runner reads `RUNNER_BIND` for its API. Review the [UDP requirements](../getting-started/installation.md#udp-ports-for-gaming), shared game paths and the host's [TURN configuration](../getting-started/installation.md#your-own-turn-server) before testing.

## Maintenance and outages

To drain a host, turn off its tasks and save. Let existing jobs and games finish before removing it. You can always re-enable the built-in host.

File requests can use any available host with file delivery enabled. The worker monitors active HLS conversions. If a host stops during a conversion, the worker can restart the job on another eligible host and keep the player's session. Playback may pause while the new host produces segments. Leave at least two hosts enabled for transcoding and file delivery to test this.

A shared write lock prevents two jobs from overwriting the same playlist. If the original process still holds that lock, the next runner waits for a retry. If a launch times out after it may have started, check the job status before trying again.

Games and their reconnect tickets stay on the original host. Let the player finish before taking that host offline.

## Related guides

- [Versioned game saves for Docker](coordinator-saves.md)
- [Standalone runner settings](../developer-guide/coordinator.md)
- [Coordinator API and metrics](../developer-guide/coordinator-api.md)
