"""Display the installed distribution version in Streamarr CalVer format."""

import re
from importlib.metadata import PackageNotFoundError, version


def app_version() -> str:
    try:
        return re.sub(r"(?<=\d)b(\d+)$", r"-beta.\1", version("streamarr"))
    except PackageNotFoundError:
        return "unknown"
