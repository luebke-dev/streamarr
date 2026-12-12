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
    docker compose run --rm -T --no-deps --entrypoint tar init -C /state -cf - secrets > "$dir/keys.tar"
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
    restore)
        dir=${2:?Specify a trusted snapshot directory}
        (cd "$dir"; sha256sum -c SHA256SUMS)
        # Never overwrite an initialized database or existing installation keys.
        docker compose run --rm -T --no-deps --entrypoint sh init -ec '
            if test -e /state/postgres/PG_VERSION || test -e /state/secrets; then
                echo "Restore requires a fresh data directory" >&2
                exit 1
            fi
            tar -C /state -xf - secrets
        ' < "$dir/keys.tar"
        docker compose up -d --wait db
        docker compose exec -T db sh -ec 'pg_restore --exit-on-error --single-transaction --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$dir/database.dump"
        docker compose up -d --wait --wait-timeout 300
        ;;
    *) echo "Use bash manage.sh backup, update or restore SNAPSHOT_DIR" >&2; exit 2 ;;
esac
