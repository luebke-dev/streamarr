"""Build the simulated provider's replies for the generated test files."""

import json
import os
from pathlib import Path

from test_extractor import audio, fmt, response, search_page, webpage

root = Path(os.environ["STREAMARR_FIXTURE_DIR"])
old = json.dumps(response).encode()
for item, file, suffix in (
    (audio, "recording.m4a", "audio"),
    (fmt, "trailer.mp4", "video"),
):
    item["contentLength"] = str((root / file).stat().st_size)
    item["url"] += "?" + suffix
new = json.dumps(response).encode()
(root / "watch.html").write_bytes(webpage.replace(old, new))
(root / "player.json").write_bytes(new)
(root / "search.json").write_text(json.dumps(search_page()))
