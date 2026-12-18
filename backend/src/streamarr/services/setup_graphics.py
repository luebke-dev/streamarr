"""Read-only setup inventory. Never return device paths or unique hardware IDs."""

import hashlib
import json
import os
import re
import time
from pathlib import Path

import httpx

from streamarr.services.computing import detect_hardware_acceleration
from streamarr.services.lightrays import LIGHTRAYS_URL

VENDORS = {"0x8086": "Intel", "0x1002": "AMD", "0x10de": "NVIDIA", "0x1af4": "VirtIO"}


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def _report(root):
    try:
        path = root / "cache/graphics-v1.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            return {}
        data = json.loads(_read(path))
        if 0 <= time.time() - int(data["tested"]) < 30 * 86400 and isinstance(
            data["devices"], dict
        ):
            data["tested"] = int(data["tested"])
            return data
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        pass
    return {}


def inventory(settings: dict, root: Path = Path("/"), *, private=False) -> dict:
    report = _report(root)
    enabled = settings.get("transcoding.hardware_acceleration")
    config = detect_hardware_acceleration() if enabled else {}
    encoder = config.get("type") or "cpu"
    selected = settings.get("transcoding.hardware_acceleration_device")
    if selected and selected.startswith("gpu:"):
        selected = resolve_gpu(selected, "video", root)
    if selected and enabled and selected.startswith(("vaapi:", "qsv:", "nvidia:")):
        encoder = "nvenc" if selected.startswith("nvidia:") else selected.split(":")[0]
    nodes = [selected.split(":")[-1]] if selected else config.get("devices", [])
    devices = {}

    def add(key, name, node, vendor):
        row = devices.setdefault(
            key, {"name": name, "accessible": False, "transcoding": False}
        )
        row["id"] = hashlib.sha256(f"{vendor}/{key}".encode()).hexdigest()[:16]
        row["vendor"] = vendor
        if node.startswith("/dev/dri/renderD"):
            row["render"] = node
        if node.startswith("/dev/nvidia"):
            row["nvidia"] = node[len("/dev/nvidia") :]
        if os.access(root / node.lstrip("/"), os.R_OK | os.W_OK):
            row["accessible"] = True
        if (
            encoder in ("qsv", "vaapi")
            and node in nodes
            and (encoder != "qsv" or vendor == "Intel")
        ):
            row["transcoding"] = True
        if (
            encoder == "nvenc"
            and vendor == "NVIDIA"
            and (not selected or selected == "nvidia:" + row.get("nvidia", "-"))
        ):
            row["transcoding"] = True

    for path in sorted((root / "proc/driver/nvidia/gpus").glob("*/information")):
        fields = dict(
            line.split(":", 1) for line in _read(path).splitlines() if ":" in line
        )
        minor = fields.get("Device Minor", "").strip()
        if minor.isdigit():
            add(
                path.parent.name,
                fields.get("Model", "NVIDIA").strip()[:90],
                f"/dev/nvidia{minor}",
                "NVIDIA",
            )

    drm = root / "sys/class/drm"
    names = {
        p.name
        for base in (drm, root / "dev/dri")
        for p in base.glob("*")
        if re.fullmatch(r"(card|renderD)\d+", p.name)
    }
    for name in sorted(names):
        device = drm / name / "device"
        vendor = VENDORS.get(_read(device / "vendor"), "GPU")
        if vendor == "VirtIO" or _read(device / "vendor") in {
            "0x15ad",
            "0x80ee",
            "0x1414",
        }:
            continue
        model = _read(device / "product_name")[:90] or vendor
        if vendor == "AMD" and _read(device / "device") == "0x13c0":
            model = "AMD Radeon Graphics (Granite Ridge)"
        try:
            key = device.resolve(strict=True).name
        except (OSError, RuntimeError):
            key = name
        add(key, model, f"/dev/dri/{name}", vendor)
    for node in sorted((root / "dev").glob("nvidia[0-9]*")):
        if node.name[6:].isdigit() and not (root / "proc/driver/nvidia/gpus").is_dir():
            add(node.name, "NVIDIA", f"/dev/{node.name}", "NVIDIA")
    for key, row in devices.items():
        sample = report.get("devices", {}).get(key)
        if isinstance(sample, dict) and sample.get("model") in (
            row["name"],
            row["vendor"],
        ):
            codecs = sample.get("codecs")
            if isinstance(codecs, dict):
                row["codecs"] = {
                    codec: {
                        op: value if isinstance(value, bool) else None
                        for op in ("encode", "decode")
                        for value in [values.get(op)]
                    }
                    for codec, values in codecs.items()
                    if codec in ("h264", "hevc", "av1", "vp9")
                    and isinstance(values, dict)
                }
                row["tested"] = report["tested"]
            if isinstance(sample.get("memory"), int):
                row["memory"] = sample["memory"]
        row["roles"] = []
        if row.get("render"):
            row["roles"].append("gaming")
        if "nvidia" in row:
            row["roles"].extend(["video", "ai"])
        elif row.get("render") and row["vendor"] in ("AMD", "Intel"):
            row["roles"].append("video")
        if not private:
            row.pop("render", None)
            row.pop("nvidia", None)
    return {"devices": list(devices.values()), "encoder": encoder}


async def gaming_ready() -> bool:
    try:
        async with httpx.AsyncClient(timeout=0.6, trust_env=False) as client:
            response = await client.get(LIGHTRAYS_URL.rstrip("/") + "/ready")
            return (
                response.status_code == 200 and response.json().get("runtime") is True
            )
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def assignments(choices: dict, root=Path("/")) -> dict:
    """Resolve opaque selections only against locally enumerated device nodes."""
    rows = {r["id"]: r for r in inventory({}, root, private=True)["devices"]}
    result = {}
    for role, key in choices.items():
        if role not in ("gaming", "video", "ai"):
            raise ValueError("Invalid graphics role")
        if key == "auto":
            continue
        row = rows.get(key, {})
        if key != "cpu" and role not in row.get("roles", []):
            raise ValueError("Unknown graphics device")
        if role == "gaming":
            result["lightrays.render_node"] = "gpu:" + key if row else "software"
        elif role == "video":
            result["transcoding.hardware_acceleration"] = key != "cpu"
            if "nvidia" in row:
                video = "nvidia:" + row["nvidia"]
            elif "render" in row:
                video = "gpu:" + key
            else:
                video = ""
            result["transcoding.hardware_acceleration_device"] = video
        else:
            result["computing.ai_device"] = row.get("nvidia", "cpu")
    return result


def resolve_gpu(value, role, root=Path("/"), *, codec=None):
    """Resolve at launch because renderD numbers can change after a reboot."""
    if not isinstance(value, str) or not value.startswith("gpu:"):
        return value
    for row in inventory({}, root, private=True)["devices"]:
        if row["id"] == value[4:] and role in row["roles"]:
            if role == "gaming":
                return row["render"]
            encoding = "hevc" if codec == "h265" else codec
            result = row.get("codecs", {}).get(encoding, {}).get("encode")
            if result is False or (encoding == "av1" and result is None):
                return "software"
            return ("vaapi:" if row["vendor"] == "AMD" else "qsv:") + row["render"]
    return "software"
