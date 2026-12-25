from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.dialects.postgresql import asyncpg

from streamarr.modules.playback.schemas.media_marker import MediaMarkerCreate
from streamarr.modules.playback.services.media_marker import MediaMarkerService


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["intro", "outro", "credits"])
async def test_generic_plan_can_infer_the_partial_index(kind):
    db = AsyncMock()
    db.execute.return_value = Mock()
    data = MediaMarkerCreate(
        marker_type=kind, start_seconds=60, end_seconds=90, label="sample"
    )
    await MediaMarkerService(db).create_marker(uuid4(), data)
    statement = db.execute.await_args.args[0]
    query = statement.compile(dialect=asyncpg.dialect()).construct_expanded_state()
    # PostgreSQL plans a prepared query without the bound values after reuse.
    # Only the constant partial-index condition must be known at plan time.
    target = query.statement.split(" ON CONFLICT ", 1)[1].split(" DO UPDATE ", 1)[0]
    assert "WHERE marker_type IN ('intro', 'outro', 'credits')" in target
    assert query.parameters["label"] == "sample"
    assert query.parameters["marker_type"] == kind
