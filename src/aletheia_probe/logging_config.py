# SPDX-License-Identifier: MIT
"""Logging configuration for aletheia probe tool.

This module provides a dual-logger system:
1. Detail Logger: Captures all debug/info logs to file only (for troubleshooting)
2. Status Logger: Outputs user-facing progress/status to console (stderr) and file
"""

from __future__ import annotations

import atexit
import logging
import logging.handlers
import queue
import sys
import threading
from pathlib import Path

from . import paths


# Logger names
DETAIL_LOGGER_NAME = "aletheia_probe.detail"
STATUS_LOGGER_NAME = "aletheia_probe.status"

# Levels the detail log file can be written at (``--log-level``).
LOG_LEVELS: dict[str, int] = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
}
DEFAULT_LOG_LEVEL = "debug"

# Level name of the last setup_logging() call (passed on to worker processes).
_current_level = DEFAULT_LOG_LEVEL

# Number of previous runs whose log files are kept next to the current one
# (aletheia-probe.log.1 is the previous run, .2 the one before, ...).
LOG_BACKUP_COUNT = 5

# The QueueListener owning the file handler, plus the lock guarding it.
# Kept at module level so it can be drained at exit and replaced on re-setup;
# a listener that is merely started and forgotten loses every record still
# queued when the process ends, because its monitor thread is a daemon.
_listener: logging.handlers.QueueListener | None = None
_listener_lock = threading.Lock()


def shutdown_logging() -> None:
    """Drain queued log records to the file and release the listener thread.

    Registered via atexit, and called again by setup_logging() so repeated
    setups do not leak a listener thread and an open file handle each time.
    Safe to call when no listener is active.
    """
    global _listener

    with _listener_lock:
        listener, _listener = _listener, None

    if listener is None:
        return

    # stop() drains the queue into the handlers, then joins the monitor thread.
    listener.stop()
    for handler in listener.handlers:
        handler.close()


# Runs before logging.shutdown() (atexit is LIFO and the logging module
# registers its own handler at import time, i.e. earlier than this one).
atexit.register(shutdown_logging)


class FlushingStreamHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Console handler that flushes after each message."""

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        # Only flush if the stream is not closed
        if self.stream and not self.stream.closed:
            self.flush()


def setup_logging(
    log_dir: Path | None = None,
    level: str = DEFAULT_LOG_LEVEL,
    log_name: str = "aletheia-probe.log",
) -> tuple[logging.Logger, logging.Logger]:
    """Configure dual logging system with detail and status loggers.

    Detail Logger:
        - Captures all messages at ``level`` and above (DEBUG by default)
        - Writes to file only
        - Used for verbose technical logs, API calls, data processing, etc.

    Status Logger:
        - Outputs user-facing progress and status information
        - Writes to both stderr (console) and file
        - Used for progress updates, status messages, warnings, and errors

    The file handler runs in a dedicated background thread via QueueHandler /
    QueueListener so that CephFS write latency never blocks the asyncio event
    loop.  Without this, a slow CephFS write (5–120 s is realistic under load)
    would freeze the event loop and cause asyncio.wait_for timeouts on backends
    that are otherwise healthy.

    Args:
        log_dir: Directory for log file. If None, uses ``paths.log_dir()``
        level: Lowest level written to the log file, a key of ``LOG_LEVELS``.
            Messages below it are dropped before a log record is built.
            The console output of the status logger is not affected.
        log_name: Name of the log file; worker processes of a mass evaluation
            write their own file (``aletheia-probe.worker<N>.log``).

    Returns:
        Tuple of (detail_logger, status_logger)
    """
    global _listener, _current_level

    try:
        file_level = LOG_LEVELS[level]
    except KeyError:
        raise ValueError(
            f"Invalid log level {level!r}; expected one of {', '.join(LOG_LEVELS)}"
        ) from None

    if log_dir is None:
        log_dir = paths.log_dir()

    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / log_name
    _current_level = level

    # Retire the listener from a previous setup_logging() call, flushing its
    # pending records, so neither its thread nor its file handle leaks.
    shutdown_logging()

    # Configure root logger to capture everything
    root_logger = logging.getLogger()
    root_logger.setLevel(file_level)
    for handler in root_logger.handlers[:]:
        handler.close()
    root_logger.handlers.clear()

    # ── Real file handler (runs in the QueueListener thread, not the event loop) ──
    # Each run starts a fresh log file; the previous runs' files are shifted to
    # aletheia-probe.log.1 ... .LOG_BACKUP_COUNT instead of being overwritten,
    # so e.g. a `status` call right after a `sync` keeps the sync's details.
    # maxBytes=0: no size-based rotation within a run.
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=0, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"
    )
    try:
        if log_file.stat().st_size > 0:
            file_handler.doRollover()
    except OSError:
        # Another aletheia-probe process started in the same directory is
        # rotating the same files right now. Its rotation already moves the
        # previous run aside; a failed rollover must not abort this run. The
        # handler reopens its file on the first record.
        pass
    file_handler.setLevel(file_level)
    file_formatter = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(file_formatter)

    # ── Queue-based non-blocking handler ──────────────────────────────────────
    # Loggers attach QueueHandler; a background QueueListener thread does the
    # actual file write.  The event loop thread never blocks on file I/O.
    log_queue: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    queue_handler = logging.handlers.QueueHandler(log_queue)

    listener = logging.handlers.QueueListener(
        log_queue,
        file_handler,
        respect_handler_level=True,
    )
    listener.start()
    with _listener_lock:
        _listener = listener

    # ===== Detail Logger Setup =====
    # Verbose technical details, file only.
    detail_logger = logging.getLogger(DETAIL_LOGGER_NAME)
    detail_logger.setLevel(file_level)
    for handler in detail_logger.handlers[:]:
        handler.close()
    detail_logger.handlers.clear()
    detail_logger.addHandler(queue_handler)
    detail_logger.propagate = False

    # ===== Status Logger Setup =====
    status_logger = logging.getLogger(STATUS_LOGGER_NAME)
    status_logger.setLevel(logging.INFO)
    for handler in status_logger.handlers[:]:
        handler.close()
    status_logger.handlers.clear()

    # Console formatter for status logger
    console_formatter = logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S")

    flushing_console_handler = FlushingStreamHandler(sys.stderr)
    flushing_console_handler.setLevel(logging.INFO)
    flushing_console_handler.setFormatter(console_formatter)

    status_logger.addHandler(flushing_console_handler)
    status_logger.addHandler(queue_handler)
    status_logger.propagate = False

    # Log initialization
    detail_logger.info(f"Logging initialized. Log file: {log_file}")
    detail_logger.info(f"Detail logger: {DETAIL_LOGGER_NAME}")
    detail_logger.info(f"Status logger: {STATUS_LOGGER_NAME}")

    return detail_logger, status_logger


def get_log_level() -> str:
    """Return the level name the log file is written at (``--log-level``)."""
    return _current_level


def describe_exception(exc: BaseException) -> str:
    """Describe an exception for a log message.

    Includes the exception type, because exceptions such as ``TimeoutError``
    often carry an empty message and would otherwise be logged without any
    reason.

    Args:
        exc: The exception to describe

    Returns:
        ``"Type: message"``, or just ``"Type"`` if the message is empty
    """
    name = type(exc).__name__
    message = str(exc).strip()
    return f"{name}: {message}" if message else name


def get_detail_logger() -> logging.Logger:
    """Get the detail logger for verbose technical logging.

    Use this logger for:
    - Debug information
    - API calls and responses
    - Data processing details
    - Internal state changes
    - Technical diagnostics

    Returns:
        The detail logger instance
    """
    return logging.getLogger(DETAIL_LOGGER_NAME)


def get_status_logger() -> logging.Logger:
    """Get the status logger for user-facing progress and status.

    Use this logger for:
    - Progress updates
    - Status messages
    - User-facing warnings
    - Error messages
    - Summary information

    Returns:
        The status logger instance
    """
    return logging.getLogger(STATUS_LOGGER_NAME)
