"""Load and validate `parity.yaml` mappings, warehouses, and tolerances."""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from parity.errors import ConfigError

_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)\}")

VALID_ADAPTERS = ("duckdb", "snowflake", "databricks")
VALID_TS_PRECISION = ("nanoseconds", "microseconds", "milliseconds", "seconds")
VALID_TS_TZ = ("exact", "normalize", "ignore")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):

        def repl(match: re.Match[str]) -> str:
            return os.environ.get(match.group(1), match.group(0))

        return _ENV_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(v) for v in value]
    raise ConfigError(f"expected string or list, got {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class Tolerances:
    numeric_abs: float = 0.0
    numeric_rel: float = 0.0
    float_epsilon: float = 1e-9
    timestamp_precision: str = "microseconds"
    timestamp_timezone: str = "normalize"
    null_empty_string: bool = True

    def overlay(self, updates: dict[str, Any] | None) -> Tolerances:
        if not updates:
            return self
        data = asdict(self)
        alias = dict(updates)
        if "numeric_scale" in alias and "numeric_abs" not in alias:
            alias["numeric_abs"] = alias.pop("numeric_scale")
        else:
            alias.pop("numeric_scale", None)
        unknown = set(alias) - set(data)
        if unknown:
            raise ConfigError(f"unknown tolerance keys: {sorted(unknown)}")
        data.update({k: v for k, v in alias.items() if v is not None})
        precision = str(data["timestamp_precision"])
        tz = str(data["timestamp_timezone"])
        if precision not in VALID_TS_PRECISION:
            raise ConfigError(
                f"timestamp_precision must be one of {VALID_TS_PRECISION}, got {precision!r}"
            )
        if tz not in VALID_TS_TZ:
            raise ConfigError(f"timestamp_timezone must be one of {VALID_TS_TZ}, got {tz!r}")
        return Tolerances(**data)


@dataclass(frozen=True, slots=True)
class Checks:
    schema: bool = True
    row_count: bool = True
    aggregates: bool = True
    partitions: bool = True
    row_diffs: bool = True


@dataclass(frozen=True, slots=True)
class WarehouseConfig:
    adapter: str
    path: str | None = None
    schema: str | None = None
    database: str | None = None
    catalog: str | None = None
    # Snowflake
    account: str | None = None
    user: str | None = None
    warehouse: str | None = None
    role: str | None = None
    authenticator: str | None = None
    private_key_path: str | None = None
    password: str | None = None
    # Databricks
    server_hostname: str | None = None
    http_path: str | None = None
    access_token: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def require_adapter(self) -> str:
        if self.adapter not in VALID_ADAPTERS:
            raise ConfigError(f"unknown adapter {self.adapter!r}; expected one of {VALID_ADAPTERS}")
        return self.adapter


@dataclass(frozen=True, slots=True)
class ModelMapping:
    name: str
    source: str
    target: str
    primary_key: list[str] = field(default_factory=list)
    partition_by: list[str] = field(default_factory=list)
    exclude_columns: list[str] = field(default_factory=list)
    sample_size: int | None = None
    max_full_scan_rows: int | None = None
    row_count_tolerance: int | None = None
    row_count_tolerance_pct: float | None = None
    tolerances: dict[str, Any] = field(default_factory=dict)
    checks: dict[str, bool] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Defaults:
    primary_key: list[str] = field(default_factory=list)
    partition_by: list[str] = field(default_factory=list)
    exclude_columns: list[str] = field(default_factory=list)
    sample_size: int = 100
    max_full_scan_rows: int = 10_000
    row_count_tolerance: int = 0
    row_count_tolerance_pct: float = 0.0
    tolerances: Tolerances = field(default_factory=Tolerances)
    checks: Checks = field(default_factory=Checks)


@dataclass(frozen=True, slots=True)
class ParityConfig:
    source: WarehouseConfig
    target: WarehouseConfig
    models: list[ModelMapping]
    defaults: Defaults = field(default_factory=Defaults)
    version: int = 1
    path: Path | None = None

    def resolved(self, model: ModelMapping) -> ResolvedModel:
        tols = self.defaults.tolerances.overlay(model.tolerances)
        check_data = asdict(self.defaults.checks)
        check_data.update({k: bool(v) for k, v in model.checks.items()})
        return ResolvedModel(
            name=model.name,
            source=model.source,
            target=model.target,
            primary_key=model.primary_key or list(self.defaults.primary_key),
            partition_by=model.partition_by or list(self.defaults.partition_by),
            exclude_columns=list(
                dict.fromkeys([*self.defaults.exclude_columns, *model.exclude_columns])
            ),
            sample_size=model.sample_size
            if model.sample_size is not None
            else self.defaults.sample_size,
            max_full_scan_rows=(
                model.max_full_scan_rows
                if model.max_full_scan_rows is not None
                else self.defaults.max_full_scan_rows
            ),
            row_count_tolerance=(
                model.row_count_tolerance
                if model.row_count_tolerance is not None
                else self.defaults.row_count_tolerance
            ),
            row_count_tolerance_pct=(
                model.row_count_tolerance_pct
                if model.row_count_tolerance_pct is not None
                else self.defaults.row_count_tolerance_pct
            ),
            tolerances=tols,
            checks=Checks(**check_data),
        )


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    name: str
    source: str
    target: str
    primary_key: list[str]
    partition_by: list[str]
    exclude_columns: list[str]
    sample_size: int
    max_full_scan_rows: int
    row_count_tolerance: int
    row_count_tolerance_pct: float
    tolerances: Tolerances
    checks: Checks

    def excluded(self) -> set[str]:
        return {c.lower() for c in self.exclude_columns}


def _warehouse(raw: Any, label: str) -> WarehouseConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"{label} must be a mapping")
    adapter = str(raw.get("adapter") or "").strip().lower()
    if not adapter:
        raise ConfigError(f"{label}.adapter is required")
    known = {
        "adapter",
        "path",
        "schema",
        "database",
        "catalog",
        "account",
        "user",
        "warehouse",
        "role",
        "authenticator",
        "private_key_path",
        "password",
        "server_hostname",
        "http_path",
        "access_token",
        "token",
        "host",
    }
    extra = {k: v for k, v in raw.items() if k not in known}
    token = raw.get("access_token") or raw.get("token")
    hostname = raw.get("server_hostname") or raw.get("host")
    cfg = WarehouseConfig(
        adapter=adapter,
        path=raw.get("path"),
        schema=raw.get("schema"),
        database=raw.get("database"),
        catalog=raw.get("catalog"),
        account=raw.get("account"),
        user=raw.get("user"),
        warehouse=raw.get("warehouse"),
        role=raw.get("role"),
        authenticator=raw.get("authenticator"),
        private_key_path=raw.get("private_key_path"),
        password=raw.get("password"),
        server_hostname=hostname,
        http_path=raw.get("http_path"),
        access_token=token,
        extra=extra,
    )
    cfg.require_adapter()
    if adapter == "duckdb" and not cfg.path:
        raise ConfigError(f"{label}.path is required for the DuckDB adapter")
    return cfg


def _model(raw: Any, index: int) -> ModelMapping:
    if not isinstance(raw, dict):
        raise ConfigError(f"models[{index}] must be a mapping")
    name = str(raw.get("name") or "").strip()
    source = str(raw.get("source") or "").strip()
    target = str(raw.get("target") or "").strip()
    if not name:
        raise ConfigError(f"models[{index}].name is required")
    if not source or not target:
        raise ConfigError(f"models[{index}] ({name}) needs source and target tables")
    tols = raw.get("tolerances") or {}
    if tols is not None and not isinstance(tols, dict):
        raise ConfigError(f"models[{index}].tolerances must be a mapping")
    checks = raw.get("checks") or {}
    if checks is not None and not isinstance(checks, dict):
        raise ConfigError(f"models[{index}].checks must be a mapping")
    return ModelMapping(
        name=name,
        source=source,
        target=target,
        primary_key=_as_list(raw.get("primary_key")),
        partition_by=_as_list(raw.get("partition_by")),
        exclude_columns=_as_list(raw.get("exclude_columns")),
        sample_size=raw.get("sample_size"),
        max_full_scan_rows=raw.get("max_full_scan_rows"),
        row_count_tolerance=raw.get("row_count_tolerance"),
        row_count_tolerance_pct=raw.get("row_count_tolerance_pct"),
        tolerances=dict(tols),
        checks={str(k): bool(v) for k, v in dict(checks).items()},
    )


def _defaults(raw: Any) -> Defaults:
    if raw is None:
        return Defaults()
    if not isinstance(raw, dict):
        raise ConfigError("defaults must be a mapping")
    tols_raw = raw.get("tolerances") or {}
    if not isinstance(tols_raw, dict):
        raise ConfigError("defaults.tolerances must be a mapping")
    checks_raw = raw.get("checks") or {}
    if not isinstance(checks_raw, dict):
        raise ConfigError("defaults.checks must be a mapping")
    check_data = asdict(Checks())
    check_data.update({k: bool(v) for k, v in checks_raw.items() if k in check_data})
    return Defaults(
        primary_key=_as_list(raw.get("primary_key")),
        partition_by=_as_list(raw.get("partition_by")),
        exclude_columns=_as_list(raw.get("exclude_columns")),
        sample_size=int(raw.get("sample_size", 100)),
        max_full_scan_rows=int(raw.get("max_full_scan_rows", 10_000)),
        row_count_tolerance=int(raw.get("row_count_tolerance", 0)),
        row_count_tolerance_pct=float(raw.get("row_count_tolerance_pct", 0.0)),
        tolerances=Tolerances().overlay(tols_raw),
        checks=Checks(**check_data),
    )


def config_from_dict(data: dict[str, Any], *, path: Path | None = None) -> ParityConfig:
    data = _expand_env(data)
    if not isinstance(data, dict):
        raise ConfigError("config root must be a mapping")
    models_raw = data.get("models")
    if not models_raw:
        raise ConfigError("config must define at least one model under `models:`")
    if not isinstance(models_raw, list):
        raise ConfigError("models must be a list")
    source = _warehouse(data.get("source"), "source")
    target = _warehouse(data.get("target"), "target")
    models = [_model(item, i) for i, item in enumerate(models_raw)]
    names = [m.name for m in models]
    if len(names) != len(set(names)):
        raise ConfigError("duplicate model names in config")
    return ParityConfig(
        version=int(data.get("version", 1)),
        source=source,
        target=target,
        models=models,
        defaults=_defaults(data.get("defaults")),
        path=path,
    )


def load_config(path: str | Path) -> ParityConfig:
    cfg_path = Path(path)
    if not cfg_path.is_file():
        raise ConfigError(f"config not found: {cfg_path}")
    try:
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {cfg_path}: {exc}") from exc
    if not raw:
        raise ConfigError(f"empty config: {cfg_path}")
    return config_from_dict(raw, path=cfg_path)


def dump_yaml_commented(config: ParityConfig, *, header: list[str] | None = None) -> str:
    """Emit a reviewable starter YAML (used by `parity init`)."""
    lines: list[str] = []
    if header:
        lines.extend(header)
        if header[-1] != "":
            lines.append("")
    lines.append(f"version: {config.version}")
    lines.append("")
    for label, wh in (("source", config.source), ("target", config.target)):
        lines.append(f"{label}:")
        lines.append(f"  adapter: {wh.adapter}")
        payload = asdict(wh)
        skip = {"adapter", "extra"}
        for key, value in payload.items():
            if key in skip or value in (None, "", [], {}):
                continue
            lines.append(f"  {key}: {_yaml_scalar(value)}")
        lines.append("")
    d = config.defaults
    lines.append("defaults:")
    lines.append(f"  sample_size: {d.sample_size}")
    lines.append(f"  max_full_scan_rows: {d.max_full_scan_rows}")
    lines.append(f"  row_count_tolerance: {d.row_count_tolerance}")
    lines.append(f"  row_count_tolerance_pct: {d.row_count_tolerance_pct}")
    lines.append("  exclude_columns: []")
    lines.append("  tolerances:")
    t = d.tolerances
    lines.append(f"    numeric_abs: {t.numeric_abs}")
    lines.append(f"    numeric_rel: {t.numeric_rel}")
    lines.append(f"    float_epsilon: {t.float_epsilon}")
    lines.append(f"    timestamp_precision: {t.timestamp_precision}")
    lines.append(f"    timestamp_timezone: {t.timestamp_timezone}")
    lines.append(f"    null_empty_string: {str(t.null_empty_string).lower()}")
    lines.append("")
    lines.append("models:")
    for model in config.models:
        lines.append(f"  - name: {model.name}")
        lines.append(f"    source: {model.source}")
        lines.append(f"    target: {model.target}")
        if model.primary_key:
            lines.append(f"    primary_key: [{', '.join(model.primary_key)}]")
        else:
            lines.append("    primary_key: []  # TODO: set a grain before enabling row diffs")
        if model.partition_by:
            lines.append(f"    partition_by: [{', '.join(model.partition_by)}]")
        if model.exclude_columns:
            lines.append(f"    exclude_columns: [{', '.join(model.exclude_columns)}]")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _yaml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if any(ch in text for ch in ":#{}[],&*?|>!%@`'\"") or text == "" or " " in text:
        return json_style_quote(text)
    return text


def json_style_quote(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def with_models(config: ParityConfig, models: list[ModelMapping]) -> ParityConfig:
    return replace(config, models=models)
