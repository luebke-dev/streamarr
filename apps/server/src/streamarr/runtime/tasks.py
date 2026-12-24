"""Register all task modules before creating the scheduler."""

import streamarr.runtime.models  # noqa: F401  Register SQLAlchemy relationships.
from streamarr.infrastructure.messaging.broker import broker as broker
from streamarr.infrastructure.messaging.broker import create_scheduler
from streamarr.modules.acquisition import tasks as acquisition_tasks  # noqa: F401
from streamarr.modules.artwork import tasks as artwork_tasks  # noqa: F401
from streamarr.modules.automation import tasks as automation_tasks  # noqa: F401
from streamarr.modules.collections import tasks as collections_tasks  # noqa: F401
from streamarr.modules.downloads import tasks as downloads_tasks  # noqa: F401
from streamarr.modules.gaming import tasks as gaming_tasks  # noqa: F401
from streamarr.modules.gaming.jobs import game_push  # noqa: F401
from streamarr.modules.libraries import tasks as libraries_tasks  # noqa: F401
from streamarr.modules.media import tasks as media_tasks  # noqa: F401
from streamarr.modules.metadata import tasks as metadata_tasks  # noqa: F401
from streamarr.modules.notifications import tasks as notifications_tasks  # noqa: F401
from streamarr.modules.playback import tasks as playback_tasks  # noqa: F401
from streamarr.modules.recommendations import (
    tasks as recommendations_tasks,  # noqa: F401
)
from streamarr.modules.search import tasks as search_tasks  # noqa: F401
from streamarr.modules.search.jobs import (
    search_index as search_index_worker,  # noqa: F401
)
from streamarr.modules.storage import tasks as storage_tasks  # noqa: F401
from streamarr.modules.transcoding import tasks as transcoding_tasks  # noqa: F401
from streamarr.modules.users import tasks as users_tasks  # noqa: F401

scheduler = create_scheduler()
