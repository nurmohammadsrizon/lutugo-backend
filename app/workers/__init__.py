"""ARQ background worker configuration."""

from collections.abc import Callable
from typing import ClassVar

from arq.connections import RedisSettings

from app.core.config import get_settings
from app.workers.jobs import purge_deleted_user, shutdown, startup


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    functions: ClassVar[list[Callable[..., object]]] = [purge_deleted_user]
    on_startup = startup
    on_shutdown = shutdown
