# SPDX-License-Identifier: MIT
"""Configuration management for the journal assessment tool."""

import copy
import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, SecretStr

from .constants import (
    DEFAULT_BACKEND_AGREEMENT_BONUS,
    DEFAULT_BACKEND_TIMEOUT,
    DEFAULT_BACKEND_WEIGHT,
    DEFAULT_CACHE_AUTO_SYNC,
    DEFAULT_CACHE_UPDATE_THRESHOLD_DAYS,
    DEFAULT_CONFIDENCE_THRESHOLD,
    DEFAULT_OUTPUT_FORMAT,
    DEFAULT_UNKNOWN_THRESHOLD,
)
from .models import ConfigBackend
from .paths import HOME_ENV_VAR, config_dir, default_cache_db_path


class HeuristicConfig(BaseModel):
    """Configuration for heuristic assessment rules."""

    confidence_threshold: float = Field(
        0.6, ge=0.0, le=1.0, description="Minimum confidence for assessment"
    )
    unknown_threshold: float = Field(
        0.3, ge=0.0, le=1.0, description="Threshold for unknown classification"
    )
    backend_agreement_bonus: float = Field(
        0.2, ge=0.0, description="Bonus for multiple backend agreement"
    )


class OutputConfig(BaseModel):
    """Configuration for output formatting."""

    format: str = Field("json", description="Output format: json, yaml, text")
    verbose: bool = Field(False, description="Include verbose output")
    include_raw_data: bool = Field(
        False, description="Include raw backend data in output"
    )


class CacheConfig(BaseModel):
    """Configuration for cache synchronization."""

    db_path: str = Field(
        default_factory=lambda: str(default_cache_db_path()),
        description="Path to the SQLite cache database file",
    )
    auto_sync: bool = Field(
        DEFAULT_CACHE_AUTO_SYNC,
        description="Enable automatic cache synchronization with backend config",
    )
    cleanup_disabled: bool = Field(
        True, description="Remove cache data for disabled backends"
    )
    update_threshold_days: int = Field(
        7, ge=1, description="Update cache if data is older than N days"
    )
    backend: str = Field(
        "sqlite",
        pattern="^(sqlite|postgresql)$",
        description=(
            "Database that holds the cache: 'sqlite' (the file db_path) or "
            "'postgresql' (a server, needs the 'postgresql' extra)"
        ),
    )
    pg_dsn: SecretStr | None = Field(
        None,
        description=(
            "PostgreSQL connection string (libpq DSN or URI) of the cache "
            "server; set it with the environment variable "
            "ALETHEIA_PROBE_CACHE_PG_DSN rather than in a file"
        ),
    )
    pg_pool_size: int = Field(
        4,
        ge=1,
        description="Connections each process keeps open to the PostgreSQL cache",
    )


class DataSourceUrlConfig(BaseModel):
    """Configuration for external data source URLs."""

    algerian_ministry_base_url: str = Field(
        "https://dgrsdt.dz/storage/revus/",
        description="Base URL for Algerian Ministry data",
    )
    retraction_watch_repo_url: str = Field(
        "https://gitlab.com/crossref/retraction-watch-data.git",
        description="Git repository URL for Retraction Watch data",
    )
    retraction_watch_csv_filename: str = Field(
        "retraction_watch.csv", description="CSV filename in Retraction Watch repo"
    )
    bealls_publishers_url: str = Field(
        "https://beallslist.net/",
        description="URL for Beall's List publishers page",
    )
    bealls_standalone_url: str = Field(
        "https://beallslist.net/standalone-journals/",
        description="URL for Beall's List standalone journals page",
    )
    # The predatoryjournals.org lists are public Google Sheets. The site that
    # embedded them is gone (the domain is for sale since December 2026,
    # #1273), so the sheets are addressed directly.
    predatory_journals_sheet_url: str = Field(
        "https://docs.google.com/spreadsheets/d/1Qa1lAlSbl7iiKddYINNsDB4wxI7uUA4IVseeLnCc5U4/export?format=csv",
        description="URL (CSV export) of the predatoryjournals.org journals sheet",
    )
    predatory_publishers_sheet_url: str = Field(
        "https://docs.google.com/spreadsheets/d/1BHM4aJljhbOAzSpkX1kXDUEvy6vxREZu5WJaDH6M1Vk/export?format=csv",
        description="URL (CSV export) of the predatoryjournals.org publishers sheet",
    )
    ugc_care_cloned_url: str = Field(
        "https://ugccare.unipune.ac.in/Apps1/User/Web/CloneJournalsNew",
        description="URL for UGC-CARE Group-I cloned journals page",
    )
    ugc_care_cloned_group2_url: str = Field(
        "https://ugccare.unipune.ac.in/Apps1/User/Web/CloneJournalsGroupIINew",
        description="URL for UGC-CARE Group-II cloned journals page",
    )
    ugc_care_delisted_group2_url: str = Field(
        "https://ugccare.unipune.ac.in/Apps1/User/Web/ScopusDelisted",
        description="URL for UGC-CARE Group-II delisted journals page",
    )
    dblp_xml_dump_url: str = Field(
        "https://dblp.org/xml/dblp.xml.gz",
        description="URL for DBLP full XML dump",
    )
    core_conference_rankings_url: str = Field(
        "https://portal.core.edu.au/conf-ranks/",
        description="URL for CORE/ICORE conference rankings portal",
    )
    core_journal_rankings_url: str = Field(
        "https://portal.core.edu.au/jnl-ranks/",
        description="URL for CORE journal rankings portal",
    )
    core_conference_default_source: str = Field(
        "ICORE2026",
        description="Default source filter for CORE conference rankings",
    )
    core_journal_default_source: str = Field(
        "CORE2020",
        description="Default source filter for CORE journal rankings",
    )
    acl_anthology_bibtex_url: str = Field(
        "https://aclanthology.org/anthology.bib.gz",
        description="URL for the ACL Anthology full BibTeX export (gzip)",
    )
    acl_anthology_venues_url: str = Field(
        "https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/json/venues.json",
        description="URL for the ACL Anthology venue series list (JSON)",
    )
    cryptobib_export_base_url: str = Field(
        "https://raw.githubusercontent.com/cryptobib/export/master/",
        description=("Base URL of the CryptoBib export (crypto.bib and abbrev0-3.bib)"),
    )
    doaj_withdrawn_log_until_2024_url: str = Field(
        "https://docs.google.com/spreadsheets/d/183mRBRqs2jOyP0qZWXN8dUd02D4vL0Mov_kgYF8HORM/gviz/tq?tqx=out:csv&gid=1650882189",
        description=(
            "URL (CSV export) of DOAJ's change log of withdrawn journals, "
            "19 March 2014 to 31 January 2024"
        ),
    )
    doaj_withdrawn_log_url: str = Field(
        "https://docs.google.com/spreadsheets/d/1Kv3MbgFSgtSDnEGkA2JacrSjunRu0umHeZCtcMeqO5E/gviz/tq?tqx=out:csv&gid=2104690845",
        description=(
            "URL (CSV export) of DOAJ's current change log of withdrawn journals, "
            "since 1 February 2024"
        ),
    )
    pubmed_nlm_medline_url: str = Field(
        "https://ftp.ncbi.nlm.nih.gov/pubmed/J_Medline.txt",
        description="URL for NCBI MEDLINE journal list flat file",
    )
    pubmed_nlm_catalog_url: str = Field(
        "https://ftp.ncbi.nlm.nih.gov/pubmed/J_Entrez.txt",
        description="URL for NCBI NLM Catalog (Entrez) journal list flat file",
    )


class DataSourceProcessingConfig(BaseModel):
    """Configuration for data source processing parameters."""

    download_chunk_size: int = Field(
        8192, ge=1024, description="Chunk size in bytes for file downloads"
    )
    url_extraction_pattern: str = Field(
        r"https?://[^\s]+",
        description="Regex pattern for extracting URLs from text",
    )
    scopus_column_mappings: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "title": ["source title", "title"],
            "issn": ["issn"],
            "eissn": ["eissn", "e-issn"],
            "publisher": ["publisher"],
            "status": ["active or inactive"],
            "quality_flag": ["discontinued"],
            "source_type": ["source type"],
            "coverage": ["coverage"],
            "open_access": ["open access"],
        },
        description="Column header mappings for Scopus Excel files",
    )


class AppConfig(BaseModel):
    """Main application configuration."""

    backends: dict[str, ConfigBackend] = Field(
        default_factory=dict, description="Backend configurations"
    )
    heuristics: HeuristicConfig = HeuristicConfig()
    output: OutputConfig = OutputConfig()
    cache: CacheConfig = CacheConfig()
    data_source_urls: DataSourceUrlConfig = DataSourceUrlConfig()
    data_source_processing: DataSourceProcessingConfig = DataSourceProcessingConfig()


ENV_OVERRIDE_PREFIX = "ALETHEIA_PROBE_"

# Field types an environment variable (a single string) can set.
_ENV_SCALAR_TYPES: tuple[Any, ...] = (
    str,
    bool,
    int,
    float,
    int | None,
    str | None,
    SecretStr | None,
)

# Backend fields settable via ALETHEIA_PROBE_BACKENDS_<BACKEND>_<FIELD>.
# "name" is the dict key itself; "config" is a free-form dict.
_ENV_SETTABLE_BACKEND_FIELDS = frozenset(
    name
    for name, info in ConfigBackend.model_fields.items()
    if name != "name" and info.annotation in _ENV_SCALAR_TYPES
)


def _split_known_prefix(
    tokens: list[str], known_names: Any
) -> list[tuple[str, list[str]]]:
    """Return every way to read the leading tokens as one of the known names.

    Args:
        tokens: Underscore-split parts of a variable name
        known_names: Container of valid names (supports ``in``)

    Returns:
        ``(name, remaining_tokens)`` pairs, longest name first; the remaining
        tokens are never empty.
    """
    return [
        ("_".join(tokens[:end]), tokens[end:])
        for end in range(len(tokens) - 1, 0, -1)
        if "_".join(tokens[:end]) in known_names
    ]


class ConfigManager:
    """Manages application configuration from files and environment."""

    def __init__(self, config_path: Path | None = None):
        self.config_path = config_path or self._find_config_file()
        self._config: AppConfig | None = None

    def _find_config_file(self) -> Path | None:
        """Return ``config.yaml`` of the configuration directory, if it exists.

        The directory is ``ALETHEIA_PROBE_HOME`` if set, otherwise the user
        configuration directory (see ``paths``). Another file can be given
        with ``--config``.
        """
        path = config_dir() / "config.yaml"
        return path if path.exists() else None

    def load_config(self) -> AppConfig:
        """Load configuration from file or create default."""
        if self._config is not None:
            return self._config

        # Start with default configuration
        default_config = self.get_default_config_with_all_backends()

        if self.config_path and self.config_path.exists():
            with open(self.config_path, encoding="utf-8") as f:
                file_config = yaml.safe_load(f) or {}

            # Deep merge file config with defaults
            config_data = self._deep_merge_configs(default_config, file_config)
        else:
            config_data = default_config

        # Ensure backend configs have required 'name' field
        # (handles new backends added via config that weren't in defaults)
        if "backends" in config_data and isinstance(config_data["backends"], dict):
            for backend_name, backend_config in config_data["backends"].items():
                if isinstance(backend_config, dict) and "name" not in backend_config:
                    backend_config["name"] = backend_name

        # Override with environment variables
        config_data = self._apply_env_overrides(config_data)

        self._config = AppConfig(**config_data)
        return self._config

    def _deep_merge_configs(
        self, default_config: dict[str, Any], override_config: dict[str, Any]
    ) -> dict[str, Any]:
        """Deep merge override config into default config recursively.

        Nested dictionaries are merged recursively rather than replaced,
        allowing partial overrides at any nesting level.

        Args:
            default_config: Base configuration with all defaults
            override_config: User-provided overrides

        Returns:
            Merged configuration
        """
        result = copy.deepcopy(default_config)

        for key, value in override_config.items():
            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                # Recursively merge ANY nested dict
                result[key] = self._deep_merge_configs(result[key], value)
            else:
                # Direct override for non-dict values or new keys
                result[key] = value

        return result

    def _apply_env_overrides(self, config_data: dict[str, Any]) -> dict[str, Any]:
        """Apply environment variable overrides to config.

        ``ALETHEIA_PROBE_<SECTION>_<FIELD>`` sets a field of a config section,
        ``ALETHEIA_PROBE_BACKENDS_<BACKEND>_<FIELD>`` a field of one backend.
        Section, backend and field names may themselves contain underscores;
        the variable name is resolved against the actual config fields and
        backend names rather than split on every underscore. The value is
        passed on as a string and converted by the config model to the
        field's type.

        Examples:
            ALETHEIA_PROBE_OUTPUT_VERBOSE=true
            ALETHEIA_PROBE_CACHE_UPDATE_THRESHOLD_DAYS=14
            ALETHEIA_PROBE_DATA_SOURCE_URLS_DBLP_XML_DUMP_URL=https://...
            ALETHEIA_PROBE_BACKENDS_CROSSREF_ANALYZER_EMAIL=me@example.org

        Args:
            config_data: Configuration dictionary to apply overrides to

        Returns:
            Configuration dictionary with environment variable overrides applied

        Raises:
            ValueError: If a variable with the prefix matches no config field.
                An override that is accepted but has no effect would go
                unnoticed, so it is rejected instead.
        """
        for key, value in sorted(os.environ.items()):
            # ALETHEIA_PROBE_HOME selects the directories, it is no config field
            if not key.startswith(ENV_OVERRIDE_PREFIX) or key == HOME_ENV_VAR:
                continue

            tokens = key[len(ENV_OVERRIDE_PREFIX) :].lower().split("_")
            path = self._resolve_env_path(tokens, config_data)
            if path is None:
                raise ValueError(
                    f"Environment variable {key} does not match any configuration "
                    f"field. Expected {ENV_OVERRIDE_PREFIX}<SECTION>_<FIELD> or "
                    f"{ENV_OVERRIDE_PREFIX}BACKENDS_<BACKEND>_<FIELD>, e.g. "
                    f"{ENV_OVERRIDE_PREFIX}CACHE_UPDATE_THRESHOLD_DAYS."
                )

            current = config_data
            for part in path[:-1]:
                current = current.setdefault(part, {})
            current[path[-1]] = value

        return config_data

    def _resolve_env_path(
        self, tokens: list[str], config_data: dict[str, Any]
    ) -> list[str] | None:
        """Resolve the underscore-split tokens of a variable name to a config path.

        Args:
            tokens: Lower-case parts of the variable name after the prefix
            config_data: Configuration dictionary (provides the backend names)

        Returns:
            ``[section, field]`` or ``["backends", backend, field]``, or None if
            the tokens do not spell out exactly one settable field.
        """
        for section, rest in _split_known_prefix(tokens, AppConfig.model_fields):
            if section == "backends":
                backend_names = config_data.get("backends") or {}
                for backend, field_tokens in _split_known_prefix(rest, backend_names):
                    field = "_".join(field_tokens)
                    if field in _ENV_SETTABLE_BACKEND_FIELDS:
                        return ["backends", backend, field]
                continue

            section_model = AppConfig.model_fields[section].annotation
            if not (
                isinstance(section_model, type) and issubclass(section_model, BaseModel)
            ):
                continue
            field = "_".join(rest)
            field_info = section_model.model_fields.get(field)
            if field_info is not None and field_info.annotation in _ENV_SCALAR_TYPES:
                return [section, field]

        return None

    def get_enabled_backends(self) -> list[str]:
        """Get list of enabled backend names."""
        config = self.load_config()
        return [
            name
            for name, backend_config in config.backends.items()
            if backend_config.enabled
        ]

    def get_backend_config(self, backend_name: str) -> ConfigBackend | None:
        """Get configuration for a specific backend."""
        config = self.load_config()
        return config.backends.get(backend_name)

    def get_complete_config_dict(self) -> dict[str, Any]:
        """Get the complete configuration as a dictionary for display."""
        config = self.load_config()
        return config.model_dump()

    def show_config(self) -> str:
        """Show the complete configuration in YAML format.

        Returns:
            YAML formatted configuration string
        """
        config_dict = self.get_complete_config_dict()
        return yaml.dump(config_dict, default_flow_style=False, sort_keys=False)

    def get_default_config_with_all_backends(self) -> dict[str, Any]:
        """Get default configuration with all available backends enabled."""
        # Late import prevents config module import from pulling backend/cache graph.
        from .backends.base import get_backend_registry

        # Get all available backend names
        backend_registry = get_backend_registry()
        backend_names = backend_registry.get_backend_names()

        backends_config = {}
        for backend_name in backend_names:
            # Start with common config fields
            backend_config = {
                "name": backend_name,
                "enabled": True,
                "weight": DEFAULT_BACKEND_WEIGHT,
                "timeout": DEFAULT_BACKEND_TIMEOUT,
                "config": {},
            }

            # Only add parameters that this backend supports
            supported_params = backend_registry.get_supported_params(backend_name)
            if "email" in supported_params:
                backend_config["email"] = None  # Use backend default unless configured

            backends_config[backend_name] = backend_config

        return {
            "backends": backends_config,
            "heuristics": {
                "confidence_threshold": DEFAULT_CONFIDENCE_THRESHOLD,
                "unknown_threshold": DEFAULT_UNKNOWN_THRESHOLD,
                "backend_agreement_bonus": DEFAULT_BACKEND_AGREEMENT_BONUS,
            },
            "output": {
                "format": DEFAULT_OUTPUT_FORMAT,
                "verbose": False,
                "include_raw_data": False,
            },
            "cache": {
                "auto_sync": DEFAULT_CACHE_AUTO_SYNC,
                "cleanup_disabled": True,
                "update_threshold_days": DEFAULT_CACHE_UPDATE_THRESHOLD_DAYS,
            },
        }


# Global config manager instance with factory pattern
_config_manager_instance: ConfigManager | None = None


def get_config_manager(
    config_path: Path | None = None, force_reload: bool = False
) -> ConfigManager:
    """Get or create the global config manager instance.

    Args:
        config_path: Optional path to config file (only used on first call or with force_reload)
        force_reload: Force recreation of config manager with new path

    Returns:
        The global ConfigManager instance
    """
    global _config_manager_instance
    if _config_manager_instance is None or force_reload:
        _config_manager_instance = ConfigManager(config_path)
    return _config_manager_instance
