#!/usr/bin/env bash
# Resolve only installations adjacent to this tool, the standard directory, or
# our service. A random compose.yaml in the working directory is never executed.
compose_file() {
    local file
    for file in compose.yaml compose.yml docker-compose.yaml docker-compose.yml; do
        if [[ -f $1/$file ]]; then
            grep -q 'streamarr-backend' "$1/$file" || return 1
            printf '%s\n' "$file"
            return
        fi
    done
    return 1
}

find_installation() {
    local dir
    if [[ -n $SCRIPT_DIR ]] && compose_file "$SCRIPT_DIR" >/dev/null; then
        printf '%s\n' "$SCRIPT_DIR"
        return
    fi
    if [[ -r /etc/systemd/system/streamarr.service ]]; then
        dir=$(sed -n '/^WorkingDirectory=/{s///p;q;}' /etc/systemd/system/streamarr.service)
        if [[ $dir == /* ]] && compose_file "$dir" >/dev/null; then
            printf '%s\n' "$dir"
            return
        fi
    fi
    if compose_file "$INSTALL_DIR" >/dev/null; then printf '%s\n' "$INSTALL_DIR"; fi
}

issue_setup_key() {
    [[ -t 1 ]] || fatal "Use a private terminal to display the first administrator key."
    heading "First administrator setup key (private, valid for 30 minutes)"
    docker compose run --rm -T --no-deps backend python -m streamarr.runtime.setup_key
}

management_menu() {
    local choice snapshot archive
    while true; do
        heading "Streamarr · Manage $PWD"
        info "1  Service status         5  Create backup"
        info "2  Start                  6  Back up and apply configured versions"
        info "3  Stop                   7  First administrator key"
        info "4  Restart                8  Restore a trusted backup"
        info "0  Exit                   9  Fetch a Streamarr Link backup"
        info "10 Check GPU drivers"
        ask "Choose an action" 0 choice
        case $choice in
            0|q|quit|exit) return ;;
            1) run_action status ;;
            2) if yes_no "Start services and apply the current Compose configuration?"; then run_action start; fi ;;
            3) if yes_no "Stop services? Active sessions will end."; then run_action stop; fi ;;
            4) if yes_no "Restart services? Active sessions will end."; then run_action restart; fi ;;
            5) if yes_no "Save a private database and settings snapshot here?"; then run_action backup; fi ;;
            6)
                info "The configured image tags and digests stay in place. A pinned release stays pinned."
                if yes_no "Back up, pull and apply the configured images? Sessions may end."; then run_action update; fi ;;
            7) if yes_no "Replace the first administrator key? Only available before setup."; then run_action setup-key; fi ;;
            8|9)
                ask "Trusted snapshot directory (blank to cancel)" "" snapshot
                [[ -n $snapshot ]] || continue
                if [[ $choice == 9 ]]; then
                    if yes_no "Retrieve a Link dump into recovered/?"; then run_action fetch-link "$snapshot"; fi
                else
                    ask "Optional Link dump (blank for the local database)" "" archive
                    if yes_no "Restore into a fresh data directory and start services?"; then run_action restore "$snapshot" "$archive"; fi
                fi ;;
            10) if yes_no "Choose GPUs to test in isolated containers? The service will keep running."; then run_action check-gpu; fi ;;
            *) info "Choose a number from 0 to 10." ;;
        esac
    done
}

manage() (
    local target=$1 command=$2 compose
    shift 2
    umask 077
    cd -- "$target" || fatal "Cannot access $target."
    compose=$(compose_file .) || fatal "No Streamarr Compose file found in $PWD."
    if [[ -n $command ]]; then run_action "$command" "$@"; else management_menu; fi
)

backup() {
    mkdir -p snapshots
    local dir
    dir=$(mktemp -d "snapshots/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")
    docker compose exec -T db sh -ec 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$dir/database.dump"
    docker compose exec -T db pg_restore -l < "$dir/database.dump" >/dev/null
    # Include the private settings that replaced environment credentials.
    # Never archive the game library, local app definitions or saves here.
    docker compose run --rm -T --no-deps --entrypoint sh init -ec '
        cd /state
        set -- secrets
        # A pre-upgrade snapshot can still contain the original runner path.
        for file in usenet/provider/provider.json coordinator/state/runner-settings.json lightrays/state/runner-settings.json; do
            if [ -f "$file" ]; then
                test ! -L "$file"
                set -- "$@" "$file"
            fi
        done
        exec tar -cf - "$@"
    ' > "$dir/keys.tar"
    cp "$compose" "$dir/compose.yaml"
    local file
    local -a config=()
    for file in .env compose.override.yaml compose.override.yml docker-compose.override.yml gaming.yaml streamarr.sh; do
        if [[ -f $file ]]; then
            cp -- "$file" "$dir/$file"
            config+=("$file")
        fi
    done
    docker compose config --images > "$dir/images.txt"
    (cd "$dir"; sha256sum database.dump keys.tar compose.yaml images.txt "${config[@]}" >SHA256SUMS)
    echo "Database, configuration and keys saved in $PWD/$dir. Back up your media separately."
}

run_action() {
    local dir image archive
    check_docker
    local services required
    services=$(docker compose config --services)
    for required in db backend init; do
        grep -Fxq "$required" <<<"$services" || fatal "Expected the Streamarr $required service. Check the Compose configuration."
    done
    case $1 in
        status) docker compose ps --all ;;
        check-gpu) check_installed_gpus ;;
        start) docker compose up -d --wait --wait-timeout 300 ;;
        stop) docker compose stop ;;
        restart) docker compose stop; docker compose up -d --wait --wait-timeout 300 ;;
        setup-key) issue_setup_key ;;
        backup) backup ;;
        update)
            info "Pulling the configured versions. Pinned images stay at their selected digest."
            backup
            docker compose pull
            docker compose up -d --wait --wait-timeout 300
            ;;
        fetch-link)
            dir=${2:?Specify a trusted snapshot directory}
            (cd "$dir"; sha256sum -c SHA256SUMS)
            # Read the installation key from the offline snapshot without creating
            # any state under DATA_DIR. Require an interactive terminal for the key.
            mkdir -p recovered
            image=$(docker compose config --images init)
            docker run --rm -it --user "$(id -u):$(id -g)" \
                -v "$(realpath "$dir/keys.tar"):/snapshot.tar:ro" \
                -v "$PWD/recovered:/recovered:rw" \
                --env "STREAMARR_CLOUD_URL=$(docker compose config --environment | sed -n 's/^STREAMARR_CLOUD_URL=//p')" \
                --entrypoint sh "$image" -ec '
                    umask 077
                    export STREAMARR_CLOUD_DIR="$(mktemp -d)"
                    export STREAMARR_BACKUP_DIR=/recovered
                    export SECRET_KEY="$(tar -xOf /snapshot.tar secrets/app/SECRET_KEY)"
                    tar -xOf /snapshot.tar secrets/cloud/identity > "$STREAMARR_CLOUD_DIR/identity"
                    exec /app/.venv/bin/python -m streamarr.modules.link.services.link_backup
                '
            ;;
        restore)
            dir=${2:?Specify a trusted snapshot directory}
            (cd "$dir"; sha256sum -c SHA256SUMS)
            archive="$dir/database.dump"
            if [[ -n ${3:-} ]]; then
                archive=$3
            fi
            # Validate either dump before touching the destination.
            docker compose run --rm -T --no-deps --entrypoint pg_restore init -l < "$archive" >/dev/null
            # Never overwrite an initialized database or existing installation keys.
            docker compose run --rm -T --no-deps --entrypoint sh init -ec '
                cd /state
                for path in secrets usenet/provider; do
                    if test -e "$path" || test -L "$path"; then
                        echo "Restore requires a fresh data directory" >&2
                        exit 1
                    fi
                done
                # Bind mounts for custom state locations exist even on an empty host.
                for path in postgres coordinator/state lightrays/state; do
                    if test -L "$path" || { test -e "$path" && test -n "$(ls -A "$path")"; }; then
                        echo "Restore requires empty database and game state directories" >&2
                        exit 1
                    fi
                done
                # Retain ownership of individual files in the trusted archive.
                # Older archives contain only the secrets directory.
                install -d -m 700 -o 1001 -g 1001 usenet/provider
                tar -xkf -
                test -s secrets/app/SECRET_KEY
            ' < "$dir/keys.tar"
            docker compose up -d --wait db
            if [[ -n ${3:-} ]]; then
                docker compose run --rm -T --no-deps --entrypoint sh backend -ec '
                    export PGPASSWORD="$(cat /keys/POSTGRES_PASSWORD)"
                    exec pg_restore --exit-on-error --single-transaction --no-owner --no-privileges -h db -U "$POSTGRES_USER" -d "$POSTGRES_DB"
                ' < "$archive"
            else
                docker compose exec -T db sh -ec 'pg_restore --exit-on-error --single-transaction --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$archive"
            fi
            docker compose up -d --wait --wait-timeout 300
            ;;
    esac
}
