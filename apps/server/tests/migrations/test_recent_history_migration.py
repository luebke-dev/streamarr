"""Exercise the migration independently of the test suite's create_all schema."""

import sqlalchemy as sa

from streamarr.modules.playback.models.viewing_history import ViewingHistory
from tests.migrations.fixtures import migration_database


def test_recent_history_indexes_support_both_lists_and_downgrade():
    with migration_database("history001_recent_history.py") as (conn, migration):
        conn.exec_driver_sql(
            "CREATE TABLE viewing_history (user_guid TEXT, last_watched_at DATETIME, updated_at DATETIME)"
        )
        conn.exec_driver_sql("CREATE INDEX existing ON viewing_history(user_guid)")
        migration["upgrade"]()
        migration["upgrade"]()
        for column in ("last_watched_at", "updated_at"):
            index = next(
                idx
                for idx in ViewingHistory.__table__.indexes
                if idx.columns.keys() == ["user_guid", column]
            )
            plan = conn.exec_driver_sql(
                f"EXPLAIN QUERY PLAN SELECT * FROM viewing_history WHERE user_guid = ? ORDER BY {column} DESC LIMIT 50",
                ("test",),
            )
            details = " ".join(row[-1] for row in plan)
            assert index.name in details
            assert "TEMP B-TREE" not in details
        migration["downgrade"]()
        assert [
            idx["name"] for idx in sa.inspect(conn).get_indexes("viewing_history")
        ] == ["existing"]
