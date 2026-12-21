import time
from unittest.mock import AsyncMock

import pytest

from streamarr.modules.computing.services import runners
from streamarr.modules.setup.services import setup_graphics
from tests.computing.fixtures import capabilities, gpu, node


@pytest.mark.parametrize(
    "vendor,encoder", [("NVIDIA", "nvenc"), ("AMD", "vaapi"), ("Intel", "qsv")]
)
def test_setup_uses_only_exposed_runner_devices(vendor, encoder):
    card = gpu(vendor=vendor)
    sample = capabilities(devices=[card], roles=["files", "video"])
    info = setup_graphics.inventory(node(), sample)
    assert info["encoder"] == encoder
    assert info["devices"][0]["transcoding"] and info["video_ready"]
    assert not info["gaming_ready"]
    assert "/dev/" not in str(info)
    assert setup_graphics.inventory(node(video_gpu="cpu"), sample)["encoder"] == "cpu"


def test_no_gpu_and_offline_are_distinct():
    assert setup_graphics.inventory(node(), capabilities())["video_ready"]
    assert not setup_graphics.inventory(node(), None)["runner_ready"]
    assert setup_graphics.inventory(node(roles=[]), capabilities())["devices"] == []


def test_codec_results_come_from_the_selected_runtime():
    card = gpu(vendor="Intel")
    card.tested = int(time.time())
    card.encoder = "vaapi"
    card.decode = {"hevc": False, "vp9": True}
    card.memory = 512
    data = setup_graphics.inventory(node(), capabilities(devices=[card]))
    assert data["encoder"] == "vaapi"
    row = data["devices"][0]
    assert row["memory"] == 512 and row["codecs"]["hevc"] == {
        "encode": True,
        "decode": False,
    }
    assert row["codecs"]["vp9"] == {"encode": None, "decode": True}
    assert row["codecs"]["av1"] == {"encode": False, "decode": None}
    assert (
        "codecs"
        not in setup_graphics.inventory(node(), capabilities(devices=[gpu()]))[
            "devices"
        ][0]
    )


async def test_setup_writes_the_same_policy_as_admin_and_checks_roles(monkeypatch):
    card = gpu()
    other = gpu("b", "Intel", ("video",))

    async def fetch(*_args, **_kwargs):
        return capabilities(devices=[card, other])

    monkeypatch.setattr(runners.Host, "sample", fetch)
    monkeypatch.setattr(
        runners, "registry", AsyncMock(return_value=[runners.Stored(id="default")])
    )
    saved = await setup_graphics.assignments(
        {"gaming": card.id, "video": other.id, "ai": "cpu"}, None
    )
    assert saved["computing.ai_device"] == "cpu"
    policy = saved[runners.STORAGE_KEY][0]
    assert policy["gaming_gpu"] == card.id and policy["video_gpu"] == other.id
    for invalid in [
        {"gaming": other.id},
        {"video": "/dev/dri/renderD129"},
        {"ai": card.id},
        {"bad": "cpu"},
    ]:
        with pytest.raises(ValueError):
            await setup_graphics.assignments(invalid, None)
