"""Run one Alembic revision in a fresh database without the application schema."""

import runpy
from contextlib import contextmanager
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

VERSIONS_DIR = Path(__file__).resolve().parents[2] / "migrations" / "versions"


@contextmanager
def migration_database(filename: str):
    revision = runpy.run_path(str(VERSIONS_DIR / filename))
    # One connection per test. Closing it must also discard the in-memory DB.
    engine = sa.create_engine("sqlite://", poolclass=sa.pool.NullPool)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        yield conn, revision
