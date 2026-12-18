"""Start Taskiq with one metrics listener for the entire worker pool."""

import atexit
import logging
import os
import sys
import tempfile

logger = logging.getLogger(__name__)


def start_metrics():
    # Prometheus selects its storage at import time. Each supervisor needs
    # fresh files, including when a container restarts with a persistent /tmp.
    directory = tempfile.TemporaryDirectory(prefix="streamarr-worker-")
    atexit.register(directory.cleanup)
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = directory.name

    from prometheus_client import CollectorRegistry, multiprocess

    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    return serve_metrics(registry)


def serve_metrics(registry=None):
    """Metrics bind failures must never take down task processing."""
    from prometheus_client import REGISTRY, start_http_server

    port = os.getenv("WORKER_METRICS_PORT", "9100")
    try:
        server, _ = start_http_server(
            int(port), registry=registry if registry is not None else REGISTRY
        )
    except (OSError, ValueError, OverflowError) as exc:
        logger.warning("Cannot serve worker metrics on port %s: %s", port, exc)
        return None
    return server


def main():
    # Never fork the supervisor's HTTP thread or its listening socket.
    import multiprocessing

    if sys.platform != "darwin":  # Taskiq selects spawn itself on macOS.
        multiprocessing.set_start_method("spawn")
    server = start_metrics()
    from taskiq.cli.worker.cmd import WorkerCMD

    try:
        return WorkerCMD().exec(["streamarr.worker:broker", *sys.argv[1:]])
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    sys.exit(main())
