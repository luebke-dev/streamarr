"""Display the installed distribution version in Streamarr CalVer format."""

import re
from importlib.metadata import PackageNotFoundError, version


def app_version() -> str:
    try:
        return re.sub(
            r"(?<=\d)(b|rc)(\d+)$",
            lambda m: f"-{'beta' if m[1] == 'b' else 'rc'}.{m[2]}",
            version("streamarr"),
        )
    except PackageNotFoundError:
        return "unknown"
