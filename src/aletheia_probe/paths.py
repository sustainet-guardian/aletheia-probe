# SPDX-License-Identifier: MIT
"""Directories for configuration, data, downloads, logs and run state.

If the environment variable ``ALETHEIA_PROBE_HOME`` is set, all of them are
that one directory. Otherwise they are the user directories of the
operating system (via ``platformdirs``), for example on Linux:

- configuration: ``~/.config/aletheia-probe``
- data (cache database, DOAJ and Scopus files): ``~/.local/share/aletheia-probe``
- downloads that can be fetched again (DBLP dump): ``~/.cache/aletheia-probe``
- logs: ``~/.local/state/aletheia-probe/log``
- run state (mass-eval and json checkpoints): ``~/.local/state/aletheia-probe``

The directories are not created here; the code that writes a file creates
its directory.
"""

import os
from pathlib import Path

import platformdirs


APP_NAME = "aletheia-probe"
HOME_ENV_VAR = "ALETHEIA_PROBE_HOME"


def _home() -> Path | None:
    value = os.environ.get(HOME_ENV_VAR)
    return Path(value).expanduser().resolve() if value else None


def config_dir() -> Path:
    """Directory of ``config.yaml``."""
    return _home() or platformdirs.user_config_path(APP_NAME, appauthor=False)


def data_dir() -> Path:
    """Directory of the cache database and of data files placed by hand."""
    return _home() or platformdirs.user_data_path(APP_NAME, appauthor=False)


def download_dir() -> Path:
    """Directory of large downloads that can be fetched again."""
    return _home() or platformdirs.user_cache_path(APP_NAME, appauthor=False)


def log_dir() -> Path:
    """Directory of the log file."""
    return _home() or platformdirs.user_log_path(APP_NAME, appauthor=False)


def state_dir() -> Path:
    """Directory of checkpoint and dedupe files of mass-eval and json runs."""
    return _home() or platformdirs.user_state_path(APP_NAME, appauthor=False)


def default_cache_db_path() -> Path:
    """Default path of the cache database."""
    return data_dir() / "cache.db"


__all__ = [
    "APP_NAME",
    "HOME_ENV_VAR",
    "config_dir",
    "data_dir",
    "default_cache_db_path",
    "download_dir",
    "log_dir",
    "state_dir",
]
