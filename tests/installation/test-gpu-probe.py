"""Run the bundled container payload without a GPU, network or Docker access."""

import contextlib
import io
import runpy
import subprocess
import sys
from unittest.mock import patch

probe = sys.argv[1]
plugin = "/usr/local/lib/gstreamer-1.0/libgstvulkan.so"


def check(device="GPU-abc1", gaming=True, *, failure=None, **replies):
    def run(args, **_):
        name = args[0]
        if name == "gst-inspect-1.0":
            assert gaming
            name = args[1]
        if name == "gst-launch-1.0":
            assert "num-buffers=3" in args
            if "vulkanupload" in args:
                assert gaming and "vulkandownload" in args
                name = "vulkan"
            else:
                assert {"nvh264enc", "nvh264dec"} <= set(args)
        response = replies.get(name, defaults[name])
        if isinstance(response, OSError):
            raise response
        return subprocess.CompletedProcess(args, int(response is None), response, "no device")

    defaults = {
        "nvidia-smi": "GPU-abc1, 600.00\n",
        "waylanddisplaysrc": "GstWaylandDisplay",
        "vulkandownload": f"Filename  {plugin}\n",
        "gst-launch-1.0": "",
        "vulkan": "",
        "vainfo": "VAProfileH264High",
    }
    output = io.StringIO()
    with (
        patch.object(sys, "argv", ["-", device, str(gaming).lower()]),
        patch("subprocess.run", side_effect=run),
        patch("ctypes.CDLL") as load,
        contextlib.redirect_stdout(output),
    ):
        load.return_value.cuInit.return_value = replies.get("cuda", 0)
        if replies.get("missing_lib"):
            load.side_effect = OSError("missing library")
        try:
            runpy.run_path(probe, run_name="__main__")
        except SystemExit as error:
            assert failure and failure in str(error), error
        else:
            assert not failure, f"Expected diagnostic {failure}"
    return output.getvalue()


assert "Vulkan upload and download passed" in check()
assert "H.264 NVENC and NVDEC passed" in check(gaming=False)
assert "VA-API initialized" in check("/dev/dri/renderD129")
assert "Warning: H.264" in check(**{"gst-launch-1.0": None})
check("/dev/dri/renderD129", vainfo="", failure="video profiles")
check("/dev/dri/renderD129", vainfo=None, failure="vainfo failed")
check(failure="exactly the selected", **{"nvidia-smi": "GPU-other, 600\n"})
check(failure="exactly the selected", **{"nvidia-smi": "GPU-abc1, 600\nGPU-extra, 600\n"})
check(failure="Cannot run nvidia-smi", **{"nvidia-smi": FileNotFoundError()})
check(failure="library unavailable", missing_lib=True)
check(failure="CUDA initialization failed", cuda=35)
check(failure="bundled GStreamer", vulkandownload="/usr/lib/gstreamer-1.0/libgstvulkan.so")
check(failure="gst-launch-1.0 failed", vulkan=None)
print("Driver checks, GPU isolation, codec warnings and plugin verification passed")
