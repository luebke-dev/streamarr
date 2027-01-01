#!/usr/bin/env bash
# Upgrade a released stack and restore its backup in a disposable, loopback-only project.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
candidate=${1:?Pass the candidate image tag}
[[ $candidate =~ ^[[:alnum:]_][[:alnum:]_.-]{0,127}$ ]] || exit 2
baseline=${2:-2026.12.0-rc.2}
[[ $candidate != "$baseline" ]] || { echo "Candidate and baseline must differ" >&2; exit 2; }
baseline_runner=lightrays
# Pin the released Compose file itself so moving paths or rewriting history
# cannot change which configuration is paired with the baseline images.
case "$baseline" in
    2026.12.0-beta.2)
        baseline_compose_blob=a391cd58ecbb2739b509b9171e040024a3a3bb9d
        expected_schema=tmdbscope001
        expected_grants='[]'
        ;;
    2026.12.0-beta.3)
        baseline_compose_blob=fcb153a32802b174b70952c9c0a01a3322e0ea7c
        expected_schema=billinglink001
        expected_grants='["activity"]'
        ;;
    2026.12.0-beta.4)
        baseline_compose_blob=5ba9028c6633906c28e742929e21f3bb34c69be7
        expected_schema=plays001
        expected_grants='["activity"]'
        baseline_runner=coordinator
        ;;
    2026.12.0-rc.2)
        baseline_compose_blob=e779943c61777a95da1858a36822d6ede919216e
        expected_schema=assistant002
        expected_grants='["activity"]'
        baseline_runner=coordinator
        ;;
    *) echo "Unsupported upgrade baseline: $baseline" >&2; exit 2 ;;
esac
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
unset COMPOSE_ENV_FILES COMPOSE_FILE COMPOSE_PROFILES IMAGE_TAG DATA_DIR REGISTRY STREAMARR_TEST_SETUP_KEY
git -C "$here" cat-file blob "$baseline_compose_blob" >compose.yaml
bash "$here/../../deployment/streamarr.sh" --bundle >streamarr.sh
printf 'IMAGE_TAG=%s\n' "$baseline" >.env
# Digest-pinned Postgres images need not have a local postgres:16 tag.
db_image=$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["db"]["image"])')
cleanup() {
    if (( $? != 0 )); then
        docker compose ps -a || true
        docker compose logs --tail=40 coordinator || true
    fi
    docker compose down --volumes --remove-orphans --timeout 15 || return 1
    cd "$here"
    # Postgres and init create files owned by container users. Only mount
    # this test's private directory, after all writers have stopped.
    if [[ -d "$root/data" || -d "$root/restored" ]]; then
        docker run --rm --pull=never --network none --user 0:0 \
            -v "$root:/scratch:rw,z" --entrypoint find "$db_image" \
            /scratch -xdev -mindepth 1 -delete
        rmdir "$root"
    else
        python3 -c 'import shutil, sys; shutil.rmtree(sys.argv[1])' "$root"
    fi
}
trap cleanup EXIT
sql() {
    docker compose exec -T db sh -ec 'psql -qAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" "$POSTGRES_DB"'
}
schema() {
    sql <<< 'SELECT version_num FROM alembic_version'
}
verify_backend_image() {
    local image
    image=$(docker inspect --format '{{.Config.Image}}' "$(docker compose ps -q backend)")
    if [[ $image != */streamarr-backend:"$1" ]]; then
        echo "Expected backend tag $1, running $image" >&2
        exit 1
    fi
}
library_state() {
    sql <<'SQL'
SELECT guid, type, path, enabled FROM libraries ORDER BY guid;
SELECT u.guid, u.email, f.guid, f.library_guid, f.file_path, h.media_item_guid, h.progress_seconds
FROM viewing_history h JOIN "user" u ON u.guid = h.user_guid
JOIN media_file f ON f.media_item_guid = h.media_item_guid
WHERE f.file_path = '/library/movies/Upgrade.webm';
SELECT guid, user_guid, status, progress FROM download WHERE title = 'Paused fixture';
SELECT guid, kind, docker_image, state_scope, env FROM container_profile WHERE name = 'upgrade-fixture';
SQL
}
key_hash() {
    docker compose exec -T backend sha256sum /keys/SECRET_KEY
}
runner_key_hash() {
    docker compose exec -T backend sha256sum "/keys/${1^^}_JWT_SECRET" | cut -d' ' -f1
}
verify_runner() {
    local namespace=$1
    test "$(runner_key_hash "$namespace")" = "$runner_key"
    test "$(sql <<<"SELECT extra_data = '{\"$namespace\":{\"profile\":\"upgrade-fixture\",\"app_ref\":\"123\"},\"other\":true}'::jsonb FROM media_item WHERE title = 'Game upgrade fixture'")" = t
    test "$(sql <<<"SELECT value::jsonb->0->>'id' FROM settings WHERE key='computing.${namespace}_hosts'")" = default
    test "$(sql <<<"SELECT value::jsonb FROM settings WHERE key='$namespace.inactivity_notification'")" = 30
}
verify() {
    python3 "$here/test-first-run.py" --verify "$@"
    test "$(key_hash)" = "$key"
    test "$(library_state)" = "$original"
    if [[ $(schema) != tmdbscope001 ]]; then
        test "$(sql <<<"SELECT mcp_permissions::jsonb FROM api_key WHERE name = 'Fixture'")" = "$expected_grants"
    fi
}
docker compose up -d --wait --wait-timeout 300
verify_backend_image "$baseline"
setup_key=$(docker compose run -T --rm --no-deps backend python -m streamarr.runtime.setup_key)
[[ "$setup_key" =~ ^[a-zA-Z0-9_-]{32}$ ]]
STREAMARR_TEST_SETUP_KEY="$setup_key" python3 "$here/test-first-run.py"
unset setup_key
before=$(schema)
test "$before" = "$expected_schema"
sql <<'SQL'
WITH movie AS (
    INSERT INTO media_item (guid, title, media_type, availability_status, monitored, created_at, updated_at)
    VALUES (gen_random_uuid(), 'Upgrade', 'MOVIES', 'AVAILABLE', false, now(), now())
    RETURNING guid
), file AS (
    INSERT INTO media_file (guid, library_guid, media_item_guid, file_path, created_at, updated_at)
    SELECT gen_random_uuid(), libraries.guid, movie.guid, '/library/movies/Upgrade.webm', now(), now()
    FROM libraries, movie WHERE libraries.type = 'MOVIES'
    RETURNING media_item_guid
)
INSERT INTO viewing_history (user_guid, media_item_guid, progress_seconds, progress_percentage, is_completed)
SELECT "user".guid, file.media_item_guid, 31, 25, false FROM "user", file;
SELECT to_regclass('public.media_case') IS NOT NULL AS shared_cases \gset
\if :shared_cases
INSERT INTO media_case (guid, user_guid, media_item_guid, kind, quality, status, thread, dispatch_id)
SELECT gen_random_uuid(), user_guid, media_item_guid, 'request', 'hd', 'queued',
       '[{"text":"Please add"}]', gen_random_uuid() FROM viewing_history;
INSERT INTO media_case (guid, user_guid, media_item_guid, kind, quality, status, thread)
SELECT gen_random_uuid(), user_guid, media_item_guid, 'broken_file', 'auto', 'pending',
       '[{"text":"No picture"}]' FROM viewing_history;
\else
INSERT INTO media_request (guid, user_guid, media_item_guid, status, thread, dispatch_id)
SELECT gen_random_uuid(), user_guid, media_item_guid, 'queued', '[{"text":"Please add"}]', gen_random_uuid() FROM viewing_history;
INSERT INTO media_issue (guid, user_guid, media_item_guid, reason, status, thread)
SELECT gen_random_uuid(), user_guid, media_item_guid, 'broken_file', 'pending', '[{"text":"No picture"}]' FROM viewing_history;
\endif
WITH client AS (
    INSERT INTO downloader (label, type, host, ssl, verify_ssl)
    VALUES ('Fixture', 'usenet_downloader', 'http://127.0.0.1:1', false, true)
    RETURNING guid
)
INSERT INTO download (title, type, downloader_id, user_guid, status, progress)
SELECT 'Paused fixture', 'nzb', client.guid, "user".guid, 'Paused', 35 FROM client, "user";
INSERT INTO api_key (guid, user_guid, name, key_prefix, key_hash, created_at)
SELECT gen_random_uuid(), guid, 'Fixture', 'unused', 'disabled', now() FROM "user";
INSERT INTO container_profile (name, kind, docker_image, env, state_scope)
VALUES ('upgrade-fixture', 'steam', 'example.invalid/custom:1', '{"FLAG":"test"}', 'user');
SQL
sql <<SQL
INSERT INTO media_item (guid, title, media_type, availability_status, monitored, created_at, updated_at, extra_data)
VALUES (gen_random_uuid(), 'Game upgrade fixture', 'GAMES', 'AVAILABLE', false, now(), now(),
        '{"$baseline_runner":{"profile":"upgrade-fixture","app_ref":"123"},"other":true}');
INSERT INTO settings (id, key, value, created_at, updated_at)
VALUES (gen_random_uuid(), 'computing.${baseline_runner}_hosts', '[{"id":"default"}]', now(), now()),
       (gen_random_uuid(), '$baseline_runner.inactivity_notification', '30', now(), now())
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;
SQL
if [[ $expected_grants != '[]' ]]; then
    sql <<<"UPDATE api_key SET mcp_permissions = '$expected_grants' WHERE name = 'Fixture'"
fi
original=$(library_state)
request_sql='SELECT guid, user_guid, media_item_guid, status, thread, dispatch_id FROM media_request'
issue_sql='SELECT guid, user_guid, media_item_guid, status, thread, reason FROM media_issue WHERE automation_state IS NULL'
if [[ $baseline_runner == coordinator ]]; then
    request=$(sql <<<"$request_sql")
    issue=$(sql <<<"$issue_sql")
else
    request=$(sql <<<"SELECT guid, user_guid, media_item_guid, status, thread, dispatch_id FROM media_case WHERE kind='request'")
    issue=$(sql <<<"SELECT guid, user_guid, media_item_guid, status, thread, kind FROM media_case WHERE kind='broken_file'")
fi
test -n "$request" && test -n "$issue" || exit 1
grep -Fq '|/library/movies/Upgrade.webm|' <<<"$original"
grep -Fq '|Paused|35' <<<"$original"
# Game saves stay in persistent storage. They are outside the database backup.
docker compose exec -T backend sh -ec 'printf "saved" > /user-data/upgrade-test.save'
key=$(key_hash)
test -n "$key"
runner_key=$(runner_key_hash "$baseline_runner")
test -n "$runner_key"
# Write only the test profile in the current baseline's state directory.
docker compose run --rm --no-deps -T --entrypoint sh init -ec '
    mkdir -p "/state/$1/state/apps_state"
    printf "game profile" > "/state/$1/state/apps_state/upgrade-test"
' sh "$baseline_runner"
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
# Releases can share a schema. Check the actual running image and its migration
# head, then read the old job through the candidate's authenticated queue API.
verify_backend_image "$candidate"
head=$(docker compose exec -T backend /app/.venv/bin/alembic heads)
if [[ -z $after || "$head" != "$after (head)" ]]; then
    echo "Expected migration head $head, found schema $after" >&2
    exit 1
fi
verify --check-queue
verify_runner coordinator
test "$(sql <<<"$request_sql")" = "$request"
test "$(sql <<<"$issue_sql")" = "$issue"
echo "Verified separate requests and issues, including comments and queued dispatch"
docker compose exec -T backend sh -ec 'test "$(cat /state/coordinator/apps_state/upgrade-test)" = "game profile"'
echo "Verified Coordinator key, host and game settings and persistent game profiles"
test "$(sql <<<'SELECT count(*) FROM "user" WHERE game_launchers_enabled')" = 0
test "$(sql <<<"SELECT count(*) FROM container_profile WHERE name = 'upgrade-fixture' AND launcher IS NULL")" = 1
docker compose exec -T backend sh -ec 'test "$(cat /user-data/upgrade-test.save)" = saved'
echo "Verified libraries, progress, paused download, game save, launcher isolation and MCP permissions"
echo "Upgrade verified: $before -> $after"
docker compose down --volumes --timeout 30

# Roll back with the original release and a fresh destination. Never run
# the old application against a database upgraded by a newer release.
cp "$snapshot/compose.yaml" compose.yaml
cp "$snapshot/.env" .env
export DATA_DIR="$root/restored"
bash streamarr.sh restore "$snapshot"
verify_backend_image "$baseline"
test "$(schema)" = "$before"
verify
verify_runner "$baseline_runner"
echo "Rollback verified: $before"
