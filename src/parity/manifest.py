"""Generate a starter `parity.yaml` from a dbt `manifest.json`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from parity.config import (
    Defaults,
    ModelMapping,
    ParityConfig,
    WarehouseConfig,
    dump_yaml_commented,
)
from parity.errors import ConfigError

_TABLE_RESOURCES = {"model", "seed", "snapshot"}


def load_manifest(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"manifest not found: {p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid manifest JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("manifest.json must be an object")
    return data


def _unique_key(node: dict[str, Any]) -> list[str]:
    cfg = node.get("config") or {}
    key = cfg.get("unique_key")
    if isinstance(key, str) and key.strip():
        return [key.strip()]
    if isinstance(key, list):
        return [str(k) for k in key if str(k).strip()]
    # Fall back to a single `id` / `*_id` column when the contract lists one.
    columns = node.get("columns") or {}
    names = (
        [str(c.get("name") or k) for k, c in columns.items()] if isinstance(columns, dict) else []
    )
    ids = [n for n in names if n.lower() == "id" or n.lower().endswith("_id")]
    if len(ids) == 1:
        return ids
    return []


def _relation(node: dict[str, Any], *, database: str | None, schema: str | None) -> str:
    alias = str(node.get("alias") or node.get("name") or "")
    sch = schema or node.get("schema") or ""
    db = database or node.get("database") or node.get("catalog") or ""
    parts = [p for p in (str(db) if db else None, str(sch) if sch else None, alias) if p]
    return ".".join(parts)


def models_from_manifest(
    manifest: dict[str, Any],
    *,
    source_database: str | None = None,
    source_schema: str | None = None,
    target_database: str | None = None,
    target_schema: str | None = None,
    include_seeds: bool = True,
) -> list[ModelMapping]:
    nodes = manifest.get("nodes") or {}
    if not isinstance(nodes, dict):
        raise ConfigError("manifest.nodes must be an object")
    mappings: list[ModelMapping] = []
    for uid, node in nodes.items():
        if not isinstance(node, dict):
            continue
        resource = str(node.get("resource_type") or "")
        if resource == "model" or (include_seeds and resource in _TABLE_RESOURCES):
            pass
        else:
            continue
        if resource not in _TABLE_RESOURCES:
            continue
        name = str(node.get("alias") or node.get("name") or uid.split(".")[-1])
        mappings.append(
            ModelMapping(
                name=name,
                source=_relation(node, database=source_database, schema=source_schema),
                target=_relation(node, database=target_database, schema=target_schema),
                primary_key=_unique_key(node),
            )
        )
    mappings.sort(key=lambda m: m.name)
    # dbt can emit duplicate aliases across packages; keep unique names.
    seen: dict[str, int] = {}
    unique: list[ModelMapping] = []
    for mapping in mappings:
        count = seen.get(mapping.name, 0)
        seen[mapping.name] = count + 1
        if count:
            mapping = ModelMapping(
                name=f"{mapping.name}__{count + 1}",
                source=mapping.source,
                target=mapping.target,
                primary_key=list(mapping.primary_key),
            )
        unique.append(mapping)
    return unique


def init_from_manifest(
    manifest_path: str | Path,
    *,
    source_adapter: str = "snowflake",
    target_adapter: str = "databricks",
    source_database: str | None = None,
    source_schema: str | None = None,
    target_database: str | None = None,
    target_schema: str | None = None,
    target_catalog: str | None = None,
) -> str:
    manifest = load_manifest(manifest_path)
    meta = manifest.get("metadata") or {}
    project = meta.get("project_name") or "dbt_project"
    mappings = models_from_manifest(
        manifest,
        source_database=source_database,
        source_schema=source_schema,
        target_database=target_database or target_catalog,
        target_schema=target_schema,
    )
    if not mappings:
        raise ConfigError("no dbt models/seeds/snapshots found in manifest")

    source = WarehouseConfig(
        adapter=source_adapter,
        database=source_database,
        schema=source_schema,
        account="${SNOWFLAKE_ACCOUNT}" if source_adapter == "snowflake" else None,
        user="${SNOWFLAKE_USER}" if source_adapter == "snowflake" else None,
        warehouse="${SNOWFLAKE_WAREHOUSE}" if source_adapter == "snowflake" else None,
        path="source.duckdb" if source_adapter == "duckdb" else None,
    )
    target = WarehouseConfig(
        adapter=target_adapter,
        catalog=target_catalog,
        database=target_database,
        schema=target_schema,
        server_hostname="${DATABRICKS_SERVER_HOSTNAME}" if target_adapter == "databricks" else None,
        http_path="${DATABRICKS_HTTP_PATH}" if target_adapter == "databricks" else None,
        access_token="${DATABRICKS_TOKEN}" if target_adapter == "databricks" else None,
        path="target.duckdb" if target_adapter == "duckdb" else None,
    )
    config = ParityConfig(
        source=source,
        target=target,
        models=mappings,
        defaults=Defaults(),
    )
    header = [
        f"# Generated by `parity init` from {Path(manifest_path).as_posix()}",
        f"# dbt project: {project}",
        f"# {len(mappings)} models/seeds/snapshots discovered.",
        "# Review primary_key, partition_by, and exclude_columns before `parity run`.",
        "# Columns such as _loaded_at / _dbt_updated_at usually belong in exclude_columns.",
        "",
    ]
    return dump_yaml_commented(config, header=header)
