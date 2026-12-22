#!/usr/bin/env bash
# Exercise a real schema transition in a disposable, loopback-only project.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
candidate=${1:?Pass the candidate image tag}
[[ $candidate =~ ^[[:alnum:]_][[:alnum:]_.-]{0,127}$ ]] || exit 2
baseline=build-50300488457
# Pin the released Compose file itself so moving paths or rewriting history
# cannot change which configuration is paired with the baseline images.
baseline_compose_blob=88a7e800560a345038fa5eb53c90219a85c41567
git -C "$here" cat-file -e "$baseline_compose_blob"
root=$(mktemp -d)
cd "$root"
COMPOSE_PROJECT_NAME="upgrade-$(openssl rand -hex 8)"
export COMPOSE_PROJECT_NAME
export FRONTEND_BIND=127.0.0.1
FRONTEND_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
export FRONTEND_PORT
TEST_PASSWORD="$(openssl rand -hex 24)Aa1!"
export TEST_PASSWORD
# Never read developer or runner Compose overrides.
unset COMPOSE_ENV_FILES COMPOSE_FILE COMPOSE_PROFILES IMAGE_TAG DATA_DIR REGISTRY
git -C "$here" cat-file blob "$baseline_compose_blob" >compose.yaml
bash "$here/../../deployment/streamarr.sh" --bundle >streamarr.sh
printf 'IMAGE_TAG=%s\n' "$baseline" >.env
cleanup() {
    docker compose down --remove-orphans --timeout 15 || return 1
    cd "$here"
    # Postgres and init create files owned by container users. Only mount
    # this test's private directory, after all writers have stopped.
    if [[ -d "$root/data" || -d "$root/restored" ]]; then
        docker run --rm --pull=never --network none --user 0:0 \
            -v "$root:/scratch:rw,z" --entrypoint find postgres:16 \
            /scratch -xdev -mindepth 1 -delete
        rmdir "$root"
    else
        python3 -c 'import shutil, sys; shutil.rmtree(sys.argv[1])' "$root"
    fi
}
trap cleanup EXIT
schema() {
    docker compose exec -T db sh -ec 'psql -At -U "$POSTGRES_USER" "$POSTGRES_DB" -c "select version_num from alembic_version"'
}
key_hash() {
    docker compose exec -T backend sha256sum /keys/SECRET_KEY
}
verify() {
    python3 "$here/test-first-run.py" --verify
    test "$(key_hash)" = "$key"
}
docker compose up -d --wait --wait-timeout 300
python3 "$here/test-first-run.py"
before=$(schema)
test -n "$before"
key=$(key_hash)
test -n "$key"
bash streamarr.sh backup
snapshots=(snapshots/*)
test "${#snapshots[@]}" = 1
snapshot=${snapshots[0]}

# Stop old writers before running migrations on the existing data.
docker compose down --timeout 30
cp "$here/../../deployment/docker/docker-compose.yml" compose.yaml
printf 'IMAGE_TAG=%s\n' "$candidate" >.env
docker compose up -d --wait --wait-timeout 300
after=$(schema)
test -n "$after" && test "$before" != "$after" || exit 1
verify
echo "Upgrade verified: $before -> $after"
docker compose down --timeout 30

# Roll back with the original release and a fresh destination. Never run
# the old application against a database upgraded by a newer release.
cp "$snapshot/compose.yaml" compose.yaml
cp "$snapshot/.env" .env
export DATA_DIR="$root/restored"
bash streamarr.sh restore "$snapshot"
test "$(schema)" = "$before"
verify
echo "Rollback verified: $before"
