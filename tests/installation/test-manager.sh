#!/usr/bin/env bash
# The manager must be safe to open, including from beside an older standalone
# docker-compose.yml. Never point a destructive command at the local daemon.
set -euo pipefail
tool=${1:?bundled script}
base=${2:?fixture directory}/management
mkdir -p "$base"/{bin,old,new,other}
cp "$tool" "$base/old/streamarr.sh"
cp "$base/../project/compose.yaml" "$base/old/docker-compose.yml"
cp "$base/../project/compose.yaml" "$base/new/compose.yaml"
cp "$tool" "$base/new/streamarr.sh"
echo 'services: {}' >"$base/other/compose.yaml"
for file in .env gaming.yaml runner.yaml runner-gaming.yaml compose.override.yaml; do echo 'fixture' >"$base/new/$file"; done
export PATH="$base/bin:$PATH" CALLS="$base/calls" DOCKER_HOST=unix:///var/run/docker.sock
cat >"$base/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -eu
printf '%s\n' "$*" >>"$CALLS"
case $* in
    "compose version --short") echo 2.24.0 ;;
    info) ;;
    "compose config --services") printf '%s\n' db init backend ;;
    "compose config --images") echo fixture ;;
    "compose exec -T db sh -ec pg_dump"*) if [[ ${FAIL_DUMP:-} == 1 ]]; then exit 78; fi; printf 'dump' ;;
    "compose exec -T db pg_restore -l") [[ $(cat) == dump ]] ;;
    "compose run --rm -T --no-deps --entrypoint /app/.venv/bin/python init - /state")
        exec python3 - "$STATE_FIXTURE" ;;
    "compose ps --all"|"compose stop"|"compose pull"|"compose up -d --wait --wait-timeout 300") ;;
    *) echo "Unexpected command: $*" >&2; exit 98 ;;
esac
STUB
chmod +x "$base/bin/docker"
# Every action that changes something requires confirmation in interactive mode.
for name in old new; do
    printf '%s\n' 2 n 3 n 4 n 5 n 6 n 7 n 8 '' 9 '' 10 n 0 | bash "$base/$name/streamarr.sh" >"$base/menu" 2>&1
    grep -Fq "Manage $base/$name" "$base/menu"
    [[ ! -e $CALLS && ! -d $base/$name/snapshots ]]
done
if bash "$tool" --dir "$base/other" update >"$base/invalid" 2>&1; then exit 1; fi
if bash "$tool" --dir "$base/new" remove >"$base/invalid" 2>&1; then exit 1; fi
[[ ! -e $CALLS ]]
bash "$tool" --dir "$base/old" status
grep -Fxq 'compose ps --all' "$CALLS"
if bash "$tool" --dir "$base/new" setup-key >"$base/no-tty" 2>&1; then exit 1; fi
grep -q 'private terminal' "$base/no-tty"
export STATE_FIXTURE="$base/state"
mkdir -p "$STATE_FIXTURE"/{secrets/app,usenet/data,torrent/data,coordinator/state}
printf 'test' > "$STATE_FIXTURE/secrets/app/SECRET_KEY"
printf 'test' > "$STATE_FIXTURE/secrets/app/POSTGRES_PASSWORD"
printf '{}' > "$STATE_FIXTURE/coordinator/state/runner-settings.json"
printf 'save' > "$STATE_FIXTURE/coordinator/state/never-include.save"
# Concurrent operations must stop before reaching the daemon.
: > "$CALLS"
if flock "$base/new" bash "$tool" --dir "$base/new" update >"$base/busy" 2>&1; then exit 1; fi
grep -Fq 'Another operation' "$base/busy"
[[ ! -s $CALLS ]]
# Never change a deployment after a failed backup.
if FAIL_DUMP=1 bash "$tool" --dir "$base/new" update >"$base/failed" 2>&1; then exit 1; fi
! grep -Eq '^compose (up|pull|down|stop)' "$CALLS" || exit 1
: >"$CALLS"
printf 'damaged' > "$STATE_FIXTURE/usenet/data/usenet.db"
if bash "$tool" --dir "$base/new" update >"$base/failed" 2>&1; then exit 1; fi
[[ -z $(ls -A "$base/new/snapshots") ]]
if grep -Eq '^compose (up|pull|stop|down)' "$CALLS"; then exit 1; fi
rm -- "$STATE_FIXTURE/usenet/data/usenet.db"
python3 - "$tool" "$base/new" <<'PY'
import os, sqlite3, subprocess, sys, tarfile
from pathlib import Path
root = Path(os.environ["STATE_FIXTURE"])
project = Path(sys.argv[2])
connections = {}
for path in ("usenet/data/usenet.db", "torrent/data/torrent-downloader.db"):
    db = connections[path] = sqlite3.connect(root / path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE jobs (status TEXT, priority INTEGER)")
    db.execute("INSERT INTO jobs VALUES ('paused', 9)")
    db.commit()
    db.execute("INSERT INTO jobs VALUES ('queued', 10)")
    assert Path(str(root / path) + "-wal").stat().st_size
subprocess.run(["bash",sys.argv[1],"--dir",str(project),"update"],check=True)
with tarfile.open(next(project.glob("snapshots/*/keys.tar"))) as archive:
    assert "coordinator/state/runner-settings.json" in archive.getnames()
    assert not any(name.endswith((".save","-wal","-shm")) for name in archive.getnames())
    for path, db in connections.items():
        member = archive.getmember(path)
        assert member.mode == 0o600
        destination = root / Path(path).name
        destination.write_bytes(archive.extractfile(member).read())
        recovered = sqlite3.connect(destination)
        assert recovered.execute("SELECT * FROM jobs").fetchall() == [("paused", 9)]
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 2
        recovered.close()
        db.close()
PY
[[ $(tail -n2 "$CALLS") == $'compose pull\ncompose up -d --wait --wait-timeout 300' ]]
checksums=("$base"/new/snapshots/*/SHA256SUMS)
[[ ${#checksums[@]} == 1 ]]
snapshot=$(dirname -- "${checksums[0]}")
(
    cd "$snapshot"
    sha256sum -c SHA256SUMS >/dev/null
    [[ $(stat -c %a .) == 700 ]]
    for file in .env gaming.yaml runner.yaml runner-gaming.yaml compose.override.yaml compose.yaml streamarr.sh; do cmp "$file" "$base/new/$file"; done
)
echo corrupt >"$snapshot/database.dump"
: >"$CALLS"
if bash "$tool" --dir "$base/new" restore "$snapshot" >"$base/failed" 2>&1; then exit 1; fi
! grep -Eq '^compose (run|up|stop|down)' "$CALLS" || exit 1
for action in start stop restart; do bash "$tool" --dir "$base/old" "$action"; done
[[ $(grep -c '^compose stop$' "$CALLS") == 2 && $(grep -c '^compose up ' "$CALLS") == 2 ]]
! grep -q '^compose down' "$CALLS" || exit 1
echo 'Unified management menu, confirmations, snapshots and failure handling passed'
