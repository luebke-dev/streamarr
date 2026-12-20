from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest

from streamarr.runtime import server


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_bootstrap_disposes_its_own_pool(monkeypatch, fail):
    events = []

    @asynccontextmanager
    async def session():
        try:
            yield object()
        finally:
            events.append("session")

    async def close():
        events.append("pool")

    manager = Mock(session=session, close=close)
    monkeypatch.setattr(server, "DatabaseSessionManager", lambda url: manager)
    load = AsyncMock(return_value="loaded", side_effect=ValueError if fail else None)
    monkeypatch.setattr(server, "get_network_runtime_config", load)
    if fail:
        with pytest.raises(ValueError):
            await server._load_runtime_config()
    else:
        assert await server._load_runtime_config() == "loaded"
    assert events == ["session", "pool"]
