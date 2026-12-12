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
BACKEND_PORT=8000
SABNZBD_PORT=8080
LIGHTRAYS_PORT=8009

# Optional services (disabled by default)
ENABLE_SABNZBD=false
ENABLE_SPOTDL=false
ENABLE_LIGHTRAYS=false
ENABLE_ELASTICSEARCH=true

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
    ask "Backend API port" "$BACKEND_PORT" BACKEND_PORT

    echo ""
    echo -e "${BOLD}Optional services${NC}"
    echo ""

    if ask_yn "Enable Elasticsearch? (recommended for large libraries)" "y"; then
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

# ─── Secrets Generation ──────────────────────────────────────────────────────

generate_secrets() {
    SECRET_KEY=$(openssl rand -hex 32)
    POSTGRES_PASSWORD=$(openssl rand -hex 16)
    LIGHTRAYS_JWT_SECRET=$(openssl rand -hex 32)
    success "Generated secure secrets"
}

# ─── Directory Structure ─────────────────────────────────────────────────────

create_directories() {
    info "Creating directory structure..."

    mkdir -p "$INSTALL_DIR"
    mkdir -p "$DATA_DIR"/{postgres,redis,elastic}
    # Sibling transcode and gaming containers resolve PROJECT_ROOT/data on the host.
    if [[ ! "$INSTALL_DIR/data" -ef "$DATA_DIR" ]]; then
        ln -sT "$DATA_DIR" "$INSTALL_DIR/data" || fatal "Existing data link points elsewhere"
    fi
    mkdir -p "$DATA_DIR"/library/{movies,shows,music}
    mkdir -p "$DATA_DIR"/sabnzbd/{config,downloads,incomplete}
    mkdir -p "$DATA_DIR"/spotdl/{downloads,cache}
    mkdir -p "$DATA_DIR"/{cache,temp,backups}

    # Do not recursively change ownership of existing media files.
    chown 1000:1000 "$DATA_DIR/elastic"
    chown 1001:1001 "$DATA_DIR"/{cache,temp,backups} "$DATA_DIR"/library/{movies,shows,music}

    success "Created directories in ${DATA_DIR}"
}

# ─── Write .env ──────────────────────────────────────────────────────────────

write_env_file() {
    local env_path="${INSTALL_DIR}/${ENV_FILE}"

    if [[ -f "$env_path" ]]; then
        warn ".env already exists at ${env_path} — skipping (secrets preserved)"
        return 0
    fi

    (umask 077; cat > "$env_path" << EOF
# =============================================================================
# Streamarr configuration
# Generated by installer on $(date -Iseconds)
# =============================================================================

# --- Image ---
REGISTRY=ghcr.io/luebke-dev
IMAGE_TAG=main

# --- Secrets ---
SECRET_KEY=${SECRET_KEY}
POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
DOWNLOADER_WEBHOOK_SECRET=$(openssl rand -hex 32)
LIGHTRAYS_JWT_SECRET=${LIGHTRAYS_JWT_SECRET}

# --- Database ---
POSTGRES_USER=streamarr
POSTGRES_DB=streamarr

# --- Paths ---
DATA_DIR=${DATA_DIR}
PROJECT_ROOT=${INSTALL_DIR}

# --- Ports ---
FRONTEND_PORT=${FRONTEND_PORT}
BACKEND_PORT=${BACKEND_PORT}
SABNZBD_PORT=${SABNZBD_PORT}
LIGHTRAYS_PORT=${LIGHTRAYS_PORT}

# --- Performance ---
BACKEND_WORKERS=2
WORKER_REPLICAS=2
# Elasticsearch image tag — must be a 9.x line (client pinned to >=9.2.0).
ES_IMAGE_TAG=9.2.0
ES_HEAP_SIZE=512

# --- Lightrays (game streaming) ---
LIGHTRAYS_HOSTNAME=$(hostname -f 2>/dev/null || hostname)
LIGHTRAYS_HOST_XDG_RUNTIME_DIR=/run/user/1000/lightrays
LIGHTRAYS_HOST_STATE_DIR=${DATA_DIR}/lightrays

# --- Optional ---
# ENABLE_HARDWARE_ACCEL=false
# LOG_LEVEL=info
# PUID=1000
# PGID=1000
EOF
    )
    chmod 600 "$env_path"
    success "Wrote ${env_path}"
}

# ─── Write docker-compose.yml ────────────────────────────────────────────────

write_docker_compose() {
    local compose_path="${INSTALL_DIR}/${COMPOSE_FILE}"

    # NOTE: the maintained source of truth for the single-host production stack
    # is deployment/docker/docker-compose.yml. This function emits a generated
    # SUBSET (only the services the user opted into) and must be kept in sync
    # with that file — in particular the `migrate` one-shot step, the
    # Elasticsearch image tag, and the sabnzbd/* volume layout. If you need the
    # full service set (Rust downloaders, backend nginx proxy, ...) deploy the
    # maintained compose file directly instead of using this installer.
    info "Writing docker-compose.yml..."
    install -m 0644 "$SCRIPT_DIR/docker/frontend.conf.template" "$INSTALL_DIR/frontend.conf.template"

    cat > "$compose_path" << 'COMPOSE_START'
# Streamarr docker-compose — generated by installer
services:

  # ── Database ──────────────────────────────────────────────
  db:
    image: docker.io/library/postgres:16
    restart: unless-stopped
    environment:
      - POSTGRES_USER=${POSTGRES_USER:-streamarr}
      - POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
      - POSTGRES_DB=${POSTGRES_DB:-streamarr}
    command: postgres -c max_connections=200
    volumes:
      - ${DATA_DIR}/postgres:/var/lib/postgresql/data:rw
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER:-streamarr}"]
      interval: 10s
      timeout: 5s
      retries: 5

  # ── Redis ─────────────────────────────────────────────────
  redis:
    image: docker.io/library/redis:7-alpine
    restart: unless-stopped
    volumes:
      - ${DATA_DIR}/redis:/data:rw

COMPOSE_START

    # Elasticsearch (optional)
    if [[ "$ENABLE_ELASTICSEARCH" == true ]]; then
        cat >> "$compose_path" << 'COMPOSE_ES'
  # ── Elasticsearch ─────────────────────────────────────────
  elasticsearch:
    # Pinned to the 9.x line: the Python client is pinned to elasticsearch>=9.2.0
    # and refuses the version handshake against an 8.x server. Keep in sync with
    # deployment/docker/docker-compose.yml (source of truth).
    image: docker.elastic.co/elasticsearch/elasticsearch:${ES_IMAGE_TAG:-9.2.0}
    restart: unless-stopped
    environment:
      - discovery.type=single-node
      - xpack.security.enabled=false
      - xpack.monitoring.collection.enabled=false
      - ES_JAVA_OPTS=-Xms${ES_HEAP_SIZE:-512}m -Xmx${ES_HEAP_SIZE:-512}m
    ulimits:
      memlock: { soft: -1, hard: -1 }
    volumes:
      - ${DATA_DIR}/elastic:/usr/share/elasticsearch/data:rw
    user: "1000:1000"
    init: true
    healthcheck:
      test: ["CMD-SHELL", "curl -sf http://localhost:9200/_cluster/health || exit 1"]
      interval: 30s
      timeout: 10s
      retries: 5

COMPOSE_ES
    fi

    # Backend — build depends_on dynamically. The migrate one-shot must complete
    # before backend/worker/scheduler start (the backend image CMD no longer runs
    # `alembic upgrade head`, so migrations only ever run via this service).
    local backend_depends="      migrate:\n        condition: service_completed_successfully\n      db:\n        condition: service_healthy\n      redis:\n        condition: service_started"
    if [[ "$ENABLE_ELASTICSEARCH" == true ]]; then
        backend_depends="${backend_depends}\n      elasticsearch:\n        condition: service_healthy"
    fi

    local es_env=""
    if [[ "$ENABLE_ELASTICSEARCH" == true ]]; then
        es_env="      - ELASTICSEARCH_HOST=elasticsearch\n      - ELASTICSEARCH_PORT=9200"
    fi

    cat >> "$compose_path" << COMPOSE_BACKEND
  # ── DB migrations (one-shot) ──────────────────────────────
  # Runs \`alembic upgrade head\` exactly once before any app process starts.
  migrate:
    image: \${REGISTRY:-ghcr.io/luebke-dev}/streamarr-backend:\${IMAGE_TAG:-main}
    command: ["uv", "run", "alembic", "upgrade", "head"]
    restart: "no"
    env_file: .env
    environment:
      - DATABASE_URL=postgresql+asyncpg://\${POSTGRES_USER:-streamarr}:\${POSTGRES_PASSWORD}@db:5432/\${POSTGRES_DB:-streamarr}
      - SECRET_KEY=\${SECRET_KEY}
    depends_on:
      db:
        condition: service_healthy

  # ── Backend API ───────────────────────────────────────────
  backend:
    image: \${REGISTRY:-ghcr.io/luebke-dev}/streamarr-backend:\${IMAGE_TAG:-main}
    command: ["uv", "run", "uvicorn", "streamarr.web:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "\${BACKEND_WORKERS:-2}"]
    restart: unless-stopped
    extra_hosts:
      - "host.docker.internal:host-gateway"
    privileged: true
    env_file: .env
    environment:
      - DATABASE_URL=postgresql+asyncpg://\${POSTGRES_USER:-streamarr}:\${POSTGRES_PASSWORD}@db:5432/\${POSTGRES_DB:-streamarr}
      - REDIS_URL=redis://redis:6379/0
$(echo -e "$es_env")
      - SECRET_KEY=\${SECRET_KEY}
      - LIGHTRAYS_URL=http://host.docker.internal:\${LIGHTRAYS_PORT:-8009}
      - LIGHTRAYS_JWT_SECRET=\${LIGHTRAYS_JWT_SECRET}
    volumes:
      - \${DATA_DIR}/library/movies:/library/movies:rw
      - \${DATA_DIR}/library/shows:/library/shows:rw
      - \${DATA_DIR}/library/music:/library/music:rw
      - \${DATA_DIR}/sabnzbd/downloads:/downloads:rw
      - \${DATA_DIR}/sabnzbd/incomplete:/incomplete:rw
      - \${DATA_DIR}/spotdl/downloads:/spotdl-downloads:rw
      - \${DATA_DIR}/cache:/cache:rw
      - \${DATA_DIR}/temp:/temp:rw
      - \${DATA_DIR}/backups:/backups:rw
      - /var/run/docker.sock:/var/run/docker.sock:rw
    ports:
      - "\${BACKEND_PORT:-8000}:8000"
    depends_on:
$(echo -e "$backend_depends")

  # ── Worker ────────────────────────────────────────────────
  worker:
    image: \${REGISTRY:-ghcr.io/luebke-dev}/streamarr-backend:\${IMAGE_TAG:-main}
    command: ["uv", "run", "taskiq", "worker", "streamarr.worker:broker"]
    restart: unless-stopped
    privileged: true
    env_file: .env
    environment:
      - DATABASE_URL=postgresql+asyncpg://\${POSTGRES_USER:-streamarr}:\${POSTGRES_PASSWORD}@db:5432/\${POSTGRES_DB:-streamarr}
      - REDIS_URL=redis://redis:6379/0
$(echo -e "$es_env")
      - SECRET_KEY=\${SECRET_KEY}
    volumes:
      - \${DATA_DIR}/library/movies:/library/movies:rw
      - \${DATA_DIR}/library/shows:/library/shows:rw
      - \${DATA_DIR}/library/music:/library/music:rw
      - \${DATA_DIR}/sabnzbd/downloads:/downloads:rw
      - \${DATA_DIR}/sabnzbd/incomplete:/incomplete:rw
      - \${DATA_DIR}/spotdl/downloads:/spotdl-downloads:rw
      - \${DATA_DIR}/cache:/cache:rw
      - \${DATA_DIR}/temp:/temp:rw
      - \${DATA_DIR}/backups:/backups:rw
      - /var/run/docker.sock:/var/run/docker.sock:rw
    depends_on:
      migrate:
        condition: service_completed_successfully
      db:
        condition: service_healthy
      redis:
        condition: service_started
    deploy:
      replicas: \${WORKER_REPLICAS:-2}

  # ── Scheduler ─────────────────────────────────────────────
  scheduler:
    image: \${REGISTRY:-ghcr.io/luebke-dev}/streamarr-backend:\${IMAGE_TAG:-main}
    command: ["uv", "run", "taskiq", "scheduler", "streamarr.worker:scheduler"]
    restart: unless-stopped
    env_file: .env
    environment:
      - DATABASE_URL=postgresql+asyncpg://\${POSTGRES_USER:-streamarr}:\${POSTGRES_PASSWORD}@db:5432/\${POSTGRES_DB:-streamarr}
      - REDIS_URL=redis://redis:6379/0
$(echo -e "$es_env")
      - SECRET_KEY=\${SECRET_KEY}
    depends_on:
      migrate:
        condition: service_completed_successfully
      db:
        condition: service_healthy
      redis:
        condition: service_started

  # ── Frontend ──────────────────────────────────────────────
  frontend:
    image: \${REGISTRY:-ghcr.io/luebke-dev}/streamarr-frontend:\${IMAGE_TAG:-main}
    restart: unless-stopped
    extra_hosts:
      - "host.docker.internal:host-gateway"
    environment:
      LIGHTRAYS_PORT: "\${LIGHTRAYS_PORT:-8009}"
      NGINX_ENVSUBST_FILTER: "^LIGHTRAYS_PORT"
    volumes:
      - ./frontend.conf.template:/etc/nginx/templates/default.conf.template:ro,z
    ports:
      - "\${FRONTEND_PORT:-3000}:3000"

COMPOSE_BACKEND

    # SABnzbd (optional)
    if [[ "$ENABLE_SABNZBD" == true ]]; then
        cat >> "$compose_path" << 'COMPOSE_SAB'
  # ── SABnzbd ───────────────────────────────────────────────
  sabnzbd:
    image: linuxserver/sabnzbd:latest
    restart: unless-stopped
    environment:
      - PUID=${PUID:-1000}
      - PGID=${PGID:-1000}
    volumes:
      - ${DATA_DIR}/sabnzbd/config:/config:rw
      - ${DATA_DIR}/sabnzbd/downloads:/downloads:rw
      - ${DATA_DIR}/sabnzbd/incomplete:/incomplete:rw
    ports:
      - "${SABNZBD_PORT:-8080}:8080"

COMPOSE_SAB
    fi

    # Lightrays (optional)
    if [[ "$ENABLE_LIGHTRAYS" == true ]]; then
        cat >> "$compose_path" << 'COMPOSE_LR'
  # ── Lightrays (Game Streaming) ────────────────────────────
  lightrays:
    image: ${REGISTRY:-ghcr.io/luebke-dev}/streamarr-lightrays:${IMAGE_TAG:-main}
    restart: unless-stopped
    privileged: true
    network_mode: host
    environment:
      - LIGHTRAYS_HOSTNAME=${LIGHTRAYS_HOSTNAME:-lightrays}
      - LIGHTRAYS_API_PORT=${LIGHTRAYS_PORT:-8009}
      - LIGHTRAYS_JWT_SECRET=${LIGHTRAYS_JWT_SECRET}
      - LIGHTRAYS_STUN_SERVER=${LIGHTRAYS_STUN_SERVER:-stun://stun.l.google.com:19302}
      - LIGHTRAYS_CORS_ORIGINS=${LIGHTRAYS_CORS_ORIGINS:-*}
      - LIGHTRAYS_HOST_XDG_RUNTIME_DIR=${LIGHTRAYS_HOST_XDG_RUNTIME_DIR}
      - LIGHTRAYS_HOST_STATE_DIR=${LIGHTRAYS_HOST_STATE_DIR}
      - XDG_RUNTIME_DIR=/run/lightrays
      - LIGHTRAYS_STATE_DIR=/state/lightrays
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:rw
      - ${LIGHTRAYS_HOST_XDG_RUNTIME_DIR:-/run/user/1000/lightrays}:/run/lightrays:rw
      - ${LIGHTRAYS_HOST_STATE_DIR:-/var/lib/streamarr/lightrays}:/state/lightrays:rw

COMPOSE_LR
    fi

    success "Wrote ${compose_path}"
}

# ─── Start Services ──────────────────────────────────────────────────────────

start_services() {
    info "Pulling images (this may take a few minutes)..."
    cd "$INSTALL_DIR"
    docker compose pull --quiet 2>/dev/null || docker compose pull

    info "Starting services..."
    docker compose up -d

    success "Services started"
}

# ─── Health Check ─────────────────────────────────────────────────────────────

wait_for_health() {
    info "Waiting for services to become healthy..."

    local max_wait=120
    local waited=0

    # Wait for backend
    while [[ $waited -lt $max_wait ]]; do
        if curl -fs --max-time 5 "http://127.0.0.1:${BACKEND_PORT}/api/install/status" | grep -q '"installed"'; then
            success "Backend API is ready"
            break
        fi
        sleep 3
        waited=$((waited + 3))
        echo -ne "\r  Waiting... ${waited}s / ${max_wait}s"
    done
    echo ""

    if [[ $waited -ge $max_wait ]]; then
        fatal "Backend did not become healthy within ${max_wait}s. Check logs with: docker compose -f ${INSTALL_DIR}/docker-compose.yml logs backend"
    fi

    # Wait for frontend
    waited=0
    while [[ $waited -lt 60 ]]; do
        if curl -fs --max-time 5 "http://127.0.0.1:${FRONTEND_PORT}/" >/dev/null &&
            curl -fs --max-time 5 "http://127.0.0.1:${FRONTEND_PORT}/api/install/status" | grep -q '"installed"'; then
            success "Frontend and API proxy are ready"
            return 0
        fi
        sleep 2
        waited=$((waited + 2))
    done
    fatal "Frontend or API proxy failed to start. Check docker compose logs frontend"
}

# ─── Systemd Service ─────────────────────────────────────────────────────────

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
ExecStart=/usr/bin/docker compose up -d
ExecStop=/usr/bin/docker compose down
TimeoutStartSec=300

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
    echo -e "  ${BOLD}Backend API:${NC} http://localhost:${BACKEND_PORT}"
    echo -e "  ${BOLD}API Docs:${NC}    http://localhost:${BACKEND_PORT}/api/docs"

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
    echo -e "    1. Open ${CYAN}http://localhost:${FRONTEND_PORT}${NC} in your browser"
    echo -e "    2. Complete the setup wizard (create admin account)"
    echo -e "    3. Configure TMDB plugin (get API key from themoviedb.org)"
    echo -e "    4. Create your first library"
    echo ""
    echo -e "  ${BOLD}Useful commands:${NC}"
    echo -e "    ${CYAN}cd ${INSTALL_DIR} && docker compose logs -f${NC}     # View logs"
    echo -e "    ${CYAN}cd ${INSTALL_DIR} && docker compose ps${NC}          # Service status"
    echo -e "    ${CYAN}cd ${INSTALL_DIR} && docker compose restart${NC}     # Restart all"
    echo -e "    ${CYAN}cd ${INSTALL_DIR} && docker compose pull && docker compose up -d${NC}  # Update"
    echo -e "    ${CYAN}systemctl status streamarr${NC}                   # Systemd status"
    echo ""
    echo -e "  ${YELLOW}Remember to configure your firewall if needed!${NC}"
    echo -e "  ${YELLOW}Ports: ${FRONTEND_PORT} (web), ${BACKEND_PORT} (API)${NC}"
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
        [[ "$path" =~ ^/[a-zA-Z0-9._/-]+$ && "$path" != *..* ]] || fatal "Use an absolute directory without spaces or '..'"
    done
    for port in "$FRONTEND_PORT" "$BACKEND_PORT" "$LIGHTRAYS_PORT" "$SABNZBD_PORT"; do
        [[ "$port" =~ ^[1-9][0-9]{0,4}$ && "$port" -le 65535 ]] || fatal "Invalid TCP port"
    done
    install_docker
    generate_secrets
    create_directories
    write_env_file
    write_docker_compose
    start_services
    wait_for_health
    setup_systemd
    print_summary
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
