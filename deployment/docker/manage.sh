#!/usr/bin/env bash
# Run next to compose.yaml or docker-compose.yml. Use only trusted backups.
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
compose=compose.yaml
[[ -f $compose ]] || compose=docker-compose.yml
[[ -f $compose ]] || { echo "Missing Compose file" >&2; exit 1; }
docker compose config -q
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
        for file in usenet/provider/provider.json lightrays/state/runner-settings.json; do
            if [ -f "$file" ]; then
                test ! -L "$file"
                set -- "$@" "$file"
            fi
        done
        exec tar -cf - "$@"
    ' > "$dir/keys.tar"
    cp "$compose" "$dir/compose.yaml"
    if [[ -f .env ]]; then cp .env "$dir/.env"; fi
    docker compose config --images > "$dir/images.txt"
    (cd "$dir"; sha256sum database.dump keys.tar compose.yaml images.txt >SHA256SUMS
        if [[ -f .env ]]; then sha256sum .env >>SHA256SUMS; fi)
    echo "Database, configuration and keys saved in $dir. Back up your media separately."
}
case ${1:-} in
    backup) backup ;;
    update)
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
            # Validate the optional recovered Link dump before touching the destination.
            docker compose run --rm -T --no-deps --entrypoint pg_restore init -l < "$archive" >/dev/null
        fi
        # Never overwrite an initialized database or existing installation keys.
        docker compose run --rm -T --no-deps --entrypoint sh init -ec '
            cd /state
            for path in postgres/PG_VERSION secrets usenet/provider lightrays/state; do
                if test -e "$path" || test -L "$path"; then
                    echo "Restore requires a fresh data directory" >&2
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
    *) echo "Use bash manage.sh backup, update, fetch-link SNAPSHOT_DIR or restore SNAPSHOT_DIR [LINK_DUMP]" >&2; exit 2 ;;
esac
