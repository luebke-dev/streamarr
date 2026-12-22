#!/usr/bin/env bash
add_device() {
    local dev=$1 gid
    [[ -c $dev ]] || return 0
    nodes+=("/dev/dri/${dev##*/}")
    gid=$(stat -Lc %g -- "$dev")
    if [[ $gid != 0 && " ${groups[*]} " != *" $gid "* ]]; then groups+=("$gid"); fi
}

# Query the host, not the web client. Match NVIDIA by PCI address so that
# selecting one card never grants the others. Never pass an entire /dev tree.
select_gpus() {
    local root=${1:-} pci address class vendor label render node id name bus runtime
    local -A uuids=() models=()
    local found=false
    nodes=(); groups=(); nvidia=(); gpu_names=()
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
            if [[ -z ${uuids[$address]:-} || $runtime != *'"nvidia"'* ]]; then
                info "Unavailable. Check the NVIDIA driver, Docker access and NVIDIA Container Toolkit."
                continue
            fi
        elif [[ -z $render ]]; then
            info "Unavailable. The host driver has no accessible DRM render node."
            continue
        fi
        if yes_no "Let Streamarr use this GPU?"; then
            gpu_names+=("$name ($address)")
            if [[ $label == NVIDIA ]]; then nvidia+=("${uuids[$address]}"); fi
            if [[ -n $render ]]; then add_device "$render"; fi
            if $GAMING; then
                for node in "$pci"/drm/card*; do
                    if [[ ${node##*/} =~ ^card[0-9]+$ ]]; then add_device "$root/dev/dri/${node##*/}"; fi
                done
            fi
        fi
    done
    if ! $found; then info "No Intel, AMD or NVIDIA display adapter detected."; fi
    if ((${#gpu_names[@]} == 0)); then info "No GPU shared. CPU playback and conversion remain available."; fi
}
