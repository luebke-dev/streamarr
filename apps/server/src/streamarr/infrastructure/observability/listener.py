import logging
import os

logger = logging.getLogger(__name__)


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
