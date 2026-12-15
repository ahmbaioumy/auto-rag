"""Single configuration service and user-facing string loader (OWN-10, OWN-15, OWN-19)."""

from __future__ import annotations

import copy
import datetime as _dt
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal, Optional, Union

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
    create_model,
    field_validator,
)

from autorag.tools.config_loader import load_proof_config

_G1_PATHS_CONFIG = Path(__file__).resolve().parent.parent / "config" / "g1_config.yaml"
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_TRUST_CERT_RE = re.compile(r"trust\s*server\s*certificate\s*=\s*(?:yes|true|1)\b", re.IGNORECASE)


class ConfigError(ValueError):
    """Raised when configuration loading, validation, or saving fails."""


class EngineConfig(BaseModel):
    """Base Pydantic model for validated engine configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    def get(self, dotted_key: str) -> Any:
        """Return a setting value by 'group.key'."""
        parts = dotted_key.split(".", 1)
        if len(parts) != 2:
            raise ConfigError(get_message("MSG-CFG-07", dotted_key=dotted_key))
        group, key = parts
        section = getattr(self, group, None)
        if section is None or not hasattr(section, key):
            raise ConfigError(get_message("MSG-CFG-08", dotted_key=dotted_key))
        return getattr(section, key)

    def to_dict(self) -> dict[str, dict[str, Any]]:
        """Serialize all configuration sections to plain dictionaries."""
        return self.model_dump()


def _resolve_repo_path(raw_path: str | Path) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else _REPO_ROOT / path


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _build_field_spec(dotted_key: str, meta: dict[str, Any]) -> tuple[Any, Any]:
    declared_type = meta.get("type")
    default = meta.get("default")
    nullable = default is None or bool(meta.get("nullable", False))
    field_kwargs: dict[str, Any] = {"default": default}

    if declared_type == "bool":
        base_type: Any = StrictBool
    elif declared_type == "int":
        base_type = StrictInt
        if "range" in meta and isinstance(meta["range"], list) and len(meta["range"]) == 2:
            field_kwargs["ge"] = meta["range"][0]
            field_kwargs["le"] = meta["range"][1]
    elif declared_type == "float":
        base_type = Union[StrictFloat, StrictInt]
        if "range" in meta and isinstance(meta["range"], list) and len(meta["range"]) == 2:
            field_kwargs["ge"] = meta["range"][0]
            field_kwargs["le"] = meta["range"][1]
    elif declared_type in ("string", "path"):
        base_type = StrictStr
    elif declared_type == "enum":
        allowed = tuple(meta.get("allowed") or ())
        if not allowed:
            raise ConfigError(get_message("MSG-CFG-09", dotted_key=dotted_key))
        base_type = Literal[allowed]  # type: ignore[valid-type]
    elif declared_type in ("time", "date"):
        base_type = StrictStr
    elif declared_type == "list[string]":
        base_type = list[StrictStr]
    elif declared_type in (
        "list[connection]",
        "list[folder_scope]",
        "list[role]",
        "list[source_refresh]",
        "list[web_site]",
    ):
        base_type = list[dict[str, Any]]
    elif declared_type == "business_profile":
        base_type = dict[str, Any]
    else:
        raise ConfigError(
            get_message("MSG-CFG-10", declared_type=declared_type, dotted_key=dotted_key)
        )

    annotation = Optional[base_type] if nullable else base_type
    return annotation, Field(**field_kwargs)


def _make_section_model(group: str, entries: dict[str, dict[str, Any]]) -> type[BaseModel]:
    fields: dict[str, tuple[Any, Any]] = {}
    validators: dict[str, Any] = {}

    for key, meta in entries.items():
        dotted = f"{group}.{key}"
        fields[key] = _build_field_spec(dotted, meta)
        declared_type = meta.get("type")
        if declared_type == "time":

            def _validate_time(cls: Any, v: Any, _k: str = dotted) -> Any:
                if v is not None and not _TIME_RE.match(v):
                    raise ValueError(get_message("MSG-CFG-11", config_key=_k, value=repr(v)))
                return v

            validators[f"validate_{key}_time"] = field_validator(key)(_validate_time)
        elif declared_type == "date":

            def _validate_date(cls: Any, v: Any, _k: str = dotted) -> Any:
                if v is not None:
                    try:
                        _dt.date.fromisoformat(v)
                    except ValueError as exc:
                        raise ValueError(
                            get_message("MSG-CFG-12", config_key=_k, value=repr(v))
                        ) from exc
                return v

            validators[f"validate_{key}_date"] = field_validator(key)(_validate_date)

    return create_model(
        f"ConfigSection_{group}",
        __config__=ConfigDict(extra="forbid", frozen=True),
        __validators__=validators,
        **fields,
    )


def _check_trust_server_certificate(
    connections: list[dict[str, Any]],
    *,
    format_msg: Any,
) -> None:
    for idx, conn in enumerate(connections):
        for k, val in conn.items():
            if k.lower().replace("_", "") == "trustservercertificate":
                if str(val).strip().lower() in ("yes", "true", "1"):
                    raise ConfigError(
                        format_msg("MSG-CFG-01", setting_path=f"sources.sql_connections[{idx}]")
                    )
            if isinstance(val, str) and _TRUST_CERT_RE.search(val):
                raise ConfigError(
                    format_msg("MSG-CFG-01", setting_path=f"sources.sql_connections[{idx}].{k}")
                )


class ConfigService:
    """Loads, validates, and saves schema-backed engine configuration and UI strings."""

    def __init__(
        self,
        schema_path: Path | str | None = None,
        defaults_path: Path | str | None = None,
        strings_path: Path | str | None = None,
        user_config_path: Path | str | None = None,
        v6_defaults_path: Path | str | None = None,
    ) -> None:
        g1_paths = load_proof_config(_G1_PATHS_CONFIG).get("paths", {})
        self.schema_path = _resolve_repo_path(schema_path or g1_paths["schema_path"])
        self.defaults_path = _resolve_repo_path(defaults_path or g1_paths["defaults_path"])
        self.strings_path = _resolve_repo_path(strings_path or g1_paths["strings_path"])
        self.v6_defaults_path = (
            _resolve_repo_path(v6_defaults_path)
            if v6_defaults_path is not None
            else _resolve_repo_path(g1_paths["v6_defaults_path"])
        )
        self.user_config_path = _resolve_repo_path(user_config_path) if user_config_path else None

        self._schema = self._read_yaml_dict(self.schema_path, "schema")
        self._locked_keys: dict[str, Any] = {}
        self._secret_keys: set[str] = set()
        self._secret_list_fields: dict[str, tuple[str, ...]] = {}
        self.schema_keys: set[str] = set()
        section_fields: dict[str, tuple[Any, Any]] = {}

        for group, entries in self._schema.items():
            if not isinstance(entries, dict):
                raise ConfigError(
                    self.get_message("MSG-CFG-13", group=group, schema_path=self.schema_path)
                )
            for key, meta in entries.items():
                dotted = f"{group}.{key}"
                self.schema_keys.add(dotted)
                if meta.get("locked"):
                    self._locked_keys[dotted] = meta.get("default")
                if meta.get("secret"):
                    self._secret_keys.add(dotted)
                if meta.get("type") in ("list[connection]", "list[web_site]"):
                    self._secret_list_fields[dotted] = ("password",)
            section_model = _make_section_model(group, entries)
            section_fields[group] = (section_model, Field(...))

        self._model_cls: type[EngineConfig] = create_model(
            "ValidatedEngineConfig",
            __base__=EngineConfig,
            **section_fields,
        )

    @staticmethod
    def _read_yaml_dict(path: Path, label: str) -> dict[str, Any]:
        if not path.is_file():
            if label == "strings":
                raise ConfigError(f"missing:{label}:{path}")
            raise ConfigError(get_message("MSG-CFG-14", label=label, path=path))
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            if label == "strings":
                raise ConfigError(f"invalid_yaml_root:{label}:{path}")
            raise ConfigError(get_message("MSG-CFG-15", label=label, path=path))
        return loaded

    def safety_floor(self, dotted_key: str) -> Any:
        """Return the schema default for a safety-floor setting from config.schema.yaml."""
        group, key = dotted_key.split(".", 1)
        spec = self._schema.get(group, {}).get(key)
        if not isinstance(spec, dict) or "default" not in spec:
            raise ConfigError(self.get_message("MSG-CFG-16", dotted_key=dotted_key))
        return spec["default"]

    def sql_allowed_functions(self) -> frozenset[str]:
        """Return the normalized SQL function allowlist from g1_config.yaml."""
        g1_cfg = load_proof_config(_G1_PATHS_CONFIG)
        raw = g1_cfg.get("sql_guard", {}).get("allowed_functions")
        if not isinstance(raw, list) or not raw:
            raise ConfigError(self.get_message("MSG-CFG-17"))
        return frozenset(str(fn).strip().lower() for fn in raw if str(fn).strip())

    def engine_setting(self, section: str, key: str) -> Any:
        """Return an operational engine setting from autorag/config/g1_config.yaml."""
        g1_cfg = load_proof_config(_G1_PATHS_CONFIG)
        sec = g1_cfg.get(section)
        if not isinstance(sec, dict) or key not in sec:
            raise ConfigError(self.get_message("MSG-CFG-21", section=section, key=key))
        return sec[key]

    def load_prompt(self, prompt_key: str) -> str:
        """Load a prompt template from autorag/config/prompts/ via g1_config.yaml paths."""
        g1_cfg = load_proof_config(_G1_PATHS_CONFIG)
        entry = g1_cfg.get("paths", {}).get(prompt_key)
        raw_path = entry.get("default") if isinstance(entry, dict) else entry
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ConfigError(self.get_message("MSG-CFG-22", prompt_key=prompt_key))
        prompt_path = _resolve_repo_path(raw_path)
        if not prompt_path.is_file():
            raise ConfigError(
                self.get_message("MSG-CFG-23", prompt_key=prompt_key, path=prompt_path)
            )
        return prompt_path.read_text(encoding="utf-8").strip()

    def _validate_and_build(self, merged: dict[str, Any]) -> EngineConfig:
        # 1. Enforce locked keys first with clear field-naming error.
        for dotted, locked_val in self._locked_keys.items():
            group, key = dotted.split(".", 1)
            actual = merged.get(group, {}).get(key)
            if actual != locked_val:
                raise ConfigError(
                    self.get_message(
                        "MSG-CFG-02",
                        config_key=dotted,
                        locked_val=repr(locked_val),
                        actual_val=repr(actual),
                    )
                )

        # 2. Enforce Pydantic schema types, ranges, enums, and date/time formats.
        try:
            cfg = self._model_cls.model_validate(merged)
        except ValidationError as exc:
            first = exc.errors()[0]
            loc = ".".join(str(part) for part in first.get("loc", ()))
            raise ConfigError(
                self.get_message("MSG-CFG-03", config_key=loc, detail=str(first.get("msg")))
            ) from exc

        # 3. Enforce explicit safety floors (read from locked schema defaults) & feature gates.
        locked_mode = self.safety_floor("app.deployment_mode")
        if cfg.get("app.deployment_mode") != locked_mode:
            raise ConfigError(
                self.get_message(
                    "MSG-CFG-04",
                    config_key="app.deployment_mode",
                    expected_val=repr(locked_mode),
                )
            )
        locked_host = self.safety_floor("network.engine_host")
        if cfg.get("network.engine_host") != locked_host:
            raise ConfigError(
                self.get_message(
                    "MSG-CFG-04",
                    config_key="network.engine_host",
                    expected_val=repr(locked_host),
                )
            )
        locked_resolve = self.safety_floor("network.resolve_and_check_ip")
        if cfg.get("network.resolve_and_check_ip") is not bool(locked_resolve):
            raise ConfigError(
                self.get_message(
                    "MSG-CFG-04",
                    config_key="network.resolve_and_check_ip",
                    expected_val=repr(locked_resolve),
                )
            )
        for dotted in sorted(self._secret_keys):
            if cfg.get(dotted) is not None:
                raise ConfigError(self.get_message("MSG-CFG-06", config_key=dotted))
        for dotted, secret_fields in sorted(self._secret_list_fields.items()):
            items = cfg.get(dotted)
            if isinstance(items, list):
                for idx, item in enumerate(items):
                    if not isinstance(item, dict):
                        continue
                    for field_name in secret_fields:
                        if field_name in item and item[field_name] is not None:
                            raise ConfigError(
                                self.get_message(
                                    "MSG-CFG-06",
                                    config_key=f"{dotted}[{idx}].{field_name}",
                                )
                            )
        if cfg.get("sources.sql_driver") == "python-tds" and not cfg.get("sources.python_tds_enabled"):
            raise ConfigError(
                self.get_message(
                    "MSG-CFG-05",
                    config_key="sources.sql_driver",
                    value="python-tds",
                    required_key="sources.python_tds_enabled",
                )
            )
        if cfg.get("model.source") in (
            "company_model_api",
            "local_first_with_company_fallback",
        ) and not cfg.get("model.company_api_enabled"):
            raise ConfigError(
                self.get_message(
                    "MSG-CFG-05",
                    config_key="model.source",
                    value=str(cfg.get("model.source")),
                    required_key="model.company_api_enabled",
                )
            )
        _check_trust_server_certificate(
            cfg.get("sources.sql_connections"),
            format_msg=self.get_message,
        )
        return cfg

    def load(self) -> EngineConfig:
        """Load defaults + optional user overlay, ignoring inert v6-defaults.json."""
        defaults = self._read_yaml_dict(self.defaults_path, "defaults")
        merged = defaults
        if self.user_config_path is not None and self.user_config_path.is_file():
            overlay = self._read_yaml_dict(self.user_config_path, "user config")
            merged = _deep_merge(defaults, overlay)
        # OFF-N1-009: v6-defaults.json is strictly inert design metadata and never merged.
        return self._validate_and_build(merged)

    def save(
        self,
        updates: dict[str, Any],
        target_path: Path | str | None = None,
    ) -> EngineConfig:
        """Validate updates against schema/safety floors and atomically persist to YAML."""
        dest = _resolve_repo_path(target_path) if target_path is not None else self.user_config_path
        if dest is None:
            raise ConfigError(self.get_message("MSG-CFG-18"))
        current = self.load().to_dict()
        candidate = _deep_merge(current, updates)
        validated = self._validate_and_build(candidate)

        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = yaml.safe_dump(validated.to_dict(), sort_keys=False, allow_unicode=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".cfg_", suffix=".tmp", dir=str(dest.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, dest)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return validated

    def get_message(self, message_id: str, /, **kwargs: Any) -> str:
        """Load a user-facing string from strings.en.yaml by message ID or dotted path."""
        strings = self._read_yaml_dict(self.strings_path, "strings")
        messages = strings.get("messages", {})
        if isinstance(messages, dict) and message_id in messages:
            template = messages[message_id]
        else:
            node: Any = strings
            for part in message_id.split("."):
                if isinstance(node, dict) and part in node:
                    node = node[part]
                else:
                    raise ConfigError(f"unknown_message_key:{message_id}:{self.strings_path}")
            template = node
        if not isinstance(template, str):
            raise ConfigError(f"non_string_message_key:{message_id}")
        return template.format(**kwargs) if kwargs else template


_DEFAULT_STRINGS_SERVICE: ConfigService | None = None


def _default_service() -> ConfigService:
    global _DEFAULT_STRINGS_SERVICE
    if _DEFAULT_STRINGS_SERVICE is None:
        _DEFAULT_STRINGS_SERVICE = ConfigService()
    return _DEFAULT_STRINGS_SERVICE


def get_message(message_id: str, /, **kwargs: Any) -> str:
    """Resolve a user-facing string from strings.en.yaml via the default ConfigService."""
    return _default_service().get_message(message_id, **kwargs)


def get_engine_setting(section: str, key: str) -> Any:
    """Resolve an operational setting from g1_config.yaml via the default ConfigService."""
    return _default_service().engine_setting(section, key)


def get_prompt(prompt_key: str) -> str:
    """Load a prompt template from autorag/config/prompts/ via the default ConfigService."""
    return _default_service().load_prompt(prompt_key)
