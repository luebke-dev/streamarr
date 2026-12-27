"""Player-initiated backups. Only the Coordinator selects the owner and profile."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import ludusavi
from coordinator_saves import versions
from save_files import SaveError, inspect_files, plain_path, restore_files, write_json

DEFAULT_KEEP = 10
MIN_KEEP, MAX_KEEP = 2, 30


def _now():
    return datetime.now(timezone.utc).isoformat()


def _uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise SaveError("invalid")
    return value


def _load(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16 * 1024**2:
        raise SaveError("corrupt")
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise SaveError("corrupt")
    return data


def _size(records):
    return sum(entry["size"] for entry in records.values())


def _snapshot(vault, home, records, kind, folders):
    """Publish a version only after Ludusavi copied the exact inspected files."""
    previous = versions(vault)
    if kind != "safety" and previous:
        latest = previous[-1]
        info = _load(latest / "info.json")
        if info["records"] == records and info.get("folders", []) == folders:
            if inspect_files(latest / "files", records) == records:
                return latest
    if shutil.disk_usage(vault).free < _size(records) + 32 * 1024**2:
        raise SaveError("full")
    number = max(time.time_ns(), int(previous[-1].name) + 1 if previous else 0)
    version = vault / str(number)
    with tempfile.TemporaryDirectory(dir=vault) as name:
        work = Path(name)
        stage = work / "ready"
        stage.mkdir(mode=0o700)
        files = ludusavi.export(home, records, work)
        if inspect_files(files, records) != records:
            raise SaveError("changed")
        files.rename(stage / "files")
        write_json(stage / "info.json", {
            "version": version.name, "created_at": _now(), "kind": kind,
            "folders": folders,
            "bytes": _size(records), "files": len(records), "records": records,
        })
        stage.rename(version)
    return version


def _trim(vault, keep, protected=()):
    if not MIN_KEEP <= keep <= MAX_KEEP:
        raise SaveError("invalid")
    stored = versions(vault)
    excess = len(stored) - keep
    for folder in stored:
        if excess <= 0:
            break
        if folder in protected:
            continue
        plain_path(vault, folder)
        if _load(folder / "info.json").get("version") != folder.name:
            raise SaveError("corrupt")
        shutil.rmtree(folder)
        excess -= 1


def _preview(version, selected, current):
    added = selected.keys() - current.keys()
    changed = {path for path in selected.keys() & current.keys() if selected[path] != current[path]}
    state = json.dumps([version, selected, current], sort_keys=True).encode()
    return {
        "version": version,
        "revision": hashlib.sha256(state).hexdigest(),
        "added": len(added),
        "replaced": len(changed),
        "identical": len(selected) - len(added) - len(changed),
        "untouched": len(current.keys() - selected.keys()),
        "files": [
            {"name": Path(path).name, "bytes": selected[path]["size"],
             "action": "add" if path in added else "replace"}
            for path in sorted(added | changed)[:50]
        ],
    }


def _restore(vault, home, req, current, keep, folders):
    version = req.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{19}", version):
        raise SaveError("invalid")
    folder = vault / version
    if not folder.is_dir():
        raise SaveError("not_found")
    plain_path(vault, folder / "files")
    info = _load(folder / "info.json")
    # Adding a new native save directory must not invalidate earlier versions.
    previous = info.get("folders", [])
    if previous != folders and (
        req["target"].get("emulator") != "libretro"
        or previous != [name for name in folders if "{user_id}" not in name]
    ):
        raise SaveError("unrecognized")
    selected = info["records"]
    if info["version"] != version or not selected:
        raise SaveError("corrupt")
    if inspect_files(folder / "files", selected) != selected:
        raise SaveError("corrupt")
    for path in selected.keys() - current.keys():
        # A file excluded by today's manifest is not a missing file.
        plain_path(home, home / path)
        if (home / path).exists():
            raise SaveError("unrecognized")
    preview = _preview(version, selected, current)
    if req["action"] == "preview":
        return {"preview": preview}
    if req.get("confirmed") is not True:
        raise SaveError("confirmation")
    if req.get("revision") != preview["revision"]:
        raise SaveError("changed")
    if not (preview["added"] or preview["replaced"]):
        return {"restored": version}
    safety = _snapshot(vault, home, current, "safety", folders) if current else None
    if inspect_files(home, current) != current:
        raise SaveError("changed")
    restore_files(folder / "files", home, safety / "files" if safety else None, current, selected)
    _trim(vault, keep, (folder, safety))
    return {"restored": version, "safety": safety.name if safety else None}


def _status(vault, home, settings, busy):
    summaries = []
    for version in reversed(versions(vault)):
        plain_path(vault, version)
        info = _load(version / "info.json")
        summaries.append({
            field: info[field] for field in ("version", "created_at", "kind", "files", "bytes")
        })
    last = vault / "last.json"
    return {
        "busy": busy,
        "initialized": home.is_dir(),
        "automatic": settings.get("automatic", False),
        "keep": settings.get("keep", DEFAULT_KEEP),
        "bytes": sum(v["bytes"] for v in summaries),
        "versions": summaries,
        "last": _load(last) if last.exists() else None,
    }


def _execute(vault, home, req):
    action = req["action"]
    busy = req.get("busy", False)
    config = vault / "settings.json"
    settings = _load(config) if config.exists() else {}
    if action != "after_exit":
        ludusavi.validate_storage(req["app"], req["owner"], req["target"])
    if action == "settings":
        keep = req["keep"]
        if (type(keep) is not int or not MIN_KEEP <= keep <= MAX_KEEP
                or type(req["automatic"]) is not bool):
            raise SaveError("invalid")
        settings = {"automatic": req["automatic"], "keep": keep, "target": req["target"]}
        # Apply a shorter retention period only after the next successful backup.
        write_json(config, settings)
    if action in ("settings", "status"):
        target = req["target"]
        detection = "catalog"
        if target.get("folders"):
            detection = "runner" if target.get("emulator") else "fallback"
        elif target.get("emulator"):
            detection = "unconfigured"
        return {**_status(vault, home, settings, busy), "detection": detection}
    if busy:
        raise SaveError("busy")
    after = action == "after_exit"
    if after and not settings.get("automatic"):
        return {}
    if action not in ("after_exit", "backup", "preview", "restore"):
        raise SaveError("invalid")
    target = settings["target"] if after else req["target"]
    if after:
        ludusavi.validate_storage(req["app"], req["owner"], target)
    keep = settings.get("keep", DEFAULT_KEEP)
    stamp = {"time": _now(), "action": action}
    try:
        if not home.is_dir():
            raise SaveError("not_played")
        names, method = ludusavi.discover(home, target, vault)
        stamp["method"] = method
        folders = target.get("folders", []) if method == "runner" else []
        current = inspect_files(home, names)
        if action in ("backup", "after_exit"):
            if not current:
                raise SaveError("empty")
            created = _snapshot(vault, home, current, "automatic" if after else "manual", folders)
            _trim(vault, keep, (created,))
            result = {"saved": created.name}
        else:
            result = _restore(vault, home, req, current, keep, folders)
    except (OSError, SaveError) as exc:
        error = exc if isinstance(exc, SaveError) else SaveError("storage")
        if action != "preview":
            write_json(vault / "last.json", {**stamp, "error": error.code})
        raise error
    if action != "preview":
        write_json(vault / "last.json", stamp)
    return {**_status(vault, home, settings, False), **result}


def handle(state, req):
    owner = _uuid(req["owner"])
    game = _uuid(req["game"])
    app = req["app"]
    if not app.startswith(owner + "-") or not re.fullmatch("[a-zA-Z0-9_-]{38,192}", app):
        raise SaveError("invalid")
    home = state / "apps_state" / owner / app
    vault = state / "player-saves" / owner / app / game
    plain_path(state, home)
    plain_path(state, vault)
    if req["action"] == "after_exit" and not (vault / "settings.json").is_file():
        return {}
    vault.mkdir(parents=True, mode=0o700, exist_ok=True)
    # A separate metadata lock allows settings/status during play. The game
    # lease is held by the Coordinator from before launch until the backup ends.
    with (vault / ".operation").open("a") as lock:
        try:
            flags = 0 if req["action"] == "after_exit" else fcntl.LOCK_NB
            fcntl.flock(lock, fcntl.LOCK_EX | flags)
        except BlockingIOError as exc:
            raise SaveError("busy") from exc
        return _execute(vault, home, req)
