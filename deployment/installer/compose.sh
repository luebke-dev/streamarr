#!/usr/bin/env bash
# Compose merges mounts by container destination. Reuse its init service for
# all newly selected storage so the backend, worker and Coordinator agree.
mount_at() {
    local service=$1 src=$2 target=$3 ro=$4 kind=$5
    local line
    printf -v line "      - type: bind\n        source: '%s'\n        target: %s\n        read_only: %s\n        bind:\n          create_host_path: false\n" "$src" "$target" "$ro"
    if [[ $kind == state ]]; then line+="          selinux: z"$'\n'; fi
    volumes[$service]+=$line
}

setting() {
    local service=$1 key=$2 value=$3
    envs[$service]+="      $key: '$value'"$'\n'
}

storage_overrides() {
    local key value service role src ro
    volumes=(); envs=()
    if [[ $PROXY_MODE == certificate ]]; then
        mount_at link-gateway "$CERT_FILE" /run/streamarr-cert.pem true cert
        mount_at link-gateway "$KEY_FILE" /run/streamarr-key.pem true cert
    fi
    for key in postgres redis cache temp backups; do
        value=${paths[$key]}
        [[ $value != "$STATE_ROOT/$key" ]] || continue
        mount_at init "$value" "/state/$key" false state
        case $key in
            postgres) mount_at db "$value" /var/lib/postgresql/data false state ;;
            redis) mount_at redis "$value" /data false state ;;
            *)
                for service in backend worker coordinator; do
                    if [[ $key == backups && $service == coordinator ]]; then continue; fi
                    mount_at "$service" "$value" "/$key" false state
                done
                if [[ $key != backups ]]; then mount_at coordinator-runtime "$value" "/$key" true state; fi
                ;;
        esac
    done
    if [[ ${paths[runner]} != "$STATE_ROOT/coordinator/state" ]]; then
        value=${paths[runner]}
        mount_at init "$value" /state/coordinator/state false state
        mount_at coordinator "$value" /state/coordinator false state
        for service in backend worker; do mount_at "$service" "$value" /state/coordinator true state; done
        if $GAMING; then
            mount_at coordinator-runtime "$value/apps_state" /state/coordinator/apps_state false state
        fi
    fi
    for role in usenet torrent; do
        src=${paths[$role]}
        if [[ $src != "$STATE_ROOT/$role/downloads" ]]; then
            mount_at init "$src" "/state/$role/downloads" false state
            mount_at "$role-downloader" "$src" /downloads false state
            for service in backend worker; do mount_at "$service" "$src" "/$role-downloads" false state; done
            for service in coordinator coordinator-runtime; do mount_at "$service" "$src" "/$role-downloads" true state; done
        fi
    done
    for key in "${LIBRARIES[@]}"; do
        value=${paths[$key]}
        [[ $value != "$STATE_ROOT/library/$key" ]] || continue
        ro=false
        if [[ -d $value ]] && $READ_ONLY; then ro=true; fi
        for service in backend worker; do
            mount_at "$service" "$value" "/library/$key" "$ro" library
            if [[ $key == games ]]; then setting "$service" COORDINATOR_GAMES_LIBRARY_HOST "$value"; fi
        done
        for service in coordinator coordinator-runtime; do
            mount_at "$service" "$value" "/library/$key" true library
            if $GAMING && [[ $key == games ]]; then setting "$service" COORDINATOR_ALLOWED_MOUNT_PREFIXES "$value"; fi
        done
    done
    if ((${#nvidia[@]})); then
        setting coordinator NVIDIA_DRIVER_CAPABILITIES "$NVIDIA_CAPS"
        setting coordinator-runtime NVIDIA_DRIVER_CAPABILITIES "utility"
    fi
}

has_override() {
    managed_proxy || ((${#volumes[@]} || ${#nodes[@]} || ${#nvidia[@]}))
}

write_override() {
    local service
    printf '%s\n' '# Host-specific paths and GPUs. Keep this file when updating the base Compose file.' 'services:'
    for service in init db redis backend worker usenet-downloader torrent-downloader coordinator coordinator-runtime; do
        if [[ -z ${volumes[$service]:-} && -z ${envs[$service]:-} ]]; then
            [[ $service == coordinator* && ${#nodes[@]} -gt 0 ]] || continue
        fi
        printf '  %s:\n' "$service"
        if [[ -n ${volumes[$service]:-} ]]; then printf '    volumes:\n%s' "${volumes[$service]}"; fi
        if [[ -n ${envs[$service]:-} ]]; then printf '    environment:\n%s' "${envs[$service]}"; fi
        if [[ $service == coordinator* ]]; then write_gpu_grants; fi
    done
    if managed_proxy; then write_proxy; fi
}

# Both sides resolve the same selected GPUs. Only the coordinator needs
# graphics libraries. The broker opens the device nodes to validate each job.
write_gpu_grants() {
    if ((${#nodes[@]})); then
        printf '    devices:\n'
        local node
        for node in "${nodes[@]}"; do printf '      - %s:%s:rw\n' "$node" "$node"; done
    fi
    if ((${#groups[@]})); then printf "    group_add:\n"; printf "      - '%s'\n" "${groups[@]}"; fi
    if ((${#nvidia[@]})); then
        # A plain GPU request can provide NVENC without the Vulkan driver manifest.
        if $GAMING; then printf '    runtime: nvidia\n'; fi
        cat <<'YAML'
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              capabilities: [gpu]
              device_ids:
YAML
        printf "                - '%s'\n" "${nvidia[@]}"
    fi
}

write_env_file() (
    umask 077
    set -C
    local files=compose.yaml
    if $GAMING; then files+=:gaming.yaml; fi
    if has_override; then files+=":$override"; fi
    {
        printf 'DATA_DIR=%s\nFRONTEND_PORT=%s\nFRONTEND_BIND=127.0.0.1\n' "$STATE_ROOT" "$WEB_PORT"
        if [[ $PROXY_MODE != local ]]; then printf 'APP_URL=https://%s\n' "$DOMAIN"; fi
        if [[ $files != compose.yaml ]]; then printf 'COMPOSE_FILE=%s\n' "$files"; fi
        if [[ -n ${IMAGE_TAG:-} ]]; then printf 'IMAGE_TAG=%s\n' "$IMAGE_TAG"; fi
        if $GAMING && $VALVE_SANDBOX; then printf 'COORDINATOR_VALVE_SANDBOX=apparmor\n'; fi
        if $ENABLE_ELASTICSEARCH; then printf 'COMPOSE_PROFILES=search\n'; fi
    } > "$INSTALL_DIR/.env"
)

write_docker_compose() (
    set -C
    local file dest
    for dest in compose.yaml gaming.yaml runner.yaml runner-gaming.yaml streamarr.sh .env "$override"; do
        [[ ! -e $INSTALL_DIR/$dest && ! -L $INSTALL_DIR/$dest ]] ||
            fatal "Refusing to overwrite $INSTALL_DIR/$dest"
    done
    for file in "${ASSETS[@]}"; do
        dest=$file
        if [[ $file == docker-compose.yml ]]; then dest=compose.yaml; fi
        asset "$file" > "$INSTALL_DIR/$dest"
    done
    if [[ -f $SCRIPT_PATH ]]; then
        bundle > "$INSTALL_DIR/streamarr.sh"
        chmod 0755 "$INSTALL_DIR/streamarr.sh"
    fi
    if has_override; then write_override > "$INSTALL_DIR/$override"; fi
)

prepare_storage() {
    local key dir
    mkdir -p -- "$STATE_ROOT"
    if managed_proxy; then
        mkdir -m 700 -- "$STATE_ROOT/proxy-runtime"
        chown -h 1001:1001 -- "$STATE_ROOT/proxy-runtime"
    fi
    if $GAMING && [[ ${paths[runner]} != "$STATE_ROOT/coordinator/state" ]]; then
        [[ ! -L ${paths[runner]}/apps_state ]] || fatal "The application state directory cannot be a symbolic link."
        mkdir -p -- "${paths[runner]}/apps_state"
    fi
    for key in "${STORES[@]}"; do
        dir=${paths[$key]}
        # Default directories are initialized by Compose itself.
        if [[ $dir != "$STATE_ROOT/"* ]]; then mkdir -p -- "$dir"; fi
    done
    for key in "${LIBRARIES[@]}"; do
        dir=${paths[$key]}
        if [[ $dir != "$STATE_ROOT/"* && ! -d $dir ]]; then
            mkdir -p -- "$(dirname -- "$dir")"
            mkdir -- "$dir"
            chown -h 1001:1001 -- "$dir"
        fi
    done
}
