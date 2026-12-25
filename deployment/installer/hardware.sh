#!/usr/bin/env bash
add_device() {
    local root=$1 dev=$2 gid
    [[ -c $root$dev && " ${nodes[*]} " != *" $dev "* ]] || return 0
    nodes+=("$dev")
    gid=$(stat -Lc %g -- "$root$dev")
    if [[ $gid != 0 && " ${groups[*]} " != *" $gid "* ]]; then groups+=("$gid"); fi
}

# A driver hook alone can lose its device permissions on a cgroup update.
# Resolve the selected UUID by PCI address, never by enumeration order.
add_nvidia_devices() {
    local root=$1 info="$1/proc/driver/nvidia/gpus/$2/information" uuid=$3
    local field value actual= minor=
    if [[ -r $info ]]; then
        while IFS=: read -r field value; do
            case $field in
                'GPU UUID') actual=${value//[[:space:]]/} ;;
                'Device Minor') minor=${value//[[:space:]]/} ;;
            esac
        done <"$info"
    fi
    if [[ $actual == "$uuid" && $minor =~ ^[0-9]+$ && -c "$root/dev/nvidia$minor" && -c "$root/dev/nvidiactl" ]]; then
        add_device "$root" "/dev/nvidia$minor"
        add_device "$root" /dev/nvidiactl
    else
        info "Could not verify the NVIDIA device nodes for $2. Docker will use the selected UUID only."
    fi
}

check_nvidia_gaming() {
    local render=$1 modeset=$2 libraries
    if [[ -z $render ]]; then
        info "Coordinator needs a DRM render node to offer this card for gaming. Check the nvidia_drm driver."
    fi
    if [[ -r $modeset && $(<"$modeset") != Y ]]; then
        info "Gaming may fail. Check nvidia_drm.modeset=1 and the matching /dev/dri/renderD* node."
    fi
    # Older titles and launchers can require 32-bit OpenGL or Vulkan through Wine.
    if libraries=$(ldconfig -p 2>/dev/null) &&
        ! grep -Eq 'libGLX_nvidia\.so\.0 \(libc6\)|/i[3-6]86[^/]*/libGLX_nvidia\.so\.0' <<<"$libraries"; then
        info "No 32-bit NVIDIA graphics library detected. Older games may need the matching 32-bit driver packages."
    fi
}

# Query the host, not the web client. Match NVIDIA by PCI address so that
# selecting one card never grants the others. Never pass an entire /dev tree.
select_gpus() {
    local root=${1:-} pci address class vendor label render node id name bus runtime
    local prompt=${2:-Let Streamarr use this GPU?}
    local -A uuids=() models=()
    local found=false
    nodes=(); groups=(); nvidia=(); gpu_names=(); gpu_devices=()
    runtime=$(docker info --format '{{json .Runtimes}}' 2>/dev/null || true)
    if command -v nvidia-smi >/dev/null; then
        while IFS=, read -r bus id name; do
            bus=${bus// /}; bus=${bus,,}; bus=${bus: -12}
            id=${id// /}
            [[ $bus =~ ^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$ && $id =~ ^GPU-[a-fA-F0-9-]+$ ]] || continue
            uuids[$bus]=$id
            models[$bus]=${name# }
        done < <(nvidia-smi --query-gpu=pci.bus_id,uuid,name --format=csv,noheader,nounits 2>/dev/null || true)
    fi
    for pci in "$root"/sys/bus/pci/devices/*; do
        [[ -r $pci/class && -r $pci/vendor ]] || continue
        class=$(<"$pci/class")
        [[ $class == 0x03* ]] || continue
        address=${pci##*/}
        vendor=$(<"$pci/vendor")
        case $vendor in
            0x1002) label=AMD ;;
            0x8086) label=Intel ;;
            0x10de) label=NVIDIA ;;
            *) continue ;; # Ignore virtual display adapters.
        esac
        found=true
        name=$(lspci -D -s "$address" 2>/dev/null || true)
        name=${name#*: }
        name=${models[$address]:-${name:-$label}}
        info "$name ($address)"
        render=
        for node in "$pci"/drm/renderD*; do
            [[ ${node##*/} =~ ^renderD[0-9]+$ && -c "$root/dev/dri/${node##*/}" ]] || continue
            render="$root/dev/dri/${node##*/}"
            break
        done
        if [[ $label == NVIDIA ]]; then
            if [[ -z ${uuids[$address]:-} ]]; then
                info "Unavailable. The host driver must list this card in nvidia-smi. Check the driver and loaded kernel module."
                continue
            fi
            if [[ $runtime != *'"nvidia"'* ]]; then
                info "Docker reports no NVIDIA runtime. Check the NVIDIA Container Toolkit for Docker."
                info "The container test will verify access if you select this card."
            fi
        elif [[ -z $render ]]; then
            info "Unavailable. The host driver has no accessible DRM render node."
            continue
        fi
        if yes_no "$prompt"; then
            gpu_names+=("$name ($address)")
            if [[ $label == NVIDIA ]]; then
                if $GAMING; then
                    check_nvidia_gaming "$render" "$root/sys/module/nvidia_drm/parameters/modeset"
                    add_nvidia_devices "$root" "$address" "${uuids[$address]}"
                fi
                nvidia+=("${uuids[$address]}")
                gpu_devices+=("${uuids[$address]}")
            else
                gpu_devices+=("/dev/dri/${render##*/}")
            fi
            if [[ -n $render ]]; then add_device "$root" "/dev/dri/${render##*/}"; fi
            if $GAMING; then
                for node in "$pci"/drm/card*; do
                    if [[ ${node##*/} =~ ^card[0-9]+$ ]]; then add_device "$root" "/dev/dri/${node##*/}"; fi
                done
            fi
        fi
    done
    if ! $found; then info "No Intel, AMD or NVIDIA display adapter detected."; fi
    if ((${#gpu_names[@]} == 0)); then info "No GPU selected. CPU playback and conversion remain available."; fi
}
