"""Pytest configuration and fixtures for backend tests."""

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

pytest_plugins = ("tests.computing.fixtures",)


# Set test environment variables BEFORE any streamarr imports
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
# This database is flushed before every test. Never inherit the application URL.
os.environ["REDIS_URL"] = os.environ.get("PYTEST_REDIS_URL") or "redis://localhost:6379/15"


@pytest_asyncio.fixture(autouse=True)
async def _clear_test_redis():
    import redis.asyncio as redis

    from streamarr.infrastructure.cache.redis_client import close_redis

    client = redis.from_url(os.environ["REDIS_URL"])
    if not client.connection_pool.connection_kwargs.get("db"):
        await client.aclose()
        raise RuntimeError("PYTEST_REDIS_URL must select a dedicated nonzero test database")
    try:
        await client.flushdb()
    except Exception:
        pass
    finally:
        await client.aclose()

    # Each test owns a fresh event loop. Drain the application's pool before
    # pytest closes that loop, just as the API and worker do on shutdown.
    try:
        yield
    finally:
        await close_redis()


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    """Reset the process-global settings cache between tests.

    ``streamarr.modules.settings.services.store`` keeps a ``_cache: dict[str, Any]`` at
    module scope so production hot-path reads don't hit Postgres on every
    call. In tests this is observable as values bleeding across cases
    (e.g. ``tmdb_api_key`` from one test still resolving in the next).
    Each test starts with an empty cache; production behaviour is
    unaffected because every running process has its own dict.
    """
    from streamarr.modules.settings.services import store as _settings_module

    # Admin changes also take effect in the in-memory registration policy.
    # Restore the policy with the cache when the test database is discarded.
    config = _settings_module.app_settings
    registration = config.oidc.open_registration, config.invites.enabled
    _settings_module._cache.clear()
    yield
    config.oidc.open_registration, config.invites.enabled = registration
    _settings_module._cache.clear()

# Now we can import streamarr modules safely
from sqlalchemy import event  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402

import streamarr.runtime.registry  # noqa: E402, F401
from streamarr.core.database import Base, sessionmanager  # noqa: E402
from streamarr.infrastructure.messaging.broker import broker  # noqa: E402
from streamarr.modules.users.models.user import User  # noqa: E402


@pytest.fixture(autouse=True)
def task_outbox(monkeypatch):
    """Use real task names, signatures, labels and serialization without sending jobs."""
    send = AsyncMock()
    monkeypatch.setattr(broker, "kick", send)
    # Tests of task events explicitly opt into the database-backed middleware.
    monkeypatch.setattr(broker, "middlewares", [])
    return send


@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def close_global_database():
    """Some background jobs open their own SQLite connection outside a request."""
    yield
    await sessionmanager.close()


@pytest.fixture(scope="session")
def event_loop():
    """Create an instance of the default event loop for the test session."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    # Cancel any lingering tasks so the loop can shut down cleanly.
    # Without this, background tasks (e.g. Redis subscriber loops) can
    # prevent the process from exiting after all tests have finished.
    pending = asyncio.all_tasks(loop)
    for task in pending:
        task.cancel()
    if pending:
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
    loop.close()


# Database fixtures
@pytest_asyncio.fixture(scope="function")
async def test_db_engine():
    """Create a test database engine using an in-memory SQLite database."""
    # Use SQLite in-memory for fast tests
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
    )

    # Register PostgreSQL-specific functions for SQLite compatibility
    @event.listens_for(engine.sync_engine, "connect")
    def _register_functions(dbapi_conn, connection_record):
        dbapi_conn.create_function(
            "gen_random_uuid", 0, lambda: str(uuid.uuid4())
        )

    # Auto-generate UUID guids Python-side for SQLite (since server_default
    # gen_random_uuid() doesn't return the value back to SQLAlchemy for refresh)
    @event.listens_for(Session, "before_flush")
    def _set_uuid_defaults(session, flush_context, instances):
        for obj in session.new:
            if hasattr(obj, "guid") and obj.guid is None:
                obj.guid = uuid.uuid4()

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(SQLModel.metadata.create_all)
        yield engine
    finally:
        event.remove(Session, "before_flush", _set_uuid_defaults)
        # Disposing the connection drops the entire in-memory database.
        await engine.dispose()


@pytest_asyncio.fixture(scope="function")
async def db_session(test_db_engine) -> AsyncGenerator[AsyncSession, None]:
    """Create a database session for testing."""
    async_session_maker = async_sessionmaker(
        test_db_engine, class_=AsyncSession, expire_on_commit=False
    )

    async with async_session_maker() as session:
        yield session
        await session.rollback()


# User fixtures
@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession) -> User:
    """Create a test user."""
    user = User(
        guid=uuid.uuid4(),
        email="test@example.com",
        first_name="Test",
        last_name="User",
        is_active=True,
        is_superuser=False,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def test_superuser(db_session: AsyncSession) -> User:
    """Create a test superuser."""
    user = User(
        guid=uuid.uuid4(),
        email="admin@example.com",
        first_name="Admin",
        last_name="User",
        is_active=True,
        is_superuser=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def test_user2(db_session: AsyncSession) -> User:
    """Create a second test user."""
    user = User(
        guid=uuid.uuid4(),
        email="test2@example.com",
        first_name="Test2",
        last_name="User2",
        is_active=True,
        is_superuser=False,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
def fast_mount_retries(monkeypatch):
    """Exercise mount retries without sleeping for the production cache lifetime."""
    from streamarr.modules.downloads.services import import_files

    monkeypatch.setattr(import_files, "MOUNT_RETRY_DELAYS", (0, 0))
