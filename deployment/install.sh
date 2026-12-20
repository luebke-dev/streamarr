#!/usr/bin/env bash
# =============================================================================
# Streamarr installer
# "Your media, your rules."
#
# Supported: Debian 12+, Ubuntu 22.04+, Fedora 39+, RHEL/CentOS 9+
# Usage:     sudo bash deployment/install.sh     (from a checkout of the repo)
# =============================================================================
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
STREAMARR_VERSION=$(cat "$SCRIPT_DIR/../VERSION")
INSTALL_DIR="/opt/streamarr"
DATA_DIR="/var/lib/streamarr"
COMPOSE_FILE="docker-compose.yml"
ENV_FILE=".env"

# Default ports
FRONTEND_PORT=3000
SABNZBD_PORT=8080
LIGHTRAYS_PORT=8009

# Optional services (disabled by default)
ENABLE_SABNZBD=false
ENABLE_LIGHTRAYS=false
ENABLE_ELASTICSEARCH=false

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
PURPLE='\033[0;35m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color
BOLD='\033[1m'

# ─── Helpers ──────────────────────────────────────────────────────────────────

banner() {
    echo -e "${PURPLE}${BOLD}"
    cat << 'BANNER'

    ____                   __             __  ___         ___
   / __ \__  ___________ _/ /____        /  |/  /__  ____/ (_)___ _
  / /_/ / / / / ___/ __ `/ __/ _ \      / /|_/ / _ \/ __  / / __ `/
 / ____/ /_/ / /  / /_/ / /_/  __/  _  / /  / /  __/ /_/ / / /_/ /
/_/    \__, /_/   \__,_/\__/\___/  (_)/_/  /_/\___/\__,_/_/\__,_/
      /____/
                     Your media, your rules.

BANNER
    echo -e "${NC}"
    echo -e "  ${CYAN}Installer v${STREAMARR_VERSION}${NC}"
    echo ""
}

info()    { echo -e "${BLUE}[INFO]${NC}  $*"; }
success() { echo -e "${GREEN}[OK]${NC}    $*"; }
warn()    { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error()   { echo -e "${RED}[ERROR]${NC} $*"; }
fatal()   { error "$*"; exit 1; }

ask() {
    local prompt="$1" default="$2" var="$3"
    local input
    echo -ne "${CYAN}? ${NC}${prompt} ${YELLOW}[${default}]${NC}: "
    read -r input
    printf -v "$var" '%s' "${input:-$default}"
}

ask_yn() {
    local prompt="$1" default="$2"
    local input
    echo -ne "${CYAN}? ${NC}${prompt} ${YELLOW}[${default}]${NC}: "
    read -r input
    input="${input:-$default}"
    [[ "${input,,}" =~ ^(y|yes)$ ]]
}

# ─── OS Detection ─────────────────────────────────────────────────────────────

detect_os() {
    if [[ ! -f /etc/os-release ]]; then
        fatal "Cannot detect OS. /etc/os-release not found."
    fi

    . /etc/os-release

    case "$ID" in
        debian|ubuntu|pop|linuxmint|elementary)
            DISTRO_FAMILY="debian"
            DISTRO_NAME="$PRETTY_NAME"
            ;;
        fedora)
            DISTRO_FAMILY="fedora"
            DISTRO_NAME="$PRETTY_NAME"
            ;;
        centos|rhel|rocky|almalinux)
            DISTRO_FAMILY="rhel"
            DISTRO_NAME="$PRETTY_NAME"
            ;;
        *)
            fatal "Unsupported distribution: $ID. Supported: Debian, Ubuntu, Fedora, RHEL, CentOS, Rocky, Alma."
            ;;
    esac

    info "Detected OS: ${DISTRO_NAME} (${DISTRO_FAMILY})"
}

# ─── Prerequisite Checks ─────────────────────────────────────────────────────

check_root() {
    if [[ $EUID -ne 0 ]]; then
        fatal "This script must be run as root. Try: sudo bash install.sh"
    fi
}

check_docker_installed() {
    if command -v docker &>/dev/null && docker compose version &>/dev/null; then
        local docker_version
        docker_version=$(docker --version 2>/dev/null || echo "unknown")
        success "Docker already installed: ${docker_version}"
        return 0
    fi
    return 1
}

# ─── Docker Installation ─────────────────────────────────────────────────────

install_docker_debian() {
    info "Installing Docker on ${DISTRO_NAME}..."

    local repo=debian
    if [[ "$ID" != debian ]]; then repo=ubuntu; fi
    # Install prerequisites
    apt-get update -qq
    apt-get install -y -qq ca-certificates curl gnupg openssl

    # Add Docker GPG key
    install -m 0755 -d /etc/apt/keyrings
    if [[ ! -f /etc/apt/keyrings/docker.gpg ]]; then
        curl -fsSL "https://download.docker.com/linux/${repo}/gpg" | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
        chmod a+r /etc/apt/keyrings/docker.gpg
    fi

    # Add Docker repository
    local arch
    arch=$(dpkg --print-architecture)
    local codename
    # Ubuntu-based distros may not have matching Docker repos, fall back to Ubuntu codename
    codename="${UBUNTU_CODENAME:-${VERSION_CODENAME}}"
    echo "deb [arch=${arch} signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/${repo} ${codename} stable" \
        > /etc/apt/sources.list.d/docker.list

    # Install Docker
    apt-get update -qq
    apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

    success "Docker installed successfully"
}

install_docker_fedora() {
    info "Installing Docker on ${DISTRO_NAME}..."

    # Remove old versions
    dnf remove -y docker docker-client docker-client-latest docker-common \
        docker-latest docker-latest-logrotate docker-logrotate docker-engine 2>/dev/null || true

    local repo=debian
    if [[ "$ID" != debian ]]; then repo=ubuntu; fi
    # Install prerequisites
    dnf install -y -q curl openssl

    # Add Docker repository
    dnf config-manager addrepo --from-repofile="https://download.docker.com/linux/fedora/docker-ce.repo" 2>/dev/null \
        || dnf config-manager --add-repo "https://download.docker.com/linux/fedora/docker-ce.repo" 2>/dev/null \
        || true

    # Install Docker
    dnf install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

    success "Docker installed successfully"
}

install_docker_rhel() {
    info "Installing Docker on ${DISTRO_NAME}..."

    # Remove old versions
    dnf remove -y docker docker-client docker-client-latest docker-common \
        docker-latest docker-latest-logrotate docker-logrotate docker-engine podman 2>/dev/null || true

    local repo=debian
    if [[ "$ID" != debian ]]; then repo=ubuntu; fi
    # Install prerequisites
    dnf install -y -q curl openssl yum-utils

    # Add Docker repository
    yum-config-manager --add-repo "https://download.docker.com/linux/centos/docker-ce.repo" 2>/dev/null || true

    # Install Docker
    dnf install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

    success "Docker installed successfully"
}

install_docker() {
    if check_docker_installed; then
        return 0
    fi

    case "$DISTRO_FAMILY" in
        debian) install_docker_debian ;;
        fedora) install_docker_fedora ;;
        rhel)   install_docker_rhel ;;
    esac

    # Enable and start Docker
    systemctl enable --now docker
    success "Docker service started"
}

# ─── Configuration ────────────────────────────────────────────────────────────

configure() {
    echo ""
    echo -e "${BOLD}Configuration${NC}"
    echo -e "─────────────────────────────────────────"
    echo ""

    ask "Install directory" "$INSTALL_DIR" INSTALL_DIR
    ask "Data directory" "$DATA_DIR" DATA_DIR
    ask "Frontend port" "$FRONTEND_PORT" FRONTEND_PORT

    echo ""
    echo -e "${BOLD}Optional services${NC}"
    echo ""

    if ask_yn "Enable Elasticsearch? (recommended for large libraries)" "n"; then
        ENABLE_ELASTICSEARCH=true
    else
        ENABLE_ELASTICSEARCH=false
    fi

    if ask_yn "Enable SABnzbd? (Usenet downloader)" "n"; then
        ENABLE_SABNZBD=true
        ask "SABnzbd port" "$SABNZBD_PORT" SABNZBD_PORT
    fi

    if ask_yn "Enable Lightrays? (game streaming, requires GPU)" "n"; then
        ENABLE_LIGHTRAYS=true
        ask "Lightrays port" "$LIGHTRAYS_PORT" LIGHTRAYS_PORT
    fi

    echo ""
}

# The interactive installer only prepares Compose inputs. The same init
# service handles storage, keys and migrations for both installation paths.
write_env_file() {
    local env_path="${INSTALL_DIR}/${ENV_FILE}" profiles=()
    if [[ -e "$env_path" || -L "$env_path" ]]; then
        fatal "Existing configuration found. Use docker compose in $INSTALL_DIR to update it."
    fi
    if [[ "$ENABLE_ELASTICSEARCH" == true ]]; then profiles+=(search); fi
    if [[ "$ENABLE_SABNZBD" == true ]]; then profiles+=(sabnzbd); fi
    if [[ "$ENABLE_LIGHTRAYS" == true ]]; then profiles+=(gaming); fi
    (umask 077; set -C; cat > "$env_path" <<EOF
DATA_DIR=$DATA_DIR
IMAGE_TAG=${IMAGE_TAG:-main}
PROJECT_ROOT=$INSTALL_DIR
FRONTEND_PORT=$FRONTEND_PORT
FRONTEND_BIND=127.0.0.1
APP_URL=http://localhost:$FRONTEND_PORT
SABNZBD_PORT=$SABNZBD_PORT
LIGHTRAYS_PORT=$LIGHTRAYS_PORT
COMPOSE_PROFILES=$(IFS=,; echo "${profiles[*]}")
EOF
    )
}

write_docker_compose() {
    install -m 0644 "$SCRIPT_DIR/docker/docker-compose.yml" "$INSTALL_DIR/$COMPOSE_FILE"
    install -m 0755 "$SCRIPT_DIR/docker/manage.sh" "$INSTALL_DIR/manage.sh"
}

start_services() {
    cd "$INSTALL_DIR"
    docker compose config -q
    docker compose pull
    docker compose up -d --wait --wait-timeout 300
    curl -fsS --max-time 10 "http://127.0.0.1:${FRONTEND_PORT}/api/install/status" |
        grep -q '"installed"' || fatal "Check docker compose logs backend frontend"
}

setup_systemd() {
    info "Creating systemd service..."

    cat > /etc/systemd/system/streamarr.service << EOF
[Unit]
Description=Streamarr
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=${INSTALL_DIR}
ExecStart=/usr/bin/docker compose up -d --wait --wait-timeout 300
ExecStop=/usr/bin/docker compose down
TimeoutStartSec=360

[Install]
WantedBy=multi-user.target
EOF

    systemctl daemon-reload
    systemctl enable streamarr.service
    success "Systemd service created and enabled (auto-start on boot)"
}

# ─── Summary ─────────────────────────────────────────────────────────────────

print_summary() {
    echo ""
    echo -e "${GREEN}${BOLD}============================================================${NC}"
    echo -e "${GREEN}${BOLD}  Streamarr installed successfully!${NC}"
    echo -e "${GREEN}${BOLD}============================================================${NC}"
    echo ""
    echo -e "  ${BOLD}Frontend:${NC}    http://localhost:${FRONTEND_PORT}"

    if [[ "$ENABLE_SABNZBD" == true ]]; then
        echo -e "  ${BOLD}SABnzbd:${NC}     http://localhost:${SABNZBD_PORT}"
    fi
    if [[ "$ENABLE_LIGHTRAYS" == true ]]; then
        echo -e "  ${BOLD}Lightrays:${NC}   http://localhost:${LIGHTRAYS_PORT}"
    fi

    echo ""
    echo -e "  ${BOLD}Install dir:${NC} ${INSTALL_DIR}"
    echo -e "  ${BOLD}Data dir:${NC}    ${DATA_DIR}"
    echo -e "  ${BOLD}Config:${NC}      ${INSTALL_DIR}/.env"
    echo ""
    echo -e "  ${BOLD}Next steps:${NC}"
    echo -e "    For remote hosts, forward port ${FRONTEND_PORT} over SSH before setup."
    echo -e "    1. Open ${CYAN}http://localhost:${FRONTEND_PORT}${NC} in your browser"
    echo -e "    2. Generate a setup key with cd ${INSTALL_DIR} && docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key"
    echo -e "       Paste it in the wizard within 30 minutes to create your admin account."
    echo -e "    3. Configure TMDB plugin (get API key from themoviedb.org)"
    echo -e "    4. Enable and scan your first library"
    echo ""
    echo -e "  ${BOLD}Useful commands:${NC}"
    echo -e "    ${CYAN}cd ${INSTALL_DIR} && docker compose logs -f${NC}     # View logs"
    echo -e "    ${CYAN}cd ${INSTALL_DIR} && docker compose ps${NC}          # Service status"
    echo -e "    ${CYAN}cd ${INSTALL_DIR} && docker compose restart${NC}     # Restart all"
    echo -e "    ${CYAN}cd ${INSTALL_DIR} && bash manage.sh update${NC}  # Update"
    echo -e "    ${CYAN}systemctl status streamarr${NC}                   # Systemd status"
    echo ""
    echo -e "  ${YELLOW}Remember to configure your firewall if needed!${NC}"
    echo ""
}

# ─── Main ────────────────────────────────────────────────────────────────────

main() {
    banner
    check_root
    detect_os

    echo ""
    info "This script will install Streamarr and its dependencies."
    echo ""

    if ! ask_yn "Continue with installation?" "y"; then
        info "Installation cancelled."
        exit 0
    fi

    configure
    for path in "$INSTALL_DIR" "$DATA_DIR"; do
        [[ "$(realpath -m "$path")" != / ]] || fatal "Choose a dedicated directory"
        [[ "$path" =~ ^/[a-zA-Z0-9._/-]+$ && "$path" != *..* ]] || fatal "Use an absolute directory without spaces or '..'"
    done
    for port in "$FRONTEND_PORT" "$LIGHTRAYS_PORT" "$SABNZBD_PORT"; do
        [[ "$port" =~ ^[1-9][0-9]{0,4}$ && "$port" -le 65535 ]] || fatal "Invalid TCP port"
    done
    for file in .env compose.yaml compose.yml docker-compose.yaml docker-compose.yml; do
        [[ ! -e "$INSTALL_DIR/$file" ]] || fatal "Existing installation. Use docker compose in $INSTALL_DIR."
    done
    install_docker
    local version
    version=$(docker compose version --short)
    version=${version#v}
    [[ "$(printf '%s\n' 2.24.0 "$version" | sort -V | head -n1)" == "2.24.0" ]] ||
        fatal "Docker Compose 2.24.0 or newer is required"
    mkdir -p "$INSTALL_DIR" "$DATA_DIR"
    write_env_file
    write_docker_compose
    start_services
    setup_systemd
    print_summary
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
