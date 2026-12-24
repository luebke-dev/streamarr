#!/usr/bin/env bash
# These paths are used in Compose, .env and systemd. Reject interpolation,
# ambiguous delimiters and dangerous mount sources rather than interpreting them.
valid_path() {
    local path=$1 accepted='^/[-[:alnum:]_./+ @()]+$'
    [[ $path =~ $accepted && $path != *' ' && $path != */../* && $path != */.. ]] || return 1
    [[ ! -L $path && $(realpath -m -- "$path") == "$path" ]] || return 1
    case "$path/" in
        /etc/*|/sys/*|/proc/*|/dev/*|/run/*|/boot/*|/root/*|/usr/*|/var/run/*|/var/lib/docker/*|/var/lib/|/var/home/|/var/opt/|/var/mnt/|/home/|/var/|/opt/|/tmp/|/mnt/|/media/|/srv/) return 1 ;;
    esac
    [[ ! -e $path || -d $path ]]
}

ask_path() {
    local choice
    while true; do
        ask "$1" "$2" choice
        choice=${choice%/}
        if [[ $choice == /* && $choice != */.. && $choice != */../* && ! -L $choice ]]; then
            choice=$(realpath -m -- "$choice")
        fi
        if valid_path "$choice"; then
            printf -v "$3" '%s' "$choice"
            return
        fi
        info "Choose a dedicated absolute path. Use real directories without symlinks, '..' or special characters."
    done
}

# Show the filesystem that would hold a new directory without creating it.
storage_info() {
    local parent=$1 fs space
    while [[ ! -d $parent ]]; do parent=$(dirname -- "$parent"); done
    fs=$(stat -f -c %T -- "$parent" 2>/dev/null || true)
    space=$(df -h --output=avail -- "$parent" 2>/dev/null | awk 'NR==2 {print $1}')
    printf '  %-13s %s  (%s, %s free)\n' "$2" "$1" "${fs:-unknown}" "${space:-unknown}"
}

store_path() {
    local key=$1 description=$2 dir
    info "$description"
    ask_path "$3" "${paths[$key]}" dir
    paths[$key]=$dir
    storage_info "$dir" "$3"
}

configure_storage() {
    local name dir
    heading "1/5  Server and storage"
    info "Compose files go in the install directory. Use a private local SSD for the settings folder."
    info "Settings include keys, runner configuration and downloader state. Most user settings live in PostgreSQL."
    ask_path "Install directory" "$INSTALL_DIR" INSTALL_DIR
    ask_path "Settings and default data directory" "$STATE_ROOT" STATE_ROOT
    storage_info "$STATE_ROOT" "State"
    for name in "${STORES[@]}"; do paths[$name]="$STATE_ROOT/$name"; done
    paths[runner]="$STATE_ROOT/coordinator/state"
    paths[usenet]="$STATE_ROOT/usenet/downloads"
    paths[torrent]="$STATE_ROOT/torrent/downloads"
    info "One SSD is fine. Split storage to keep databases fast and large transfers off the system disk."
    if yes_no "Choose separate folders for databases, caches, downloads, game saves or backups?"; then
        store_path postgres "Local SSD or NVMe. Frequent small writes. Back up the database and settings together." "PostgreSQL"
        store_path redis "Local SSD. Small, frequent updates to the queue and session state." "Redis"
        store_path cache "SSD. Covers and previews benefit from fast reads and can be rebuilt." "Cache"
        store_path temp "Fast local SSD or NVMe. Transcoding writes temporary chunks here. Leave room for several streams." "Transcoding"
        store_path usenet "Room for archives and extracted files at once. An SSD speeds up unpacking." "Usenet"
        store_path torrent "A large HDD works well for sustained transfers and seeding." "Torrents"
        store_path runner "Local SSD for Coordinator settings, game profiles and saves. Back these up separately." "Game state"
        store_path backups "A different disk or mounted NAS protects backups made in the admin panel from disk failure." "Backups"
    fi
    info "PostgreSQL handles library search by default. Elasticsearch needs extra RAM and disk space."
    if yes_no "Enable optional Elasticsearch for search?"; then ENABLE_ELASTICSEARCH=true; fi

    heading "2/5  Media libraries"
    info "HDD or NAS for movies, series, music and books. An SSD cuts loading times for games."
    info "Use a mounted folder, or keep the defaults to create new folders. Existing files are never moved."
    ask_path "Media folder" "$STATE_ROOT/library" MEDIA_ROOT
    info "Subfolders: movies, shows, music, books (including audiobooks), games."
    for name in "${LIBRARIES[@]}"; do paths[$name]="$MEDIA_ROOT/$name"; done
    if yes_no "Choose individual library folders instead?"; then
        for name in "${LIBRARIES[@]}"; do
            ask_path "${name^}" "${paths[$name]}" dir
            paths[$name]=$dir
        done
    fi
    local existing=false
    for name in "${LIBRARIES[@]}"; do
        storage_info "${paths[$name]}" "${name^}"
        if [[ -d ${paths[$name]} ]]; then existing=true; fi
    done
    if $existing; then
        info "Existing libraries are read-only by default. Allow writes only for imports, renames and managed files."
        info "UID 1001 needs access. Existing ownership, permissions and SELinux labels are left alone."
        if yes_no "Allow Streamarr to write to existing libraries?"; then READ_ONLY=false; fi
    fi
}

empty_directory() {
    local entry
    [[ ! -L $1 ]] || return 1
    [[ -e $1 ]] || return 0
    [[ -d $1 && -r $1 && -x $1 ]] || return 1
    entry=$(find "$1" -mindepth 1 -maxdepth 1 -print -quit) || return 1
    [[ -z $entry ]]
}

validate_configuration() {
    local key path other default
    local -a chosen=()
    for path in "$INSTALL_DIR" "$STATE_ROOT"; do
        valid_path "$path" || fatal "Unsafe path: $path"
        empty_directory "$path" || fatal "Use an empty directory for a fresh installation: $path. Use --dir PATH to manage an existing project."
    done
    [[ "$INSTALL_DIR/" != "$STATE_ROOT/"* && "$STATE_ROOT/" != "$INSTALL_DIR/"* ]] ||
        fatal "Use separate directories for the installation and its private data."
    [[ $WEB_PORT =~ ^[1-9][0-9]{0,4}$ && $WEB_PORT -le 65535 ]] || fatal "Invalid TCP port"
    [[ -z ${IMAGE_TAG:-} || $IMAGE_TAG =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]] || fatal "Invalid image tag"
    for key in "${STORES[@]}" "${LIBRARIES[@]}"; do
        path=${paths[$key]}
        valid_path "$path" || fatal "Unsafe path: $path"
        case "$key" in
            torrent|usenet) default="$STATE_ROOT/$key/downloads"; empty_directory "$path" || fatal "Choose an empty $key folder." ;;
            runner) default="$STATE_ROOT/coordinator/state"; empty_directory "$path" || fatal "Choose an empty game state folder." ;;
            movies|shows|music|books|games) default="$STATE_ROOT/library/$key" ;;
            *) default="$STATE_ROOT/$key"; empty_directory "$path" || fatal "Choose an empty $key folder: $path" ;;
        esac
        if [[ $path != "$default" ]]; then
            for other in "$INSTALL_DIR" "$STATE_ROOT"; do
                [[ "$path/" != "$other/"* && "$other/" != "$path/"* ]] || fatal "Keep $key separate from the installation and private state."
            done
        fi
        for other in "${chosen[@]}"; do
            [[ "$path/" != "$other/"* && "$other/" != "$path/"* ]] || fatal "Storage folders overlap: $path and $other"
        done
        chosen+=("$path")
    done
}
