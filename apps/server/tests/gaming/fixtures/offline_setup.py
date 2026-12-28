"""Run with the server venv, a local Wine runner image, Zig or MinGW and rootless Podman.
No network, GPU, Docker socket, host desktop or player profile is passed through.
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import streamarr.runtime.models  # noqa: F401 -- register the server ORM before loading services
from streamarr.modules.gaming.services.installs import recipe, sessions, storage
from streamarr.modules.gaming.services.installs.contracts import Draft, Plan

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[4]


def dependency(program, action):
    return {
        "executable": program,
        "arguments": [action],
        "purpose": "Exercise a reviewed prerequisite",
        "changes": "Write one private marker",
    }


def create_job(folder, compiler, image, *, proton_version=None):
    package = folder / "fixture"
    package.mkdir()
    target = package / "setup.exe"
    cc = [compiler]
    if Path(compiler).name == "zig":
        cc.extend(["cc", "-target", "x86_64-windows-gnu"])
    if proton_version:
        from streamarr.integrations.launchers.managed import destination

        drive = destination("proton", uuid4())[:2]
        cc.append(f'-DINSTALL_DRIVE="{drive}"')
    subprocess.run(
        [
            *cc,
            "-Os",
            "-s",
            "-o",
            str(target),
            str(HERE / "installer.c"),
            "-luser32",
            "-lgdi32",
        ],
        cwd=folder,
        check=True,
    )
    for name in ("part1.bin", "part2.bin", "selective-de.bin", "optional-extra.bin"):
        (package / name).write_bytes(b"2" if name == "part2.bin" else b"1")
    plan = Plan(
        method="installer",
        runner="proton" if proton_version else "wine",
        proton_version=proton_version,
        main={"executable": "setup.exe"},
        components=["selective-de.bin"],
        required=["part1.bin", "part2.bin"],
        trusted=True,
        verified_list=True,
        working_bytes=20 * 1024**2,
        before=[dependency("setup.exe", "prepare")],
    )
    source, manifest = storage.inspect_package(package, None, library=folder)
    return SimpleNamespace(
        guid=uuid4(),
        attempt=uuid4(),
        source_path=source,
        manifest=manifest,
        plan={**plan.model_dump(), "image": image},
        components=plan.components,
        evidence={},
    )


def isolated_run(test, job, environment, phase, *, home=None):
    setup = phase == "setup"
    base = storage.folder(job.attempt, setup=setup)
    dest = f"/streamarr/builds/{job.attempt}"
    volumes = [
        (test, "/test", "ro"),
        (base / "control", "/streamarr/control", "ro"),
        (base / "files", dest, "rw" if setup else "ro"),
    ]
    if setup:
        volumes.extend(
            [
                (base / "input", "/streamarr/package", "ro"),
                (base / "reports", "/streamarr/reports", "rw"),
            ]
        )
    command = [
        "podman",
        "run",
        "--rm",
        "--pull=never",
        "--timeout=135",
        "--network=none",
        "--security-opt=no-new-privileges",
        "--cap-drop=ALL",
        "--user=1000:1000",
        "--read-only",
        "--memory=3g",
        "--cpus=3",
        "--pids-limit=512",
        "--entrypoint=/usr/bin/python3",
    ]
    if home is None:
        # The host-side manager owns the tree as 1001, the isolated runner as 1000.
        command.extend(
            [
                "--userns=keep-id:uid=1001,gid=1001",
                "--tmpfs=/home/retro:rw,nosuid,nodev,size=2g,mode=0700,U",
            ]
        )
    else:
        if home.parent != test.parent or home.is_symlink() or not home.is_dir():
            raise ValueError("Only a disposable test home can be mounted")
        command.append("--userns=keep-id:uid=1000,gid=1000")
        volumes.append((home, "/home/retro", "rw"))
    for path, target, mode in volumes:
        command.extend(["-v", f"{path}:{target}:{mode},z"])
    settings = {
        **environment,
        "STREAMARR_BUILD_TARGET": dest,
        "STREAMARR_BUILD_PHASE": phase,
        "STREAMARR_BUILD_PIN": "sha256:" + "1" * 64,
        "STREAMARR_BUILD_INSTANCE": uuid4().hex[:16],
        "STREAMARR_BUILD_STAMP": (base / "ready").read_text(),
    }
    for key, value in settings.items():
        command.extend(["-e", f"{key}={value}"])
    program = (
        ["/test/display.py"]
        if job.plan["runner"] == "wine"
        else ["-S", "/test/agent.pyz", "session", "linux"]
    )
    return subprocess.run(
        [*command, job.plan["image"], "-I", "-B", *program],
        check=True,
        timeout=155,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if job.plan["runner"] == "linux" else None,
        text=True,
    ).stdout.strip()


def prepare(folder):
    if (
        os.getuid() == 0
        or subprocess.check_output(
            ["podman", "info", "--format", "{{.Host.Security.Rootless}}"], text=True
        ).strip()
        != "true"
    ):
        raise RuntimeError("The test requires rootless Podman")
    storage.ROOT = folder / "installations"
    storage.ROOT.mkdir(mode=0o700)
    test = folder / "test"
    test.mkdir()
    runpy.run_path(str(PROJECT / "images/runners/build.py"))["package_agent"](test)
    shutil.copyfile(HERE / "isolated_display.py", test / "display.py")
    test.chmod(0o755)
    for artifact in (test / "display.py", test / "agent.pyz"):
        artifact.chmod(0o644)
    return test


def failed_check(test, job):
    # The setup reaches the last integrity check with a runnable EXE already
    # present. Existence of that file can never stand in for a successful exit.
    source = Path(job.source_path)
    part = source / "part2.bin"
    part.write_bytes(b"X")
    _, job.manifest = storage.inspect_package(source, None, library=test.parent)
    job.evidence["input"] = storage.stage(job, library=test.parent)
    environment = recipe.setup(job, int(time.time()) + 150)
    try:
        isolated_run(test, job, environment, "setup")
    except subprocess.CalledProcessError as fail:
        assert fail.returncode == 20, fail.returncode
    else:
        raise AssertionError("Corrupt final volume passed the integrity check")
    root = storage.folder(job.attempt, setup=True)
    assert (root / "files/demo.exe").is_file()
    assert storage.setup_report(job.attempt)["state"] == "failed"
    try:
        asyncio.run(sessions.confirm_finished(job))
    except storage.InstallError as refused:
        assert str(refused) == "verification_pending"
    else:
        raise AssertionError("A failed installation was accepted")
    assert not storage.folder(job.attempt, setup=False).exists()
    storage.remove_tree(job.attempt, setup=True)
    assert part.read_bytes() == b"X"
    sys.stdout.write(
        "OK failed integrity check: existing output refused, original package preserved\n"
    )
    part.write_bytes(b"2")
    job.attempt = uuid4()
    _, job.manifest = storage.inspect_package(source, None, library=test.parent)


def run(folder, compiler, image, *, negative=False, assistant=False):
    test = prepare(folder)
    job = create_job(folder, compiler, image)
    if negative:
        failed_check(test, job)
    job.evidence["input"] = storage.stage(job, library=folder)
    environment = recipe.setup(job, int(time.time()) + 150)
    assert not (
        storage.folder(job.attempt, setup=True) / "input" / "optional-extra.bin"
    ).exists()
    if assistant:
        environment["STREAMARR_FIXTURE_ASSISTANT"] = "1"
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        future = pool.submit(isolated_run, test, job, environment, "setup")
        if assistant:
            from controlled_setup import approve

            asyncio.run(approve(job, future))
        seen = set()
        while not future.done():
            seen.add(storage.progress(job.attempt)["bytes"])
            time.sleep(0.5)
        future.result()
        assert len(seen) >= 4
    assert storage.setup_report(job.attempt)["state"] == "finished"
    sys.stdout.write(f"Successful verification, observed {len(seen)} output sizes\n")
    sys.stdout.flush()
    job.evidence["version"] = storage.freeze(job)
    storage.remove_tree(job.attempt, setup=True)
    plan = Draft(
        executable="demo.exe",
        arguments=["play"],
        saves=["Save"],
        mods=["Mods"],
        writable=["Data/language.bin"],
        initialize=[dependency("demo.exe", "init")],
    )
    env = {**recipe.draft_profile(job, plan), "TEST_PRIVATE": "1"}
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        players = [pool.submit(isolated_run, test, job, env, "test") for _ in range(2)]
        for player in players:
            player.result()
    files = storage.folder(job.attempt, setup=False) / "files"
    assert sorted(p.name for p in files.iterdir()) == ["Data", "asset.bin", "demo.exe"]
    assert (files / "Data" / "language.bin").read_bytes() == b"D"
    for row in job.evidence["version"]["files"]:
        assert storage.file_digest(files, row["path"]) == row["sha256"]
    storage.remove_tree(job.attempt, setup=False)
    assert not files.exists()
    sys.stdout.write(
        json.dumps({"profiles": 2, "base_unchanged": True, "network": False}) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="x86_64-w64-mingw32-gcc")
    parser.add_argument(
        "--image", default="ghcr.io/luebke-dev/streamarr-runner-wine:main"
    )
    parser.add_argument(
        "--negative", action="store_true", help="Also test a corrupt final volume"
    )
    parser.add_argument(
        "--assistant",
        action="store_true",
        help="Drive the real test dialog through the setup agent with a deterministic visual test double",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="streamarr-offline-") as root:
        run(
            Path(root),
            args.compiler,
            args.image,
            negative=args.negative,
            assistant=args.assistant,
        )
