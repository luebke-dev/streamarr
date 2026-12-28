"""Build the launch profile and the two read-only policy files from typed input."""

from __future__ import annotations

import json
import os
import shlex
import time
from pathlib import Path
from uuid import uuid4

from streamarr.integrations.launchers import private_data
from streamarr.integrations.launchers.managed import MAX_COMMANDS, operation_key

from . import engines, storage
from .contracts import Draft, Plan, Program, Step
from .storage import InstallError


def _verified(command: Program, source: dict, runner: str) -> dict:
    row = storage.executable(source["files"], command.executable, runner)
    if command.working and not any(
        item["path"].startswith(command.working + "/") for item in source["files"]
    ):
        raise InstallError("unknown_workdir")
    return {
        **command.model_dump(
            include=set(Program.model_fields) | set(Step.model_fields)
        ),
        "sha256": row["sha256"],
    }


def _main(command: Program, source: dict, runner: str) -> dict:
    main = _verified(command, source, runner)
    main["working"] = command.working or os.path.dirname(command.executable)
    return main


def _scope(job, stamp: str) -> dict:
    return {
        "attempt": str(job.attempt),
        "runner": job.plan["runner"],
        **(
            {"proton": engines.environment(job.plan)}
            if job.plan["runner"] == "proton"
            else {}
        ),
        "image": job.plan["image"],
        "runner_pin": job.plan.get("runner_pin"),
        "stamp": stamp,
    }


def _deliver(job, name: str, data: dict, *, setup: bool) -> None:
    encoded = json.dumps(data).encode()
    if len(encoded) > 65536:
        raise InstallError("recipe_too_large")
    directory = storage.folder(job.attempt, setup=setup) / "control"
    temp = directory / uuid4().hex
    with temp.open("xb") as file:
        file.write(encoded)
        os.fchmod(file.fileno(), 0o444)
        file.flush()
        os.fsync(file.fileno())
    temp.replace(directory / name)


def _environment(root: str, program: Program) -> dict:
    folder = program.working or str(Path(program.executable).parent)
    args = shlex.join(program.arguments)
    if len(args.encode()) > 4096:
        raise InstallError("recipe_too_large")
    return {
        "GAME_EXE": f"{root}/{program.executable}",
        "GAME_ARGS": args,
        "GAME_WORKING_DIR": root if folder == "." else f"{root}/{folder}",
    }


def setup(job, deadline: int) -> dict:
    source = job.evidence["input"]
    plan = Plan.model_validate(
        {k: v for k, v in job.plan.items() if k in Plan.model_fields}
    )
    if not plan.main:
        raise InstallError("invalid_executable")
    main = _main(plan.main, source, plan.runner)
    policy = {
        **_scope(job, source["stamp"]),
        "deadline": deadline,
        "main": main,
        "before": [_verified(step, source, plan.runner) for step in plan.before],
    }
    _deliver(job, "policy.json", policy, setup=True)
    job.evidence = {**job.evidence, "recipe": policy}
    return {
        **_environment("/streamarr/package", plan.main),
        **engines.environment(job.plan),
    }


def draft_profile(job, draft: Draft) -> dict:
    source = job.evidence["version"]
    runner = job.plan["runner"]
    main = _main(draft, source, runner)
    try:
        size = private_data.validate(
            draft.writable, source["files"], folders=draft.saves + draft.mods
        )
    except ValueError as exc:
        raise InstallError(str(exc)) from None
    policy = {
        **_scope(job, source["stamp"]),
        "main": main,
        "workspace": draft.workspace,
        "saves": draft.saves,
        "mods": draft.mods,
        "writable": draft.writable,
        "writable_bytes": size,
        "initialize": [_verified(step, source, runner) for step in draft.initialize],
    }
    _deliver(job, "policy.json", policy, setup=False)
    options = draft.options.model_dump(exclude_none=True)
    env = {
        **_environment(f"/streamarr/builds/{job.attempt}", draft),
        **engines.environment(job.plan),
        **{key: str(value) for key, value in options.items()},
    }
    job.profile = {
        "profile": job.plan.get("profile", runner),
        "env": env,
        "managed_build": str(job.guid),
    }
    job.evidence = {
        **job.evidence,
        "draft": draft.model_dump(),
        "policy": policy,
        "checks": [],
    }
    return env


def test_key(job) -> str:
    return storage.digest(
        [
            job.profile,
            job.evidence["policy"],
            job.host,
            job.plan["image"],
            job.plan["runner_pin"],
            job.evidence["version"]["stamp"],
        ]
    )


def dependency_paths(job) -> list[str]:
    """Only offer other binaries of this platform, never the active setup again."""
    main = (job.plan.get("main") or {}).get("executable", "").casefold()
    kind = "linux" if job.plan["runner"] == "linux" else "windows"
    return [
        row["path"]
        for row in job.evidence["input"]["files"]
        if row["kind"] == kind and row["path"].casefold() != main
    ][:30]


def request_step(job, step: Step) -> dict:
    if step.executable not in dependency_paths(job):
        raise InstallError("unsafe_response")
    source = job.evidence["input"]
    if len(job.evidence.get("steps", [])) >= MAX_COMMANDS:
        raise InstallError("step_limit")
    op = {
        **_verified(step, source, job.plan["runner"]),
        **_scope(job, source["stamp"]),
        "expires": min(job.agent["expires"], int(time.time()) + 300),
        "nonce": uuid4().hex,
        "session_id": job.session_id,
    }
    return {"operation": op, "approval": operation_key(op)}


def approve_step(job, approval: str | None) -> None:
    proposal = job.agent.get("proposal")
    if not proposal or not approval or proposal["approval"] != approval:
        raise InstallError("approval_changed")
    op = proposal["operation"]
    expected = _scope(job, job.evidence["input"]["stamp"])
    if (
        operation_key(op) != approval
        or op["executable"] not in dependency_paths(job)
        or op["expires"] <= time.time()
        or op["session_id"] != job.session_id
        or any(op[k] != v for k, v in expected.items())
        or any(s["approval"] == approval for s in job.evidence.get("steps", []))
    ):
        raise InstallError("approval_changed")
    # The runner also recomputes the digest at execution. The package mount is immutable.
    src = storage.folder(job.attempt, setup=True) / "input"
    row = storage.executable(
        job.evidence["input"]["files"], op["executable"], job.plan["runner"]
    )
    if (
        row["sha256"] != op["sha256"]
        or storage.file_digest(src, row["path"]) != op["sha256"]
    ):
        raise InstallError("changed_package")
    job.evidence = {**job.evidence, "steps": [*job.evidence.get("steps", []), proposal]}
    job.agent = {**job.agent, "proposal": None, "pending": approval}


def dispatch_step(job) -> None:
    # Only after the approval is durably consumed in the database.
    step = job.evidence["steps"][-1]
    if step["approval"] != job.agent.get("pending"):
        raise InstallError("approval_changed")
    _deliver(job, "next.json", step, setup=True)
