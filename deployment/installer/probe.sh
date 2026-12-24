#!/usr/bin/env bash
# Run only the driver check. A Compose run would inherit the runner's socket,
# host networking, service keys and media mounts.
probe_device() {
    local image=$1 device=$2 gid
    local -a grant
    if [[ $device =~ ^GPU-[a-fA-F0-9-]+$ ]]; then
        grant=(--gpus "device=$device" --env "NVIDIA_DRIVER_CAPABILITIES=$NVIDIA_CAPS")
        # Restrict the Vulkan test to NVIDIA. Mesa's software driver can
        # otherwise hide a missing NVIDIA driver manifest.
        if $GAMING; then grant+=(--runtime=nvidia --env 'VK_LOADER_DRIVERS_SELECT=*nvidia*'); fi
    elif [[ $device =~ ^/dev/dri/renderD[0-9]+$ ]]; then
        gid=$(stat -Lc %g -- "$device") || return 1
        grant=(--device "$device:$device:rw" --group-add "$gid" --env NVIDIA_VISIBLE_DEVICES=void
            --env 'VK_LOADER_DRIVERS_DISABLE=*lvp*')
    else
        return 1
    fi
    docker run --rm -i --pull=never --network=none --read-only --user=1001:1001 \
        --cap-drop=ALL --security-opt=no-new-privileges --pids-limit=128 \
        --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777 \
        --env HOME=/tmp --env GST_REGISTRY=/tmp/gst.bin --env LD_LIBRARY_PATH=/usr/local/lib \
        "${grant[@]}" --entrypoint timeout "$image" -k 3s 45s python3 -IBu - "$device" "$GAMING" <<'PROBE'
import ctypes
import subprocess
import sys

device, gaming = sys.argv[1:]


def run(*args, optional=False):
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors="replace")
    except OSError as exc:
        raise SystemExit(f"  Cannot run {args[0]} in the Coordinator image: {exc}") from exc
    if result.returncode:
        error = f"  {args[0]} failed: {result.stderr.strip()[-400:]}"
        if optional:
            print(error)
            return None
        raise SystemExit(error)
    return result.stdout


def library(name):
    try:
        return ctypes.CDLL(name)
    except OSError as exc:
        raise SystemExit(f"  Driver library unavailable: {exc}") from exc


if device.startswith("GPU-"):
    cards = run("nvidia-smi", "--query-gpu=uuid,driver_version", "--format=csv,noheader,nounits")
    selected, _, driver = cards.strip().partition(",")
    if selected.strip() != device or not driver.strip() or "\n" in driver:
        raise SystemExit("  Docker did not expose exactly the selected NVIDIA GPU.")
    rc = library("libcuda.so.1").cuInit(0)
    if rc:
        raise SystemExit(f"  CUDA initialization failed (code {rc}). Check the host driver.")
    library("libnvidia-encode.so.1")
    library("libnvcuvid.so.1")
    print(f"  NVIDIA driver {driver.strip()}, CUDA and video libraries available.")
    if gaming == "true":
        library("libEGL_nvidia.so.0")
    # One short end-to-end video sample. Coordinator checks individual codecs
    # with the configured FFmpeg worker after installation.
    sample = ("videotestsrc num-buffers=3 ! video/x-raw,format=NV12,width=320,height=240,"
              "framerate=30/1 ! nvh264enc ! h264parse ! nvh264dec ! fakesink")
    if run("gst-launch-1.0", "-q", *sample.split(), optional=True) is None:
        print("  Warning: H.264 NVENC/NVDEC test failed. Check hardware support and available sessions.")
    else:
        print("  H.264 NVENC and NVDEC passed on three synthetic frames.")
else:
    profiles = run("vainfo", "--display", "drm", "--device", device)
    if "VAProfile" not in profiles:
        raise SystemExit("  The VA-API driver did not report video profiles.")
    print("  VA-API initialized on the selected render node.")

if gaming == "true":
    library("libvulkan.so.1")
    run("gst-inspect-1.0", "waylanddisplaysrc")
    if "/usr/local/lib/gstreamer-1.0/libgstvulkan.so" not in run("gst-inspect-1.0", "vulkandownload"):
        raise SystemExit("  The bundled GStreamer Vulkan plugin did not load. Check the Coordinator image.")
    run("gst-launch-1.0", "-q", "videotestsrc", "num-buffers=3", "!",
        "video/x-raw,format=RGBA,width=320,height=240", "!", "vulkanupload", "!",
        "video/x-raw(memory:VulkanImage)", "!", "vulkandownload", "!", "fakesink")
    print("  Wayland plugin loaded. Vulkan upload and download passed.")
PROBE
}

probe_gpus() {
    local image=$1 i failed=false
    for i in "${!gpu_devices[@]}"; do
        info "Checking ${gpu_names[$i]} in an isolated Coordinator container."
        if ! probe_device "$image" "${gpu_devices[$i]}"; then
            failed=true
            if [[ ${gpu_devices[$i]} == GPU-* ]]; then
                info "Check nvidia-smi and configure the NVIDIA Container Toolkit for Docker."
                info "https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html"
            else
                info "Check the kernel driver, DRM permissions and VA-API support for ${gpu_devices[$i]}."
            fi
        fi
    done
    if $failed; then return 1; fi
}

preflight_gpus() {
    ((${#gpu_devices[@]})) || return 0
    local image
    # Resolve one distinct image. Both Coordinator roles use the same build.
    image=$(asset docker-compose.yml | docker compose -p streamarr-preflight --env-file /dev/null \
        -f - config --images coordinator | grep -E '/streamarr-coordinator[:@]' | sort -u) ||
        fatal "Could not resolve the Coordinator image from the installation bundle."
    [[ $image != *$'\n'* ]] || fatal "Expected one Coordinator image."
    if [[ $image != *@sha256:* ]] || ! docker image inspect "$image" >/dev/null 2>&1; then
        info "Downloading the selected Coordinator image for the GPU check."
        docker pull "$image" || fatal "Could not download Coordinator for the GPU check."
    fi
    while ! probe_gpus "$image"; do
        info "GPU check failed. No project files have been written."
        yes_no "Choose gaming and GPUs again? Decline every GPU for CPU only." ||
            fatal "Installation stopped before starting Streamarr."
        configure_hardware
        storage_overrides
        show_plan
        yes_no "Install Streamarr using this revised configuration?" ||
            fatal "Installation stopped before starting Streamarr."
    done
}

check_installed_gpus() (
    local image
    image=$(docker compose images -q coordinator)
    [[ -n $image && $image != *$'\n'* ]] || fatal "Expected one installed Coordinator image."
    info "Test host GPUs independently of current grants. This does not change the service."
    if yes_no "Include game streaming graphics checks?"; then GAMING=true; fi
    select_gpus "" "Test this GPU?"
    probe_gpus "$image"
)
