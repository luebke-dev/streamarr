"""Compatibility entry point for installed Compose and Helm releases."""

from streamarr.runtime.worker import main

if __name__ == "__main__":
    raise SystemExit(main())
