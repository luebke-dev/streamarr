"""Give cores that write to system/ a private home and read-only firmware."""

import json
import sys
from pathlib import Path


def directory(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("A private system directory must not be a symlink")
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def prepare(manifest: dict, core: str, firmware: Path) -> Path | None:
    spec = manifest["private_systems"].get(core)
    if not spec:
        return None

    home = Path(manifest["home"])
    system = directory(home / "system")
    # The private directory also exists for cores with no required firmware.
    core_root = Path(spec["save_folder"]).relative_to("system").parts[0]
    if core_root == "..":
        raise ValueError("Unsafe system path")
    directory(system / core_root)
    # Only link declared inputs. Never replace a player's file or expose the
    # whole firmware mount as the directory where the core writes game data.
    for name in spec["read_only"]:
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe firmware entry")
        source = firmware / relative
        if not source.exists():
            continue
        if source.resolve() != source:
            raise ValueError("Unsafe firmware link")
        parent = system
        for part in relative.parts[:-1]:
            parent = directory(parent / part)
        link = parent / relative.name
        if link.is_symlink() and link.readlink() == source:
            continue
        link.symlink_to(source, target_is_directory=source.is_dir())
    return system


if __name__ == "__main__":
    config = json.loads(Path(__file__).with_name("runner.json").read_text())
    key = Path(sys.argv[1]).name.removesuffix("_libretro.so")
    folder = prepare(config, key, Path("/system"))
    if folder:
        print(f'system_directory = "{folder}"')
