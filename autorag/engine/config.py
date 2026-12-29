"""Single configuration service and user-facing string loader (OWN-10, OWN-15, OWN-19)."""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import ipaddress
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Callable, Any, Literal, Optional, Union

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

from autorag.tools.config_loader import load_proof_config, own_copy, shared_proof_config, shared_yaml

_G1_PATHS_CONFIG = Path(__file__).resolve().parent.parent / "config" / "g1_config.yaml"

# The one lock every settings write holds (and the answer release step holds while it reads the hide list): once a save
# returns, no later release uses the old settings, and a release in progress finishes first. Every entry point that
# writes the settings (settings page, import, restore, reset to default) goes through ConfigService.save.
SETTINGS_LOCK = threading.RLock()
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_TRUST_CERT_RE = re.compile(r"trust\s*server\s*certificate\s*=\s*(?:yes|true|1)\b", re.IGNORECASE)
_PROOF_OVERRIDE_ALLOWLIST: frozenset[str] = frozenset(
    {"sources.sql_server_enabled", "sources.python_tds_enabled"}
)
_PROOF_OVERRIDE_UNLOCKED_KEYS: frozenset[str] = frozenset({"sources.sql_driver"})
NO_TABLES_SELECTED = "__autorag_none_selected__"  # persisted selection marker; an empty legacy list still means all


class SqlConnectionItem(BaseModel):
    """Typed validator for a single sources.sql_connections[] entry (A5, OWN-10)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Optional[StrictStr] = None
    name: Optional[StrictStr] = None
    dialect: Optional[Literal["sql_server", "sqlite"]] = None
    server: StrictStr
    port: Optional[StrictInt] = None
    database: StrictStr
    username: Optional[StrictStr] = None
    credential_id: Optional[StrictStr] = None
    tls_cafile: Optional[StrictStr] = None
    expected_hostname: Optional[StrictStr] = None
    domain_pack: Optional[StrictStr] = None  # the industry pack the admin assigned to THIS database (none = no pack)

    @field_validator("server", "database")
    @classmethod
    def _non_empty_required(cls, value: str) -> str:
        if not value.strip():
            raise ValueError(get_message("MSG-CFG-24", setting_path=value))
        return value

    @field_validator("tls_cafile", "expected_hostname")
    @classmethod
    def _non_empty_optional(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError(get_message("MSG-CFG-24", setting_path=value))
        return value


class SourceRefreshItem(BaseModel):
    """Typed validator for a single refresh.per_source_overrides[] entry (OWN-10, G5)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: StrictStr
    schedule: Optional[StrictStr] = None
    max_age_hours: Optional[StrictInt] = None
    retries: Optional[StrictInt] = None
    retry_delay_min: Optional[StrictInt] = None
    stale_behavior: Optional[Literal["fail_closed"]] = None

    @field_validator("source_id")
    @classmethod
    def _non_empty_source_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError(get_message("MSG-CFG-24", setting_path=value))
        return value

    @field_validator("schedule")
    @classmethod
    def _valid_schedule(cls, value: str | None) -> str | None:
        if value is not None:
            stripped = value.strip()
            cron_fields = int(get_engine_setting("refresh_capture", "cron_field_count"))
            if not stripped:
                raise ValueError(get_message("MSG-CFG-24", setting_path=value))
            if stripped != "daily_time" and not _TIME_RE.match(stripped) and len(stripped.split()) != cron_fields:
                raise ValueError(get_message("MSG-CFG-11", config_key="refresh.per_source_overrides.schedule", value=repr(value)))
        return value


def resolve_sql_connection_port(conn: dict[str, Any], cfg: EngineConfig) -> int:
    """Resolve per-connection port, falling back to sources.port when absent."""
    raw = conn.get("port")
    return int(raw) if raw is not None else int(cfg.get("sources.port"))


class ConfigError(ValueError):
    """Raised when configuration loading, validation, or saving fails."""


# user texts of the app that the hashed kit catalogue does not carry (the kit always wins)
_APP_STRINGS_PATH = Path(__file__).resolve().parents[1] / "ui" / "strings.proposal.yaml"


def _message_template(strings: dict[str, Any], message_id: str, strings_path: Path) -> str:
    messages = strings.get("messages", {})
    if isinstance(messages, dict) and message_id in messages:
        template = messages[message_id]
    else:
        node: Any = strings
        for part in message_id.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                raise ConfigError(f"unknown_message_key:{message_id}:{strings_path}")
        template = node
    if not isinstance(template, str):
        raise ConfigError(f"non_string_message_key:{message_id}")
    return template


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


def _iter_path_values(cfg: EngineConfig, dotted: str) -> list[str]:
    """Extract string path values for a dotted key or 'group.list[].field'."""
    if "[]." in dotted:
        list_key, item_field = dotted.split("[].", 1)
        items = cfg.get(list_key)
        if not isinstance(items, list):
            return []
        values: list[str] = []
        for item in items:
            if isinstance(item, dict) and item.get(item_field):
                values.append(str(item[item_field]))
        return values
    value = cfg.get(dotted)
    return [str(value)] if value else []


def _get_overlay_value(overlay: dict[str, Any], dotted: str) -> tuple[bool, Any]:
    group, key = dotted.split(".", 1)
    section = overlay.get(group)
    if isinstance(section, dict) and key in section:
        return True, section[key]
    return False, None


def _set_overlay_value(overlay: dict[str, Any], dotted: str, value: Any) -> None:
    group, key = dotted.split(".", 1)
    overlay.setdefault(group, {})[key] = value


def _pop_overlay_value(overlay: dict[str, Any], dotted: str) -> None:
    group, key = dotted.split(".", 1)
    section = overlay.get(group)
    if isinstance(section, dict) and key in section:
        del section[key]
        if not section:
            del overlay[group]


def is_unsafe_local_path(raw: str, pattern: str = "") -> bool:
    """True when the shared lexical path ALLOW validator rejects ``raw``; never touches disk."""
    from autorag.engine.path_allow import PathRejectedError, check_lexical_path

    try:
        check_lexical_path(raw, allow_lan=False, svc=_default_service())
        return False
    except PathRejectedError:
        return True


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
        elif declared_type == "list[string]" and meta.get("allowed"):

            def _validate_allowed(
                cls: Any, v: Any, _ok: tuple[str, ...] = tuple(meta["allowed"]), _msg: str = str(meta.get("allowed_message") or "MSG-KNW-11")
            ) -> Any:
                if v is not None:
                    for name in v:
                        if name not in _ok:
                            raise ValueError(get_message(_msg))
                return v

            validators[f"validate_{key}_allowed"] = field_validator(key)(_validate_allowed)
        elif declared_type == "string" and meta.get("pattern"):

            def _validate_pattern(cls: Any, v: Any, _rx: re.Pattern[str] = re.compile(str(meta["pattern"])), _msg: str = str(meta["pattern_message"])) -> Any:
                if v is not None and not _rx.fullmatch(v):
                    raise ValueError(get_message(_msg, name=v))
                return v

            validators[f"validate_{key}_pattern"] = field_validator(key)(_validate_pattern)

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


def is_loopback_server(server: str) -> bool:
    """Return True if *server* is a loopback hostname or loopback IP address."""
    cleaned = str(server or "").strip().lower()
    if not cleaned:
        return False
    if cleaned == "localhost" or cleaned.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


# Windows GetDriveTypeW: 2 removable, 3 fixed, 5 CD-ROM, 6 RAM disk are local.
# 0 unknown, 1 no root, 4 remote (mapped network drive) are refused.
# a security limit, not a setting: every type from removable (2) to the last one (6) except the network drive
_DRIVE_REMOTE = 4
_DRIVE_LAST = 6
_LOCAL_DRIVE_TYPES = frozenset(range(2, _DRIVE_LAST + 1)) - {_DRIVE_REMOTE}


def _windows_drive_type(root: str) -> int:
    """Return the Windows drive type of a root such as 'C:\\'; 0 (unknown) when it cannot be read."""
    try:
        import ctypes

        return int(ctypes.windll.kernel32.GetDriveTypeW(root))  # type: ignore[attr-defined]
    except Exception:
        return 0


def _is_local_sqlite_file(conn: SqlConnectionItem) -> bool:
    """Accept only an explicit SQLite source backed by a local drive file."""
    if conn.dialect != "sqlite" or conn.server.strip().casefold() != "local":
        return False
    if conn.port is not None or conn.username is not None:
        return False
    database = conn.database.strip()
    if not database or any(marker in database for marker in (";", "://", "?", "=")):
        return False
    if database.startswith(("\\\\", "//")) or not Path(database).is_absolute():
        return False
    drive, _ = os.path.splitdrive(database)
    if not re.fullmatch(r"[A-Za-z]:", drive):
        return False
    return _windows_drive_type(drive + "\\") in _LOCAL_DRIVE_TYPES


def is_owner_sql_02_verified(config_service: ConfigService) -> bool:
    """Return True only when OWNER-SQL-02 proof is PASS and anchored in the trust-anchored manifest."""
    try:
        proof_path = _resolve_repo_path(config_service.engine_setting("owner_sql_02", "proof_path"))
        manifest_path = _resolve_repo_path(config_service.engine_setting("owner_sql_02", "offline_manifest_path"))
        anchor_path = _resolve_repo_path(config_service.engine_setting("owner_sql_02", "manifest_anchor_path"))
    except Exception:
        return False
    if not (proof_path.is_file() and manifest_path.is_file() and anchor_path.is_file()):
        return False
    try:
        expected_anchor = anchor_path.read_text(encoding="utf-8").strip().upper()
        actual_manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest().upper()
        if not expected_anchor or actual_manifest_sha != expected_anchor:
            return False
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        evidence_anchors = manifest.get("evidence_anchors")
        if not isinstance(evidence_anchors, dict):
            return False
        entry = evidence_anchors.get("OWNER-SQL-02")
        if isinstance(entry, dict):
            anchored_sha = str(entry.get("sha256", "")).strip().upper()
        elif isinstance(entry, str):
            anchored_sha = entry.strip().upper()
        else:
            return False
        if not anchored_sha:
            return False
        proof_bytes = proof_path.read_bytes()
        actual_proof_sha = hashlib.sha256(proof_bytes).hexdigest().upper()
        if actual_proof_sha != anchored_sha:
            return False
        proof_data = json.loads(proof_bytes.decode("utf-8"))
        return proof_data.get("status") == "PASS"
    except Exception:
        return False


class ConfigService:
    """Loads, validates, and saves schema-backed engine configuration and UI strings."""

    def __init__(
        self,
        schema_path: Path | str | None = None,
        defaults_path: Path | str | None = None,
        strings_path: Path | str | None = None,
        user_config_path: Path | str | None = None,
        v6_defaults_path: Path | str | None = None,
        *,
        proof_override_path: Path | str | None = None,
    ) -> None:
        g1_paths = shared_proof_config(_G1_PATHS_CONFIG).get("paths", {})  # read only
        self.schema_path = _resolve_repo_path(schema_path or g1_paths["schema_path"])
        self.defaults_path = _resolve_repo_path(defaults_path or g1_paths["defaults_path"])
        self.strings_path = _resolve_repo_path(strings_path or g1_paths["strings_path"])
        self.v6_defaults_path = (
            _resolve_repo_path(v6_defaults_path)
            if v6_defaults_path is not None
            else _resolve_repo_path(g1_paths["v6_defaults_path"])
        )
        self.user_config_path = _resolve_repo_path(user_config_path) if user_config_path else None
        self.legacy_connection_password_seen = False
        self.proof_override_path = (
            _resolve_repo_path(proof_override_path) if proof_override_path is not None else None
        )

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

    @classmethod
    def _read_yaml_dict(cls, path: Path, label: str) -> dict[str, Any]:
        """The file's mapping as it is now; the caller's own copy."""
        return own_copy(cls._shared_yaml_dict(path, label))

    @staticmethod
    def _shared_yaml_dict(path: Path, label: str) -> dict[str, Any]:
        """The stored mapping of the file's present content: read only, never handed out."""
        if not path.is_file():
            if label == "strings":
                raise ConfigError(f"missing:{label}:{path}")
            raise ConfigError(get_message("MSG-CFG-14", label=label, path=path))
        loaded = shared_yaml(path)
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

    def setting_default(self, dotted_key: str) -> Any:
        """Return the schema default for a user setting without reading proposal files."""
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

    def schema_allowed(self, dotted_key: str) -> tuple[str, ...]:
        """Return the schema `allowed:` list of a key (empty when the key declares none)."""
        group, key = dotted_key.split(".", 1)
        spec = self._schema.get(group, {}).get(key)
        if not isinstance(spec, dict):
            raise ConfigError(self.get_message("MSG-CFG-16", dotted_key=dotted_key))
        return tuple(spec.get("allowed") or ())

    def _check_authority_order(self, order: Any) -> None:
        """C7: every authority name exactly once; the draft authority (last name of the schema default) stays last."""
        dotted = "knowledge.authority_order"
        names = tuple(self.safety_floor(dotted))
        got = list(order or [])
        if sorted(got) != sorted(names):
            raise ConfigError(self.get_message("MSG-KNW-09"))
        if got[-1] != names[-1]:
            raise ConfigError(self.get_message("MSG-KNW-10"))

    def _validate_engine_floors(self) -> None:
        """Fail closed: the per-generation salt must not be shorter than its floor (both are engine settings)."""
        salt = self.engine_setting("refresh_capture", "hidden_salt_bytes")
        floor = self.engine_setting("refresh_capture", "hidden_salt_bytes_min")
        if isinstance(salt, bool) or not isinstance(salt, int) or isinstance(floor, bool) or not isinstance(floor, int) or salt < floor:
            raise ConfigError(self.get_message("MSG-CFG-21", section="refresh_capture", key="hidden_salt_bytes"))

    def engine_setting(self, section: str, key: str) -> Any:
        """Return a core setting, including a validated admin override when one is saved."""
        g1_cfg = shared_proof_config(_G1_PATHS_CONFIG)
        sec = g1_cfg.get(section)
        if not isinstance(sec, dict) or key not in sec:
            raise ConfigError(self.get_message("MSG-CFG-21", section=section, key=key))
        entry = sec[key]
        default = entry.get("default") if isinstance(entry, dict) and "default" in entry else entry
        core_sections = {"build", "build_route", "topic_table", "copy_writer", "generated_measures", "answer",
                         "update", "doc_ingest", "doc_retrieval"}
        if section not in core_sections or self.user_config_path is None:
            return own_copy(default if section == "build" else entry)
        path_spec = g1_cfg.get("paths", {}).get("core_options_suffix", "")
        suffix = path_spec.get("default", "") if isinstance(path_spec, dict) else path_spec
        options = Path(str(self.user_config_path) + str(suffix))
        if not options.is_file():
            return own_copy(default if section == "build" else entry)
        try:
            saved = self._read_yaml_dict(options, "core options")
        except ConfigError:
            return own_copy(default if section == "build" else entry)
        group = saved.get(section, {})
        if not isinstance(group, dict) or key not in group:
            return own_copy(default if section == "build" else entry)
        value = group[key]
        from autorag.ui.build_settings_pages import setting_row, value_allowed
        row = setting_row(section, key)
        if row is None or not value_allowed(row, value):
            return own_copy(default if section == "build" else entry)
        if section == "build":
            return own_copy(value)
        if isinstance(entry, dict) and "default" in entry:
            return own_copy({**entry, "default": value})
        return own_copy(value)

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
        default_text = prompt_path.read_text(encoding="utf-8").strip()
        if prompt_key not in {"build_read_table_prompt", "build_read_text_prompt", "build_connect_columns_prompt",
                              "build_connect_text_prompt", "build_question_wording_prompt"} or self.user_config_path is None:
            return default_text
        suffix_spec = g1_cfg.get("paths", {}).get("core_options_suffix", "")
        suffix = suffix_spec.get("default", "") if isinstance(suffix_spec, dict) else suffix_spec
        options = Path(str(self.user_config_path) + str(suffix))
        if not options.is_file():
            return default_text
        try:
            saved = self._read_yaml_dict(options, "core options")
        except ConfigError:
            return default_text
        prompts = saved.get("prompts", {})
        replacement = prompts.get(prompt_key) if isinstance(prompts, dict) else None
        if not isinstance(replacement, str) or not replacement.strip():
            return default_text
        required = set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", default_text))
        supplied = set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", replacement))
        return replacement.strip() if required <= supplied else default_text

    def _validate_proof_overrides(self) -> dict[str, Any]:
        if self.proof_override_path is None:
            return {}
        raw = self._read_yaml_dict(self.proof_override_path, "proof overrides")
        for group, entries in raw.items():
            if not isinstance(entries, dict):
                raise ConfigError(self.get_message("MSG-CFG-25", config_key=str(group)))
            for key, val in entries.items():
                dotted = f"{group}.{key}"
                if dotted in _PROOF_OVERRIDE_ALLOWLIST:
                    if type(val) is not bool or val is not True:
                        raise ConfigError(self.get_message("MSG-CFG-29", config_key=dotted))
                elif dotted in _PROOF_OVERRIDE_UNLOCKED_KEYS:
                    continue
                else:
                    raise ConfigError(self.get_message("MSG-CFG-30", config_key=dotted))
        return raw

    def _validate_sql_connections(self, connections: list[dict[str, Any]]) -> None:
        port_range = self._schema.get("sources", {}).get("port", {}).get("range", [])
        min_port = int(port_range[0])
        max_port = int(port_range[1])
        for idx, conn in enumerate(connections):
            setting_path = f"sources.sql_connections[{idx}]"
            if not isinstance(conn, dict):
                raise ConfigError(self.get_message("MSG-CFG-24", setting_path=setting_path))
            if "host" in conn:
                raise ConfigError(self.get_message("MSG-CFG-26", setting_path=f"{setting_path}.host"))
            try:
                item = SqlConnectionItem.model_validate(conn)
            except ValidationError as exc:
                first = exc.errors()[0]
                loc = ".".join(str(p) for p in first.get("loc", ()))
                raise ConfigError(
                    self.get_message(
                        "MSG-CFG-28",
                        setting_path=f"{setting_path}.{loc}" if loc else setting_path,
                        detail=str(first.get("msg")),
                    )
                ) from exc
            if item.port is not None and not (min_port <= item.port <= max_port):
                raise ConfigError(
                    self.get_message(
                        "MSG-CFG-27",
                        setting_path=f"{setting_path}.port",
                        min_port=min_port,
                        max_port=max_port,
                    )
                )
            if item.dialect == "sqlite" and not _is_local_sqlite_file(item):
                raise ConfigError(self.get_message("MSG-SQL-33", server=item.server))
            if item.dialect != "sqlite" and not is_loopback_server(item.server) and not is_owner_sql_02_verified(self):
                raise ConfigError(self.get_message("MSG-SQL-32", server=item.server))

    def _validate_per_source_overrides(self, overrides: list[dict[str, Any]]) -> None:
        refresh_schema = self._schema.get("refresh", {})
        age_range = refresh_schema.get("sql_max_age_hours", {}).get("range")
        ret_range = refresh_schema.get("sql_retries", {}).get("range")
        delay_range = refresh_schema.get("sql_retry_delay_min", {}).get("range")
        seen_sources: set[str] = set()
        for idx, entry in enumerate(overrides):
            setting_path = f"refresh.per_source_overrides[{idx}]"
            if not isinstance(entry, dict):
                raise ConfigError(self.get_message("MSG-CFG-24", setting_path=setting_path))
            try:
                item = SourceRefreshItem.model_validate(entry)
            except ValidationError as exc:
                first = exc.errors()[0]
                loc = ".".join(str(p) for p in first.get("loc", ()))
                key_path = f"{setting_path}.{loc}" if loc else setting_path
                raise ConfigError(self.get_message("MSG-CFG-03", config_key=key_path, detail=str(first.get("msg")))) from exc
            if item.source_id in seen_sources:
                raise ConfigError(self.get_message("MSG-CFG-03", config_key=f"{setting_path}.source_id", detail=item.source_id))
            seen_sources.add(item.source_id)
            for field_name, val, bounds in (
                ("max_age_hours", item.max_age_hours, age_range),
                ("retries", item.retries, ret_range),
                ("retry_delay_min", item.retry_delay_min, delay_range),
            ):
                if val is not None and isinstance(bounds, list) and len(bounds) == 2:
                    if not (int(bounds[0]) <= val <= int(bounds[1])):
                        raise ConfigError(
                            self.get_message("MSG-CFG-03", config_key=f"{setting_path}.{field_name}", detail=f"{bounds[0]}..{bounds[1]}")
                        )

    def _validate_and_build(
        self,
        merged: dict[str, Any],
        *,
        unlocked_proof_keys: frozenset[str] = frozenset(),
    ) -> EngineConfig:
        # 1. Enforce locked keys first with clear field-naming error.
        for dotted, locked_val in self._locked_keys.items():
            group, key = dotted.split(".", 1)
            actual = merged.get(group, {}).get(key)
            if dotted in unlocked_proof_keys and type(actual) is bool and actual is True:
                continue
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

        self._check_authority_order(cfg.get("knowledge.authority_order"))
        from autorag.engine.path_allow import PathRejectedError, validate_path

        for dotted in self.engine_setting("config_guards", "local_only_path_keys"):
            for value in _iter_path_values(cfg, str(dotted)):
                try:
                    validate_path(value, base=_REPO_ROOT, allow_lan=False, svc=self)
                except PathRejectedError as exc:
                    raise ConfigError(
                        self.get_message("MSG-DOC-08", setting=self.setting_label(str(dotted)), path=value)
                    ) from exc
        for dotted in self.engine_setting("config_guards", "lan_allowed_path_keys"):
            for value in _iter_path_values(cfg, str(dotted)):
                try:
                    validate_path(value, base=_REPO_ROOT, allow_lan=True, svc=self)
                except PathRejectedError as exc:
                    raise ConfigError(
                        self.get_message("MSG-DOC-08", setting=self.setting_label(str(dotted)), path=value)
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
        self._validate_sql_connections(cfg.get("sources.sql_connections"))
        self._validate_per_source_overrides(cfg.get("refresh.per_source_overrides"))
        self._validate_engine_floors()
        return cfg

    def _apply_retired_path_migrations(self, overlay: dict[str, Any]) -> dict[str, Any]:
        """Migrate retired path keys to canonical keys and remove them; conflicts fail closed."""
        migrations = self.engine_setting("config_guards", "retired_path_migrations") or {}
        former_defaults = self.engine_setting("config_guards", "retired_path_former_defaults") or {}
        result = copy.deepcopy(overlay)
        for old_key, new_key in migrations.items():
            old_name = str(old_key)
            new_name = str(new_key)
            has_old, old_val = _get_overlay_value(result, old_name)
            if not has_old:
                continue
            has_new, new_val = _get_overlay_value(result, new_name)
            if old_name in former_defaults and old_val == former_defaults[old_name]:
                _pop_overlay_value(result, old_name)
                continue
            if has_new and old_val != new_val:
                raise ConfigError(
                    self.get_message(
                        "MSG-CFG-31",
                        old_key=old_name,
                        old_val=old_val,
                        new_key=new_name,
                        new_val=new_val,
                    )
                )
            if not has_new and old_val is not None:
                _set_overlay_value(result, new_name, old_val)
            _pop_overlay_value(result, old_name)
        return result

    def load(self) -> EngineConfig:
        """Load defaults + optional user overlay, ignoring inert v6-defaults.json."""
        self.legacy_connection_password_seen = False
        defaults = self._read_yaml_dict(self.defaults_path, "defaults")
        merged = defaults
        if self.user_config_path is not None and self.user_config_path.is_file():
            overlay = self._read_yaml_dict(self.user_config_path, "user config")
            overlay = self._apply_retired_path_migrations(overlay)
            overlay = self._remove_legacy_connection_passwords(overlay)
            merged = _deep_merge(defaults, overlay)
        unlocked_proof_keys: frozenset[str] = frozenset()
        if self.proof_override_path is not None:
            proof_overlay = self._validate_proof_overrides()
            merged = _deep_merge(merged, proof_overlay)
            unlocked_proof_keys = _PROOF_OVERRIDE_ALLOWLIST
        # OFF-N1-009: v6-defaults.json is strictly inert design metadata and never merged.
        return self._validate_and_build(merged, unlocked_proof_keys=unlocked_proof_keys)

    def _remove_legacy_connection_passwords(self, overlay: dict[str, Any]) -> dict[str, Any]:
        result = copy.deepcopy(overlay)
        sources = result.get("sources")
        connections = sources.get("sql_connections") if isinstance(sources, dict) else None
        if isinstance(connections, list):
            for entry in connections:
                if isinstance(entry, dict) and "password" in entry:
                    self.legacy_connection_password_seen = True
                    entry.pop("password", None)
        return result

    def setting_label(self, dotted: str) -> str:
        """Return schema admin_label for a dotted key, falling back to the dotted key."""
        clean = dotted.replace("[]", "")
        parts = clean.split(".", 1)
        if len(parts) == 2:  # noqa: PLR2004
            spec = self._schema.get(parts[0], {}).get(parts[1], {})
            if isinstance(spec, dict) and spec.get("admin_label"):
                return str(spec["admin_label"])
        return dotted

    def installed_model_max_tokens(self, cfg: EngineConfig) -> int | None:
        """Read max_length from the installed embedding model's tokenizer.json, if present."""
        import json

        raw_path = cfg.get("retrieval.embedding_model_path")
        if not raw_path:
            return None
        folder = _resolve_repo_path(str(raw_path))
        tok_name = str(self.engine_setting("embedding_verify", "tokenizer_filename"))
        tok_path = folder / tok_name
        if not tok_path.is_file():
            return None
        try:
            data = json.loads(tok_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        trunc_key = str(self.engine_setting("embedding_verify", "truncation_key"))
        max_key = str(self.engine_setting("embedding_verify", "max_length_key"))
        trunc = data.get(trunc_key) if isinstance(data, dict) else None
        val = trunc.get(max_key) if isinstance(trunc, dict) else None
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            return val
        return None

    def settings_file(self) -> Path | None:
        """The admin's settings file (read only; None without one), for readers of files kept next to it (ai options)."""
        return self.user_config_path

    def save(
        self,
        updates: dict[str, Any],
        target_path: Path | str | None = None,
    ) -> EngineConfig:
        """Validate updates against schema/safety floors and atomically persist to YAML (under SETTINGS_LOCK)."""
        with SETTINGS_LOCK:
            return self._save_unlocked(updates, target_path)

    def _save_unlocked(
        self,
        updates: dict[str, Any],
        target_path: Path | str | None = None,
    ) -> EngineConfig:
        """Validate updates against schema/safety floors and atomically persist to YAML.

        NAMED LIMIT (writers): this is the ONLY writer of the user settings file. No settings page, import, restore or reset
        exists yet; every future writer MUST call `ConfigService.save()` (it takes SETTINGS_LOCK, the lock the answer release
        step holds). A file edited by hand outside the app is not covered by the lock; the release step reads it fresh."""
        dest = _resolve_repo_path(target_path) if target_path is not None else self.user_config_path
        if dest is None:
            raise ConfigError(self.get_message("MSG-CFG-18"))
        updates = self._apply_retired_path_migrations(updates)
        current = self.load().to_dict()
        candidate = _deep_merge(current, updates)
        validated = self._validate_and_build(candidate)
        piece_max = int(validated.get("retrieval.chunk_max_tokens"))
        overlap = int(validated.get("retrieval.chunk_overlap_tokens"))
        if overlap >= piece_max:
            raise ConfigError(self.get_message("MSG-DOC-06"))
        model_cap = self.installed_model_max_tokens(validated)
        if model_cap is not None and piece_max > model_cap:
            raise ConfigError(self.get_message("MSG-DOC-14", value=piece_max, model_cap=model_cap))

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
        if self.user_config_path is None or dest.resolve() == self.user_config_path.resolve():
            self.legacy_connection_password_seen = False
        return validated

    @classmethod
    def for_settings_file(cls, path: Path) -> "ConfigService":
        """The service over one admin settings file (read here, written only by `save` and `write_first_settings`)."""
        return cls(user_config_path=path)

    def write_first_settings(self, path: Path, text: Callable[..., str]) -> None:
        """The settings file of a first start: every setting with its default, each with the explanation of the schema (label,
        help, allowed values, locked) as comments. Secret settings are never written (they live in the OS vault). `text`: the
        app's catalogue (header, "allowed" and "locked" lines)."""
        def one_line(value: Any) -> str:
            return " ".join(str(value or "").split())

        schema = self._schema
        values = self.load().to_dict()
        lines = [f"# {text('UI-SETTINGS-FILE-HEADER')}", ""]
        for group, entries in values.items():
            if not isinstance(entries, dict):
                continue
            lines.append(f"{group}:")
            for key, value in entries.items():
                if f"{group}.{key}" in self._secret_keys:
                    continue
                meta = (schema.get(group) or {}).get(key) or {}
                if isinstance(meta, dict):
                    label, help_ = one_line(meta.get("admin_label")), one_line(meta.get("help") or meta.get("description"))
                    if label or help_:
                        lines.append(f"  # {label}: {help_}" if label and help_ else f"  # {label or help_}")
                    if meta.get("allowed"):
                        lines.append("  # " + text("UI-SETTINGS-FILE-ALLOWED", values=", ".join(str(v) for v in meta["allowed"])))
                    if meta.get("locked"):
                        lines.append("  # " + text("UI-SETTINGS-FILE-LOCKED"))
                dumped = yaml.safe_dump({key: value}, sort_keys=False, allow_unicode=True, default_flow_style=False).rstrip("\n")
                lines += ["  " + line for line in dumped.splitlines()]
            lines.append("")
        with SETTINGS_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".new")
            temporary.write_text("\n".join(lines), encoding="utf-8")
            os.replace(temporary, path)

    def get_message(self, message_id: str, /, **kwargs: Any) -> str:
        """Load a user-facing string from strings.en.yaml by message ID or dotted path."""
        strings = self._shared_yaml_dict(self.strings_path, "strings")
        try:
            template = _message_template(strings, message_id, self.strings_path)
        except ConfigError:  # only a text the kit does not have: the app's own file; missing in both stays this error
            app = self._shared_yaml_dict(_APP_STRINGS_PATH, "strings") if _APP_STRINGS_PATH.is_file() else {}
            if not isinstance(app.get(message_id), str):
                raise
            template = app[message_id]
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
