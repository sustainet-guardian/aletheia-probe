# SPDX-License-Identifier: MIT
"""Tests for the directories of configuration, data, logs and state (#1173)."""

from pathlib import Path

import platformdirs
import pytest

from aletheia_probe import paths


DIR_FUNCTIONS = [
    paths.config_dir,
    paths.data_dir,
    paths.download_dir,
    paths.log_dir,
    paths.state_dir,
]


@pytest.mark.parametrize("dir_function", DIR_FUNCTIONS)
def test_home_variable_puts_everything_in_one_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dir_function
) -> None:
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "home"))
    assert dir_function() == tmp_path / "home"


@pytest.mark.parametrize(
    ("dir_function", "platform_function"),
    [
        (paths.config_dir, platformdirs.user_config_path),
        (paths.data_dir, platformdirs.user_data_path),
        (paths.download_dir, platformdirs.user_cache_path),
        (paths.log_dir, platformdirs.user_log_path),
        (paths.state_dir, platformdirs.user_state_path),
    ],
)
def test_without_home_variable_user_directories_are_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dir_function, platform_function
) -> None:
    monkeypatch.delenv(paths.HOME_ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    expected = platform_function("aletheia-probe", appauthor=False)
    assert dir_function() == expected
    # Never relative to the working directory
    assert not dir_function().is_relative_to(tmp_path)


def test_directories_are_not_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "home"))
    for dir_function in DIR_FUNCTIONS:
        dir_function()
    assert not (tmp_path / "home").exists()


def test_default_cache_db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "home"))
    assert paths.default_cache_db_path() == tmp_path / "home" / "cache.db"


def test_tests_use_their_own_cache_database(tmp_path: Path) -> None:
    """The global config manager points into the test's directory."""
    from aletheia_probe.config import get_config_manager

    db_path = Path(get_config_manager().load_config().cache.db_path)

    assert db_path.is_relative_to(tmp_path)
