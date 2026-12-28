"""Record SQL issued to one isolated test database during an operation."""

from contextlib import contextmanager

from sqlalchemy import event


@contextmanager
def record_sql(db_session, *, selects_only=False):
    statements = []

    def collect(_conn, _cur, statement, *_):
        if not selects_only or statement.lstrip().upper().startswith(
            ("SELECT", "WITH")
        ):
            statements.append(statement)

    engine = db_session.bind.sync_engine
    event.listen(engine, "before_cursor_execute", collect)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", collect)
