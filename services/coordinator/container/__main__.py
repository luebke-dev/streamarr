"""One JSON request over stdin from the Coordinator. No CLI secrets or paths."""

import json
import os
import sys
from pathlib import Path

from player_saves import handle
from save_files import SaveError


def main():
    os.umask(0o077)
    try:
        state = Path(os.environ.get("COORDINATOR_STATE_DIR", "/state/coordinator")).resolve(strict=True)
        return handle(state, json.loads(sys.stdin.buffer.read(8192)))
    except SaveError as exc:
        return {"error": exc.code}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"error": "invalid"}
    except (OSError, RuntimeError):
        return {"error": "storage"}


if __name__ == "__main__":
    print(json.dumps(main()))
