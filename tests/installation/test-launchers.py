"""Check the real runner agent inside local images. No account, GPU or network."""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

BUILDER = Path(__file__).resolve().parents[2] / "images/runners/build.py"

# Only test data lives inside the container. Load the same archive that the
# runner entrypoint launches. No shell substitution and no writable host mount.
PROBE = r"""
import hashlib, json, os, shutil, sys, time
from pathlib import Path

archive = Path("/opt/streamarr/agent.pyz")
sys.path.insert(0, str(archive))
from inventory.launchers import agent, bootstrap
from inventory.launchers.catalog import BY_KEY
from inventory.launchers.recipes import INSTALLERS

assert os.geteuid() == 1000
assert set(BY_KEY) == set(INSTALLERS)
assert shutil.which("gamescope")
assert os.access("/opt/streamarr/start.sh", os.X_OK)
runner, declared, *keys = sys.argv[1:]
manifest = json.loads(archive.with_name("runner.json").read_text())
assert manifest == json.loads(declared)
assert manifest["home"] == str(agent.HOME)
if runner == "wine":
    from inventory.launchers import wine
    assert manifest["wine_versions"] == list(wine.VERSIONS)
    assert manifest["default_wine"] == wine.BUNDLED
    for version in wine.BUILDS:
        assert wine.executable(version).is_relative_to("/run/streamarr-packages/runtime")
    # Both pinned builds expect these shared components. A rolling package
    # update must not leave wineboot waiting on a hidden download dialog.
    for component in ("mono/wine-mono-11.3.0", "gecko/wine-gecko-2.47.4-x86",
                      "gecko/wine-gecko-2.47.4-x86_64"):
        assert (Path("/usr/share/wine") / component).is_dir(), (
            f"Missing {component}. Retest pinned Wine builds with fresh offline prefixes."
        )
if runner == "retro":
    import runpy
    prepare = runpy.run_path(str(archive.with_name("private_system.py")))["prepare"]
    firmware = agent.HOME / "firmware-test"
    (firmware / "shadPS4/sys_modules").mkdir(parents=True)
    (firmware / "PS3UPDAT.PUP").write_bytes(b"fixture")
    assert prepare(manifest, "mupen64plus_next", firmware) is None
    private = agent.HOME / "system"
    assert not private.exists()
    for core in ("rpcs3", "shadps4", "rpcs3", "shadps4"):
        assert prepare(manifest, core, firmware) == private
    assert (private / "rpcs3").is_dir()
    assert (private / "PS3UPDAT.PUP").readlink() == firmware / "PS3UPDAT.PUP"
    assert (private / "shadPS4/sys_modules").readlink() == firmware / "shadPS4/sys_modules"
    (private / "shadPS4/fonts").mkdir()
    (firmware / "shadPS4/fonts").mkdir()
    try:
        prepare(manifest, "shadps4", firmware)
    except FileExistsError:
        assert not (private / "shadPS4/fonts").is_symlink()
    else:
        raise AssertionError("Replaced a player's own directory")
    (firmware / "shadPS4/fonts").rmdir()
    (firmware / "shadPS4/fonts").symlink_to(agent.HOME)
    try:
        prepare(manifest, "shadps4", firmware)
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted a firmware symlink")
    bundled = set(manifest["bundled_cores"])
    assert bundled and bundled < set(manifest["cores"].values())
    assert {p.name for p in Path("/cores").iterdir()} == {f"{c}_libretro.so" for c in bundled}
    for core in bundled:
        assert (Path("/cores") / f"{core}_libretro.so").stat().st_size
        assert (Path("/usr/src/streamarr-cores") / f"{core}.tar.gz").stat().st_size
        assert (Path("/usr/share/licenses/streamarr-cores") / core).is_dir()
if runner == "switch2":
    assert Path("/opt/save").resolve() == agent.HOME / "save"
requirements = {
    "wine": ["wine", "wineserver", "setup_dxvk", "zenity", "qrencode"],
    "linux": ["bsdtar", "java", "zenity", "umu-run"],
    "retro": ["retroarch"],
    "ps5": ["/opt/kyty/kyty_emulator"],
    "switch": ["/opt/streamarr/standalone.sh"],
    "switch2": ["/opt/NeXo2"],
    "xvalkyrie": ["wine"],
}
for binary in requirements.get(runner, []):
    assert shutil.which(binary), binary

def write(path, data=""):
    file = agent.HOME / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(data)

write(".local/share/Steam/steamapps/appmanifest_123.acf",
      '"AppState" { "appid" "123" "name" "Fixture" "StateFlags" "4" }')
write("Games/epic/Fixture/game.exe", "fixture")
write(".config/legendary/installed.json",
      '{"Fixture":{"title":"Fixture","executable":"game.exe","install_path":"/home/retro/Games/epic/Fixture"}}')
write("Games/amazon/123/fuel.json", "{}")
write(".config/nile/manifests/123", "fixture")
write(".config/nile/installed.json", '[{"id":"123","path":"/home/retro/Games/amazon/123"}]')
write(".config/nile/library.json", '[{"product":{"id":"123","title":"Fixture"}}]')
write("Games/gog/1/Fixture/game.exe", "fixture")
write("Games/gog/1/Fixture/goggame-1.info", '{"playTasks":[{"isPrimary":true,"path":"game.exe"}],"gameId":1,"name":"Fixture"}')
write(".config/heroic_gogdl/manifests/1", "{}")
write(".local/share/PrismLauncher/instances/test/instance.cfg", "name=Fixture")
write(".local/share/PrismLauncher/instances/test/mmc-pack.json", "{}")
write(".config/itch/apps/Fixture/.itch/receipt.json.gz")
drive = ".wine/drive_c/"
write(drive + "Games/Fixture/.build.info")
write(drive + "Games/Fixture/Data/fixture")
for root in ("Program Files/EA Games", "Program Files/Rockstar Games",
             "Program Files (x86)/Ubisoft/Ubisoft Game Launcher/games"):
    write(drive + root + "/Fixture/test.exe")

sys.argv[0] = str(archive)
os.environ["STREAMARR_LAUNCHER_BINDING"] = "test"
report = agent.OUTBOX / "games.json"
for key in keys:
    assert BY_KEY[key].runner == runner
    with bootstrap._watch_inventory(runner, key):
        for i in range(80):
            if report.exists():
                break
            time.sleep(0.1)
        assert report.is_file(), key
        assert report.stat().st_uid == 1000 and report.stat().st_mode & 0o777 == 0o640
        row = json.loads(report.read_bytes())
        assert row["launcher"] == key, row
        assert [game["title"] for game in row["games"]] == ["Fixture"], row
    report.unlink()
for invalid in ("", "unknown", "steam" if runner != "linux" else "battlenet"):
    os.environ["STREAMARR_LAUNCHER"] = invalid
    agent.main(runner)
    assert not report.exists()
print(hashlib.sha256(archive.read_bytes()).hexdigest())
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument(
        "--image-prefix", help="prefix to which the runner key is appended"
    )
    parser.add_argument("runners", nargs="*", default=["all"])
    args = parser.parse_args()
    targets = json.loads(
        subprocess.check_output(
            [sys.executable, "-B", BUILDER, "--matrix", *args.runners]
        )
    )["include"]
    with tempfile.TemporaryDirectory() as context:
        subprocess.run(
            [sys.executable, "-B", BUILDER, "--context", context, "base"], check=True
        )
        digest = hashlib.sha256((Path(context) / "agent.pyz").read_bytes()).hexdigest()
    for target in targets:
        key = target["runner"]
        ref = args.image_prefix + key if args.image_prefix else target["image"]
        reported = subprocess.check_output(
            [
                args.engine,
                "run",
                "--rm",
                "-i",
                "--pull=never",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--pids-limit=32",
                "--memory=192m",
                "--tmpfs=/run/streamarr-launcher:rw,nosuid,nodev,noexec,size=2m,mode=0777",
                "--tmpfs=/home/retro:rw,nosuid,nodev,noexec,size=4m,mode=1777",
                "--entrypoint=/usr/bin/python3",
                ref,
                "-I",
                "-B",
                "-S",
                "-",
                key,
                json.dumps(
                    {k: v for k, v in target.items() if k not in ("image", "runner")}
                ),
                *target["launchers"],
            ],
            input=PROBE,
            text=True,
            timeout=90,
        )
        assert reported.strip() == digest, f"Unexpected agent on {key}"
        print(key, *target["launchers"], "OK", flush=True)


if __name__ == "__main__":
    main()
