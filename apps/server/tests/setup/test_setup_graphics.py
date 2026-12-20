from streamarr.modules.setup.services import setup_graphics


def test_host_gpu_is_listed_once_without_exposing_identifiers(tmp_path, monkeypatch):
    address = "0000:01:00.0"
    gpu = tmp_path / "proc/driver/nvidia/gpus" / address
    gpu.mkdir(parents=True)
    (gpu / "information").write_text(
        "Model: RTX 5090\nDevice Minor: 0\nGPU UUID: private"
    )
    (gpu / "vendor").write_text("0x10de")
    for node in ("card1", "renderD129"):
        drm = tmp_path / "sys/class/drm" / node
        drm.mkdir(parents=True)
        (drm / "device").symlink_to(gpu)

    info = setup_graphics.inventory({}, tmp_path)
    assert len(info["devices"]) == 1
    row = info["devices"][0]
    assert row["name"] == "RTX 5090"
    assert (
        address not in str(info)
        and "private" not in str(info)
        and "/dev/" not in str(info)
    )
    assert setup_graphics.assignments(
        dict.fromkeys(("video", "gaming", "ai"), row["id"]), tmp_path
    ) == {
        "transcoding.hardware_acceleration_device": "nvidia:0",
        "transcoding.hardware_acceleration": True,
        "lightrays.render_node": "gpu:" + row["id"],
        "computing.ai_device": "0",
    }
    monkeypatch.setattr(
        setup_graphics, "detect_hardware_acceleration", lambda: {"type": "nvenc"}
    )
    info = setup_graphics.inventory(
        {"transcoding.hardware_acceleration": True}, tmp_path
    )
    assert info["devices"][0]["transcoding"]
    assert not info["devices"][0]["accessible"]


def test_no_gpu(tmp_path):
    assert setup_graphics.inventory({}, tmp_path) == {"devices": [], "encoder": "cpu"}


def test_quick_sync_device_selection(tmp_path, monkeypatch):
    for index in ("128", "129"):
        node = tmp_path / "dev/dri" / ("renderD" + index)
        node.parent.mkdir(parents=True, exist_ok=True)
        node.touch()
        hw = tmp_path / "sys/class/drm" / node.name
        hw.mkdir(parents=True)
        (hw / "vendor").write_text("0x8086")
        (hw / "device").symlink_to(hw)
    monkeypatch.setattr(
        setup_graphics, "detect_hardware_acceleration", lambda: {"type": "qsv"}
    )
    info = setup_graphics.inventory(
        {
            "transcoding.hardware_acceleration": True,
            "transcoding.hardware_acceleration_device": "/dev/dri/renderD129",
        },
        tmp_path,
    )
    assert [row["transcoding"] for row in info["devices"]] == [False, True]


def test_virtual_gpu_excluded(tmp_path):
    import pytest

    hw = tmp_path / "sys/class/drm/renderD128/device"
    hw.mkdir(parents=True)
    (hw / "vendor").write_text("0x1af4")
    assert not setup_graphics.inventory({}, tmp_path)["devices"]
    with pytest.raises(ValueError):
        setup_graphics.assignments({"gaming": "/dev/dri/renderD128"}, tmp_path)


def test_amd_render_number_change_and_encoder(tmp_path, monkeypatch):
    from streamarr.modules.computing.services.computing import selected_acceleration
    from streamarr.modules.transcoding.services.ffmpeg_command import (
        build_ffmpeg_command,
    )

    hw = tmp_path / "sys/class/drm/renderD129"
    hw.mkdir(parents=True)
    physical = tmp_path / "0000:01:00.0"
    physical.mkdir()
    (physical / "vendor").write_text("0x1002")
    (hw / "device").symlink_to(physical)
    key = setup_graphics.inventory({}, tmp_path)["devices"][0]["id"]
    saved = setup_graphics.assignments({"video": key, "gaming": key}, tmp_path)
    hw.rename(hw.with_name("renderD130"))
    monkeypatch.setattr(setup_graphics, "detect_hardware_acceleration", lambda: {})
    scans = []
    original = setup_graphics._graphics_nodes

    def counted(root):
        scans.append(root)
        return original(root)

    monkeypatch.setattr(setup_graphics, "_graphics_nodes", counted)
    info = setup_graphics.inventory(saved, tmp_path)
    assert scans == [tmp_path]
    missing = {**saved, "transcoding.hardware_acceleration_device": "gpu:missing"}
    monkeypatch.setattr(
        setup_graphics, "detect_hardware_acceleration", lambda: {"type": "nvenc"}
    )
    assert setup_graphics.inventory(missing, tmp_path)["encoder"] == "cpu"
    assert info["encoder"] == "vaapi" and info["devices"][0]["transcoding"]
    assert "/dev/" not in str(info)
    assert (
        setup_graphics.resolve_gpu(saved["lightrays.render_node"], "gaming", tmp_path)
        == "/dev/dri/renderD130"
    )
    video = setup_graphics.resolve_gpu(
        saved["transcoding.hardware_acceleration_device"], "video", tmp_path
    )
    assert video == "vaapi:/dev/dri/renderD130"
    assert (
        setup_graphics.resolve_gpu(
            saved["transcoding.hardware_acceleration_device"],
            "video",
            tmp_path,
            codec="av1",
        )
        == "software"
    )
    args = build_ffmpeg_command(
        "in",
        "out",
        "seg",
        6,
        "h264",
        "aac",
        None,
        "128k",
        0,
        None,
        None,
        None,
        False,
        selected_acceleration(video),
    )
    assert "h264_vaapi" in args and "/dev/dri/renderD130" in args
    assert "hwupload" in args[args.index("-vf") + 1]
