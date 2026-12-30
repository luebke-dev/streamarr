"""Wake the existing translation worker only for committed queue changes."""

import asyncio
import logging

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

from streamarr.infrastructure.messaging.broker import worker_task

logger = logging.getLogger(__name__)
_wakeups: set[asyncio.Task] = set()


async def _wake() -> None:
    try:
        # The durable queue, leases and scheduled retry remain authoritative.
        # Neither the source text nor any connection data enter Taskiq.
        async with asyncio.timeout(3):
            await worker_task("generate_descriptions").kiq()
    except Exception as exc:
        logger.warning(
            "Translation worker will retry at its next tick (%s)", type(exc).__name__
        )


def _committed(session: Session) -> None:
    pending = session.info["translation_transactions"]
    tx = session.get_nested_transaction() or session.get_transaction()
    if tx is None or tx not in pending:
        return
    if tx.parent is not None:
        # Releasing a savepoint does not make the job visible to another connection.
        pending.add(tx.parent)
        return
    task = asyncio.create_task(_wake())
    _wakeups.add(task)
    task.add_done_callback(_wakeups.discard)


def _ended(session: Session, tx: SessionTransaction) -> None:
    session.info["translation_transactions"].discard(tx)


def wake_after_commit(db: AsyncSession) -> None:
    """One signal per transaction, even for nested season and episode imports."""
    session = db.sync_session
    if "translation_transactions" not in session.info:
        session.info["translation_transactions"] = set()
        event.listen(session, "after_commit", _committed)
        event.listen(session, "after_transaction_end", _ended)
    tx = session.get_nested_transaction() or session.get_transaction()
    if tx is not None:
        session.info["translation_transactions"].add(tx)
