#!/usr/bin/env bash
# Streamarr for Linux. Run --help for installation and management commands.
# The website embeds the unmodified Compose files from this checkout with --bundle.
set -euo pipefail

SCRIPT_PATH=''
SCRIPT_DIR=''
if [[ -n ${BASH_SOURCE[0]:-} ]]; then
    SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
    SCRIPT_PATH="$SCRIPT_DIR/${BASH_SOURCE[0]##*/}"
fi
ASSETS=(docker-compose.yml gaming.yaml runner.yaml runner-gaming.yaml)
INSTALL_DIR=/opt/streamarr
STATE_ROOT=/var/lib/streamarr
WEB_PORT=3000
GAMING=false
VALVE_SANDBOX=false
PROXY_MODE=local
DOMAIN=
CERT_FILE=
KEY_FILE=
DRY_RUN=false
READ_ONLY=true
INSTALL_DOCKER=false
ENABLE_ELASTICSEARCH=false
LIBRARIES=(movies shows music books games)
STORES=(postgres redis cache temp usenet torrent runner backups)
declare -A paths=() volumes=() envs=()
declare -a nodes=() groups=() nvidia=() gpu_names=() gpu_devices=()
NVIDIA_CAPS=compute,video,utility,graphics
override=compose.override.yaml

fatal() { printf 'Error: %s\n' "$*" >&2; exit 1; }
info() { printf '  %s\n' "$*"; }
heading() { printf '\n%s\n' "$*"; }

source "$SCRIPT_DIR/installer/bundle.sh"

asset() {
    case "$1" in
        # BUNDLED_ASSETS
        *) cat -- "$SCRIPT_DIR/docker/$1" ;;
    esac
}

ask() {
    local prompt=$1 default=$2 input
    printf '  %s [%s]: ' "$prompt" "$default" >&2
    IFS= read -r input || fatal "Input ended. Run the installer in an interactive terminal."
    printf -v "$3" '%s' "${input:-$default}"
}

yes_no() {
    local answer
    while true; do
        ask "$1" "${2:-n}" answer
        case "${answer,,}" in
            y|yes|j|ja) return 0 ;;
            n|no|nein) return 1 ;;
            *) info "Enter y or n." ;;
        esac
    done
}

source "$SCRIPT_DIR/installer/storage.sh"

source "$SCRIPT_DIR/installer/hardware.sh"
source "$SCRIPT_DIR/installer/sandbox.sh"

source "$SCRIPT_DIR/installer/probe.sh"

source "$SCRIPT_DIR/installer/network.sh"

source "$SCRIPT_DIR/installer/snapshot.sh"
source "$SCRIPT_DIR/installer/manager.sh"

configure_hardware() {
    heading "3/5  Hardware"
    info "Only Coordinator receives GPU access. Assign playback or gaming tasks in the browser."
    info "Launching games requires host networking and access to the selected games folder."
    GAMING=false
    if yes_no "Enable game containers on this trusted host?"; then GAMING=true; fi
    select_gpus
    configure_valve_profile
}

configure() {
    configure_storage
    configure_hardware
    configure_network
    validate_configuration
}

source "$SCRIPT_DIR/installer/compose.sh"

show_plan() {
    local key value mode
    heading "5/5  Review before installation"
    info "Compose      $INSTALL_DIR"
    info "Settings     $STATE_ROOT"
    info "Elasticsearch: $ENABLE_ELASTICSEARCH"
    for key in "${STORES[@]}"; do storage_info "${paths[$key]}" "${key^}"; done
    for key in "${LIBRARIES[@]}"; do
        value=${paths[$key]}
        mode='new, writable'
        if [[ -d $value ]]; then mode=writable; if $READ_ONLY; then mode=read-only; fi; fi
        printf '  %-13s %s -> /library/%s (%s)\n' "${key^}" "$value" "$key" "$mode"
    done
    for value in "${gpu_names[@]}"; do info "Selected GPU $value"; done
    if ((${#gpu_names[@]}==0)); then
        info "CPU only"
    else
        info "After confirmation, test each selected GPU in the Coordinator image before writing the project."
        info "The tests use synthetic data, with no network, media folders or Docker socket."
    fi
    connection_info
    info "Web setup    $(setup_url)"
    info "Docker game containers: $GAMING. Only the networkless coordinator-runtime service gets the Docker socket."
    info "Socket access gives Coordinator control of Docker on this host."
    if $VALVE_SANDBOX; then info "Install and load /etc/apparmor.d/streamarr-steam for eligible game containers only."; fi
    if $INSTALL_DOCKER; then info "Docker Engine and Compose will be installed and enabled."; fi
}

check_ports() {
    local port listeners
    local -a ports=("$WEB_PORT")
    if managed_proxy; then ports+=(443); fi
    if [[ $PROXY_MODE == letsencrypt ]]; then ports+=(80); fi
    if command -v ss >/dev/null; then
        for port in "${ports[@]}"; do
            listeners=$(ss -H -ltn "sport = :$port")
            [[ -z $listeners ]] || fatal "TCP port $port is already in use. Choose another web port or use your existing proxy."
        done
    fi
}

source "$SCRIPT_DIR/installer/engine.sh"

start_services() {
    cd "$INSTALL_DIR"
    docker compose config -q
    local project existing
    project=$(docker compose config | sed -n 's/^name: //p')
    [[ $project =~ ^[a-z0-9][a-z0-9_-]*$ ]] || fatal "Choose an install directory with a valid Compose project name."
    existing=$(docker ps --all -q --filter "label=com.docker.compose.project=$project")
    [[ -z $existing ]] ||
        fatal "The Compose project $project already exists. Its containers have been left untouched."
    prepare_storage
    info "Downloading the pinned images and starting Streamarr. First startup may take several minutes."
    docker compose pull
    docker compose up -d --wait --wait-timeout 300
    local status
    status=$(curl -qfsS --noproxy '*' --max-time 10 "http://127.0.0.1:$WEB_PORT/api/install/status")
    [[ $status =~ \"installed\"[[:space:]]*:[[:space:]]*false && $status =~ \"has_users\"[[:space:]]*:[[:space:]]*false ]] ||
        fatal "Expected an unconfigured server. No first-admin key was issued."
}

setup_systemd() {
    if [[ ! -d /run/systemd/system ]] || ! command -v systemctl >/dev/null; then return; fi
    local docker_path
    docker_path=$(command -v docker)
    (set -C; cat > /etc/systemd/system/streamarr.service <<EOF
[Unit]
Description=Streamarr
After=docker.service remote-fs.target
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=$INSTALL_DIR
ExecStart=$docker_path compose up -d --wait --wait-timeout 300
ExecStop=$docker_path compose stop
TimeoutStartSec=360

[Install]
WantedBy=multi-user.target
EOF
    )
    systemctl daemon-reload
    systemctl enable streamarr.service
}

setup_url() {
    if [[ $PROXY_MODE == local ]]; then
        printf 'http://localhost:%s/install' "$WEB_PORT"
    else
        printf 'https://%s/install' "$DOMAIN"
    fi
}

print_summary() {
    local port=$WEB_PORT
    heading "Streamarr is running"
    info "Open $(setup_url)"
    if [[ $PROXY_MODE == local ]]; then
        info "Using SSH? From your computer, run ssh -N -L $port:127.0.0.1:$port user@server and open the same URL."
    elif [[ $PROXY_MODE == external ]]; then
        info "Configure your reverse proxy to reach http://127.0.0.1:$port and forward WebSockets."
    elif [[ $PROXY_MODE == letsencrypt ]]; then
        info "Allow a few minutes for HTTPS. If it fails, check DNS, TCP ports 80/443 and docker compose logs link-gateway."
    fi
    info "Paste the setup key into the browser to create the first administrator. It expires in 30 minutes."
    if [[ -f $SCRIPT_PATH ]]; then
        printf '  Manage this server with sudo bash %q\n' "$INSTALL_DIR/streamarr.sh"
        printf '  For a replacement key, run sudo bash %q setup-key\n' "$INSTALL_DIR/streamarr.sh"
    else
        info "Save the script as streamarr.sh and run it with --dir to manage this server."
        info "To get a replacement key, run these commands on the server:"
        printf '    cd %q\n    sudo docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key\n' "$INSTALL_DIR"
    fi
    if [[ -t 1 ]]; then
        issue_setup_key
    else
        info "Output is redirected. Run the command above in a terminal to display the key privately."
    fi
}

install_streamarr() {
    [[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || fatal "The prebuilt images require Linux on x86-64."
    unset COORDINATOR_VALVE_SANDBOX COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_PROFILES COMPOSE_PROJECT_NAME COMPOSE_PATH_SEPARATOR FRONTEND_BIND FRONTEND_PORT DATA_DIR APP_URL REGISTRY
    heading "Streamarr · Guided installation"
    info "One server. Endless entertainment."
    info "Use Enter to accept a default. Review everything before any changes are made."
    if ! $DRY_RUN; then
        ((EUID == 0)) || fatal "Run with sudo, or use --dry-run to preview the installation."
        command -v curl >/dev/null || fatal "Install curl first."
        if [[ -e /etc/systemd/system/streamarr.service || -L /etc/systemd/system/streamarr.service ]]; then
            fatal "An existing Streamarr service was found. Specify --dir PATH to manage it."
        fi
        offer_docker
    fi
    configure
    storage_overrides
    show_plan
    if $DRY_RUN; then
        info "Preview complete. No files, containers or services were changed."
        return
    fi
    yes_no "Install Streamarr using this configuration?" || { info "Cancelled. Nothing was changed."; return; }
    check_ports
    if $INSTALL_DOCKER; then install_docker; fi
    preflight_gpus
    validate_configuration
    if $VALVE_SANDBOX; then install_valve_profile; fi
    mkdir -p -- "$INSTALL_DIR"
    write_docker_compose
    write_env_file
    start_services
    setup_systemd
    print_summary
}

usage() {
    cat <<'HELP'
Streamarr for Linux
  sudo bash streamarr.sh                    Install or manage this server
  bash streamarr.sh --dry-run               Review a fresh install without changes
  sudo bash streamarr.sh --dir PATH         Manage a trusted Compose project
  sudo bash streamarr.sh [--dir PATH] COMMAND

  status | start | stop | restart           Show or control services
  check-gpu                                 Test selected GPUs in the installed runner image
  install-valve-profile                     Install the bundled Steam AppArmor policy on this host
  backup                                    Save the database, keys and configuration
  update                                    Back up, pull configured images and start
  setup-key                                 Issue a private, 30-minute first-admin key
  fetch-link SNAPSHOT                       Retrieve a Link dump from a trusted snapshot
  restore SNAPSHOT [LINK_DUMP]              Restore into a fresh destination only

Explicit commands run directly. Run without a command for confirmation prompts.
The tool never deletes volumes or reinstalls an existing project.
HELP
}

main() {
    local target='' command=''
    case ${1:-} in
        -h|--help) usage; return ;;
        --bundle) shift; bundle "$@"; return ;;
        install-valve-profile)
            (($# == 1)) || fatal "Unexpected argument. Use --help."
            install_valve_profile
            info "Set COORDINATOR_VALVE_SANDBOX=apparmor in your gaming project's .env and recreate coordinator-runtime."
            info "Select the allowed launches under Administration → Coordinator → Gaming."
            return ;;

        --dry-run) DRY_RUN=true; shift ;;
        --dir) target=${2:?Supply the path to your existing Streamarr directory}; shift 2 ;;
    esac
    if (($#)); then
        command=$1; shift
        if $DRY_RUN; then fatal "Use --dry-run by itself."; fi
        case "$command" in
            status|start|stop|restart|backup|update|setup-key|check-gpu) (($# == 0)) || fatal "Unexpected argument. Use --help." ;;
            fetch-link) (($# == 1)) || fatal "Specify a trusted snapshot directory." ;;
            restore) (($# >= 1 && $# <= 2)) || fatal "Specify a trusted snapshot directory and optional Link dump." ;;
            *) fatal "Unknown command '$command'. Use --help." ;;
        esac
    fi
    if ! $DRY_RUN; then
        if [[ -z $target ]]; then target=$(find_installation); fi
        if [[ -n $target ]]; then
            manage "$target" "$command" "$@"
            return
        fi
        [[ -z $command ]] || fatal "Cannot find Streamarr. Specify --dir PATH before the command."
    fi
    install_streamarr
}

if [[ -z ${BASH_SOURCE[0]:-} ]]; then
    # In a pipeline stdin contains shell source. Prompts must read the terminal.
    main "$@" </dev/tty
elif [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi
