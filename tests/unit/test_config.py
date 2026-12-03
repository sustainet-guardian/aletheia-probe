# SPDX-License-Identifier: MIT
"""Tests for the configuration management module."""

import os
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import yaml
from pydantic import ValidationError

from aletheia_probe.config import AppConfig, CacheConfig, ConfigManager
from aletheia_probe.constants import (
    DEFAULT_BACKEND_TIMEOUT,
    DEFAULT_BACKEND_WEIGHT,
    DEFAULT_CACHE_AUTO_SYNC,
    DEFAULT_CONFIDENCE_THRESHOLD,
    DEFAULT_OUTPUT_FORMAT,
)
from aletheia_probe.models import ConfigBackend


@pytest.fixture
def temp_config_file():
    """Create a temporary config file for testing."""
    config_data = {
        "backends": {
            "test_backend": {
                "name": "test_backend",
                "enabled": True,
                "weight": 0.8,
                "timeout": 15,
                "config": {"api_key": "test_key"},
            }
        },
        "heuristics": {
            "confidence_threshold": 0.7,
            "unknown_threshold": 0.2,
            "backend_agreement_bonus": 0.15,
        },
        "output": {"format": "yaml", "verbose": True, "include_raw_data": True},
        "cache": {
            "auto_sync": False,
            "cleanup_disabled": False,
            "update_threshold_days": 14,
        },
    }

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        yaml.dump(config_data, f)
        yield Path(f.name)

    # Cleanup
    Path(f.name).unlink(missing_ok=True)


class TestConfigManager:
    """Test cases for ConfigManager functionality (loading, merging, caching, env overrides)."""

    def test_load_config_from_file(self, temp_config_file) -> None:
        """Test loading configuration from file."""
        manager = ConfigManager(temp_config_file)
        config = manager.load_config()

        assert isinstance(config, AppConfig)
        assert "test_backend" in config.backends
        assert config.backends["test_backend"].enabled
        assert config.backends["test_backend"].weight == 0.8
        assert config.heuristics.confidence_threshold == 0.7
        assert config.output.format == "yaml"
        assert config.cache.auto_sync is False

    def test_load_config_no_file(self, tmp_path) -> None:
        """Test loading default configuration when no file exists."""
        manager = ConfigManager(tmp_path / "nonexistent.yaml")
        config = manager.load_config()

        assert isinstance(config, AppConfig)
        # Should have default backends from registry
        assert len(config.backends) > 0
        assert (
            config.heuristics.confidence_threshold == DEFAULT_CONFIDENCE_THRESHOLD
        )  # Default
        assert config.output.format == DEFAULT_OUTPUT_FORMAT  # Default
        assert config.cache.auto_sync is DEFAULT_CACHE_AUTO_SYNC  # Default

    def test_load_config_caching(self, temp_config_file) -> None:
        """Test that configuration is cached after first load."""
        manager = ConfigManager(temp_config_file)

        config1 = manager.load_config()
        config2 = manager.load_config()

        assert config1 is config2  # Same object reference

    def test_deep_merge_configs(self, tmp_path) -> None:
        """Test deep merging of configuration dictionaries via load_config."""
        # Create a config file with partial overrides to test merging
        override_config = {
            "backends": {
                "doaj": {"enabled": False},  # Override enabled for existing backend
            },
            "heuristics": {"confidence_threshold": 0.8},  # Override threshold
        }
        config_file = tmp_path / "merge_test.yaml"
        config_file.write_text(yaml.dump(override_config))

        manager = ConfigManager(config_file)
        config = manager.load_config()

        # Verify merge behavior: overrides applied
        assert config.backends["doaj"].enabled is False
        # Verify merge behavior: defaults preserved for non-overridden fields
        assert config.backends["doaj"].weight == DEFAULT_BACKEND_WEIGHT
        # Verify merge behavior: other backends from defaults still present
        assert len(config.backends) > 1
        # Verify merge behavior: heuristic override applied
        assert config.heuristics.confidence_threshold == 0.8

    def test_apply_env_overrides(self, tmp_path) -> None:
        """Test environment variable overrides via load_config."""
        # Create a simple config file
        config_data = {"output": {"format": "json", "verbose": False}}
        config_file = tmp_path / "env_test.yaml"
        config_file.write_text(yaml.dump(config_data))

        env_vars = {
            "ALETHEIA_PROBE_OUTPUT_VERBOSE": "true",
            "ALETHEIA_PROBE_OUTPUT_FORMAT": "yaml",
        }

        with patch.dict(os.environ, env_vars, clear=False):
            manager = ConfigManager(config_file)
            config = manager.load_config()

        assert config.output.verbose is True
        assert config.output.format == "yaml"

    @pytest.mark.parametrize(
        ("env_var", "value", "read_back", "expected"),
        [
            (
                "ALETHEIA_PROBE_CACHE_UPDATE_THRESHOLD_DAYS",
                "14",
                lambda c: c.cache.update_threshold_days,
                14,
            ),
            (
                "ALETHEIA_PROBE_HEURISTICS_CONFIDENCE_THRESHOLD",
                "0.8",
                lambda c: c.heuristics.confidence_threshold,
                0.8,
            ),
            (
                "ALETHEIA_PROBE_CACHE_DB_PATH",
                "/tmp/override.db",
                lambda c: c.cache.db_path,
                "/tmp/override.db",
            ),
            (
                "ALETHEIA_PROBE_DATA_SOURCE_URLS_DBLP_XML_DUMP_URL",
                "https://example.org/dblp.xml.gz",
                lambda c: c.data_source_urls.dblp_xml_dump_url,
                "https://example.org/dblp.xml.gz",
            ),
            (
                "ALETHEIA_PROBE_DATA_SOURCE_PROCESSING_DOWNLOAD_CHUNK_SIZE",
                "4096",
                lambda c: c.data_source_processing.download_chunk_size,
                4096,
            ),
            (
                "ALETHEIA_PROBE_BACKENDS_CROSSREF_ANALYZER_EMAIL",
                "ci@example.org",
                lambda c: c.backends["crossref_analyzer"].email,
                "ci@example.org",
            ),
            (
                "ALETHEIA_PROBE_BACKENDS_DOAJ_ENABLED",
                "false",
                lambda c: c.backends["doaj"].enabled,
                False,
            ),
        ],
    )
    def test_env_override_with_multi_word_names(
        self, env_var, value, read_back, expected
    ) -> None:
        """Section, backend and field names containing underscores are resolved."""
        with patch.dict(os.environ, {env_var: value}, clear=False):
            config = ConfigManager(config_path=None).load_config()

        assert read_back(config) == expected

    @pytest.mark.parametrize(
        "env_var",
        [
            # misspelled field
            "ALETHEIA_PROBE_CACHE_UPDATE_THRESHOLD_DAY",
            # backend name cut short (crossref_analyzer)
            "ALETHEIA_PROBE_BACKENDS_CROSSREF_EMAIL",
            # dict field, cannot be set from one string
            "ALETHEIA_PROBE_BACKENDS_DOAJ_CONFIG",
            # section only
            "ALETHEIA_PROBE_CACHE",
        ],
    )
    def test_env_override_without_matching_field_is_rejected(self, env_var) -> None:
        """A variable that would be silently ignored fails loudly instead."""
        with (
            patch.dict(os.environ, {env_var: "1"}, clear=False),
            pytest.raises(ValueError, match=env_var),
        ):
            ConfigManager(config_path=None).load_config()

    def test_get_enabled_backends(self, temp_config_file) -> None:
        """Test getting list of enabled backend names."""
        manager = ConfigManager(temp_config_file)
        enabled = manager.get_enabled_backends()

        # Verify specific backend is present
        assert "test_backend" in enabled
        # Verify all entries are strings
        assert all(isinstance(name, str) for name in enabled)
        # Verify only enabled backends are returned
        config = manager.load_config()
        for backend_name in enabled:
            assert config.backends[backend_name].enabled is True

    def test_get_backend_config(self, temp_config_file) -> None:
        """Test getting configuration for a specific backend."""
        manager = ConfigManager(temp_config_file)
        backend_config = manager.get_backend_config("test_backend")

        assert isinstance(backend_config, ConfigBackend)
        assert backend_config.name == "test_backend"
        assert backend_config.enabled is True
        assert backend_config.weight == 0.8
        assert backend_config.timeout == 15

    def test_get_backend_config_nonexistent(self, temp_config_file) -> None:
        """Test getting configuration for non-existent backend."""
        manager = ConfigManager(temp_config_file)
        backend_config = manager.get_backend_config("nonexistent_backend")

        assert backend_config is None

    def test_get_complete_config_dict(self, temp_config_file) -> None:
        """Test getting complete configuration as dictionary."""
        manager = ConfigManager(temp_config_file)
        config_dict = manager.get_complete_config_dict()

        # Verify structure
        assert isinstance(config_dict, dict)
        assert "backends" in config_dict
        assert "heuristics" in config_dict
        assert "output" in config_dict
        assert "cache" in config_dict

        # Verify specific values from temp_config_file
        assert "test_backend" in config_dict["backends"]
        assert config_dict["backends"]["test_backend"]["enabled"] is True
        assert config_dict["backends"]["test_backend"]["weight"] == 0.8
        assert config_dict["heuristics"]["confidence_threshold"] == 0.7
        assert config_dict["output"]["format"] == "yaml"
        assert config_dict["output"]["verbose"] is True
        assert config_dict["cache"]["auto_sync"] is False

    def test_show_config(self, temp_config_file) -> None:
        """Test showing configuration in YAML format."""
        manager = ConfigManager(temp_config_file)
        config_yaml = manager.show_config()

        # Verify output is a valid YAML string
        assert isinstance(config_yaml, str)
        parsed = yaml.safe_load(config_yaml)
        assert isinstance(parsed, dict)

        # Verify structure
        assert "backends" in parsed

        # Verify specific values from temp_config_file are present in output
        assert "test_backend" in parsed["backends"]
        assert parsed["backends"]["test_backend"]["enabled"] is True
        assert parsed["backends"]["test_backend"]["weight"] == 0.8
        assert parsed["heuristics"]["confidence_threshold"] == 0.7
        assert parsed["output"]["format"] == "yaml"

    def test_find_config_file_in_config_dir(self, tmp_path, monkeypatch) -> None:
        """config.yaml is read from the configuration directory only (#1173)."""
        home = tmp_path / "home"
        monkeypatch.setenv("ALETHEIA_PROBE_HOME", str(home))
        # A config.yaml in the working directory is not read
        (tmp_path / "config.yaml").write_text("backends: {}")
        assert ConfigManager().config_path is None

        home.mkdir()
        (home / "config.yaml").write_text("backends: {}")
        assert ConfigManager().config_path == home / "config.yaml"

    def test_cache_db_path_defaults_to_data_dir(self, tmp_path, monkeypatch) -> None:
        """The default cache database is in the data directory (#1173)."""
        monkeypatch.setenv("ALETHEIA_PROBE_HOME", str(tmp_path / "home"))
        assert CacheConfig().db_path == str(tmp_path / "home" / "cache.db")

    def test_get_default_config_with_all_backends(self, temp_config_file) -> None:
        """Test getting default configuration with all available backends."""
        with patch(
            "aletheia_probe.backends.base.get_backend_registry"
        ) as mock_get_registry:
            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = [
                "backend1",
                "backend2",
                "backend3",
            ]
            # Mock get_supported_params to return empty set (no special params)
            mock_registry.get_supported_params.return_value = set()
            mock_get_registry.return_value = mock_registry

            manager = ConfigManager(temp_config_file)
            default_config = manager.get_default_config_with_all_backends()

            assert isinstance(default_config, dict)
            assert len(default_config["backends"]) == 3
            for backend_name in ["backend1", "backend2", "backend3"]:
                backend_config = default_config["backends"][backend_name]
                assert backend_config["enabled"] is True
                assert backend_config["weight"] == DEFAULT_BACKEND_WEIGHT
                assert backend_config["timeout"] == DEFAULT_BACKEND_TIMEOUT

    def test_partial_config_file(self, tmp_path) -> None:
        """Test loading configuration with only partial data."""
        partial_config = {"backends": {"test": {"enabled": False}}}
        config_file = tmp_path / "partial.yaml"
        config_file.write_text(yaml.dump(partial_config))

        manager = ConfigManager(config_file)
        config = manager.load_config()

        # Should merge with defaults
        assert isinstance(config, AppConfig)
        assert "test" in config.backends
        # Should have default values for missing fields
        assert config.heuristics.confidence_threshold == DEFAULT_CONFIDENCE_THRESHOLD
        assert config.output.format == DEFAULT_OUTPUT_FORMAT


class TestConfigModels:
    """Test Pydantic model validation for AppConfig and ConfigBackend."""

    def test_app_config_defaults(self) -> None:
        """Test AppConfig model with default values."""
        config = AppConfig()

        assert config.backends == {}
        assert config.heuristics.confidence_threshold == DEFAULT_CONFIDENCE_THRESHOLD
        assert config.output.format == DEFAULT_OUTPUT_FORMAT
        assert config.cache.auto_sync is DEFAULT_CACHE_AUTO_SYNC

    def test_app_config_validation(self) -> None:
        """Test AppConfig validation with invalid heuristics data."""
        # Invalid confidence threshold (> 1.0)
        with pytest.raises(ValidationError):
            AppConfig(heuristics={"confidence_threshold": 1.5})

    def test_config_backend_validation(self) -> None:
        """Test ConfigBackend model validation."""
        # Valid configuration
        backend = ConfigBackend(
            name="test",
            enabled=True,
            weight=0.8,
            timeout=15,
            rate_limit=100,
            config={"key": "value"},
        )
        assert backend.name == "test"
        assert backend.weight == 0.8

        # Invalid weight (negative)
        with pytest.raises(ValidationError):
            ConfigBackend(name="test", enabled=True, weight=-0.1, timeout=10)

        # Invalid timeout (zero or negative)
        with pytest.raises(ValidationError):
            ConfigBackend(name="test", enabled=True, weight=1.0, timeout=0)

        # Invalid timeout in AppConfig backends
        with pytest.raises(ValidationError):
            AppConfig(
                backends={
                    "test": ConfigBackend(
                        name="test",
                        enabled=True,
                        weight=1.0,
                        timeout=0,  # <= 0
                    )
                }
            )
