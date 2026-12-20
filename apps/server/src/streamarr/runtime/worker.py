"""Start Taskiq with one metrics listener for the entire worker pool."""

import atexit
import os
import sys
import tempfile

from streamarr.infrastructure.observability.listener import serve_metrics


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


def main():
    # Never fork the supervisor's HTTP thread or its listening socket.
    import multiprocessing

    if sys.platform != "darwin":  # Taskiq selects spawn itself on macOS.
        multiprocessing.set_start_method("spawn")
    server = start_metrics()
    from taskiq.cli.worker.cmd import WorkerCMD

    try:
        return WorkerCMD().exec(["streamarr.runtime.tasks:broker", *sys.argv[1:]])
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    sys.exit(main())
