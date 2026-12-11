# SPDX-License-Identifier: MIT
"""Run cache calls of the backends off the event loop.

The cache API is synchronous. With the SQLite cache a call may wait up to
30 s for the database lock, and called in a coroutine it stops every other
coroutine of the process meanwhile, including their timeouts.
``run_cache_call`` runs such a call in the cache thread of the process and
lets the event loop go on.

There is one cache thread per process. Each thread has its own SQLite
connection per cache instance (see ``CacheBase``), so a single thread keeps
the number of open connections as before, and SQLite admits one writer at a
time anyway.

With the PostgreSQL cache the call runs directly: there is no lock to wait
for, and handing each short query to a thread and back cost more than it
saved (1,000 arXiv submissions, 16 workers: ``json --mode assess`` 127 s
instead of 70 s).
"""

import asyncio
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, TypeVar

from .postgresql import postgresql_enabled


T = TypeVar("T")

_executor_lock = threading.Lock()
_executor: ThreadPoolExecutor | None = None
_executor_pid: int | None = None
_direct = False


def _get_executor() -> ThreadPoolExecutor | None:
    """Return the cache thread of this process, or None to call directly.

    The thread is started on first use. A process started by fork inherits
    the executor object but not its thread, so the executor is created again
    when the process id changes; the cache backend is read at the same time.
    """
    global _executor, _executor_pid, _direct
    with _executor_lock:
        if _executor_pid != os.getpid():
            _direct = postgresql_enabled()
            _executor = (
                None
                if _direct
                else ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="aletheia-cache-io"
                )
            )
            _executor_pid = os.getpid()
        return _executor


async def run_cache_call(func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Run a synchronous cache call off the event loop and await its result.

    Args:
        func: The cache method to call
        *args: Positional arguments for ``func``
        **kwargs: Keyword arguments for ``func``

    Returns:
        What ``func`` returns; an exception it raises is raised here.
    """
    executor = _get_executor()
    if executor is None:
        return func(*args, **kwargs)
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(executor, partial(func, *args, **kwargs))
