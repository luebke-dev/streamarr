"""Compose the library plugins and Taskiq registry for both API and worker processes."""

from taskiq.middlewares import SimpleRetryMiddleware

import streamarr.runtime.models  # noqa: F401  Register SQLAlchemy relationships.
from streamarr.infrastructure.messaging.broker import broker
from streamarr.infrastructure.messaging.task_events import WorkerTaskEventMiddleware
from streamarr.modules.acquisition import tasks as acquisition_tasks  # noqa: F401
from streamarr.modules.artwork import tasks as artwork_tasks  # noqa: F401
from streamarr.modules.automation import tasks as automation_tasks  # noqa: F401
from streamarr.modules.collections import tasks as collections_tasks  # noqa: F401
from streamarr.modules.downloads import tasks as downloads_tasks  # noqa: F401
from streamarr.modules.gaming import tasks as gaming_tasks  # noqa: F401
from streamarr.modules.gaming.jobs import game_push  # noqa: F401
from streamarr.modules.libraries import tasks as libraries_tasks  # noqa: F401
from streamarr.modules.libraries.types import register_libraries
from streamarr.modules.libraries.types.books import BookLibraryPlugin
from streamarr.modules.libraries.types.games import GameLibraryPlugin
from streamarr.modules.libraries.types.movies import MovieLibraryPlugin
from streamarr.modules.libraries.types.music import MusicLibraryPlugin
from streamarr.modules.libraries.types.shows import ShowLibraryPlugin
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

register_libraries(
    MovieLibraryPlugin(),
    ShowLibraryPlugin(),
    MusicLibraryPlugin(),
    GameLibraryPlugin(),
    BookLibraryPlugin(),
)

# Activity logging can itself queue notifications. Connect the middleware
# here, once all producers and handlers have been registered.
broker.with_middlewares(
    WorkerTaskEventMiddleware(), SimpleRetryMiddleware(default_retry_count=3)
)
