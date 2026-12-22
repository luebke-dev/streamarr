#!/usr/bin/env bash
check_docker() {
    local version endpoint
    version=$(docker compose version --short) || fatal "Install Docker Compose 2.24 or newer."
    version=${version#v}
    [[ $(printf '%s\n' 2.24.0 "$version" | sort -V | head -n1) == 2.24.0 ]] ||
        fatal "Docker Compose 2.24 or newer is required."
    endpoint=${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}
    [[ $endpoint == unix:///var/run/docker.sock || $endpoint == unix:///run/docker.sock ]] ||
        fatal "Use a local Docker Engine on /var/run/docker.sock. Remote contexts cannot use local media paths."
    docker info >/dev/null || fatal "Start Docker Engine before installing Streamarr."
}

offer_docker() {
    if command -v docker >/dev/null; then
        check_docker
        return
    fi
    [[ -r /etc/os-release ]] || fatal "Please install Docker Engine and Docker Compose first."
    # shellcheck disable=SC1091
    . /etc/os-release
    case "$ID" in
        debian|ubuntu|fedora|centos|rhel|rocky|almalinux) ;;
        *) fatal "Install Docker Engine and its Compose plugin, then run this installer again." ;;
    esac
    yes_no "Docker is missing. Install Docker Engine and Compose from Docker's package repository?" ||
        fatal "Docker Engine and Compose are required."
    INSTALL_DOCKER=true
}

install_docker() {
    local repo key=/etc/apt/keyrings/docker.asc
    case "$ID" in
        debian|ubuntu)
            apt-get update -qq
            apt-get install -y -qq ca-certificates curl
            install -m 0755 -d /etc/apt/keyrings
            if [[ ! -f $key ]]; then
                curl -qfsSL --proto '=https' "https://download.docker.com/linux/$ID/gpg" -o "$key"
                chmod 0644 "$key"
            fi
            if [[ ! -f /etc/apt/sources.list.d/docker.sources && ! -f /etc/apt/sources.list.d/docker.list ]]; then
                printf 'deb [arch=%s signed-by=%s] https://download.docker.com/linux/%s %s stable\n' \
                    "$(dpkg --print-architecture)" "$key" "$ID" "${VERSION_CODENAME:?}" >/etc/apt/sources.list.d/docker.list
            fi
            apt-get update -qq
            apt-get install -y --no-remove docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
            ;;
        *)
            repo=$ID
            if [[ $ID == rocky || $ID == almalinux ]]; then repo=centos; fi
            if [[ ! -f /etc/yum.repos.d/docker-ce.repo ]]; then
                curl -qfsSL --proto '=https' "https://download.docker.com/linux/$repo/docker-ce.repo" \
                    -o /etc/yum.repos.d/docker-ce.repo
            fi
            dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
            ;;
    esac
    systemctl enable --now docker
    check_docker
}
