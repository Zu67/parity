"""Adapter factory."""

from __future__ import annotations

from parity.adapters.base import Column, WarehouseAdapter
from parity.adapters.duckdb import DuckDBAdapter
from parity.config import WarehouseConfig
from parity.errors import ConfigError

__all__ = ["Column", "DuckDBAdapter", "WarehouseAdapter", "get_adapter"]


def get_adapter(config: WarehouseConfig, **kwargs: object) -> WarehouseAdapter:
    adapter = config.require_adapter()
    if adapter == "duckdb":
        from parity.adapters.duckdb import DuckDBAdapter as Impl

        return Impl(config, **kwargs)  # type: ignore[arg-type]
    if adapter == "snowflake":
        from parity.adapters.snowflake import SnowflakeAdapter

        return SnowflakeAdapter(config)
    if adapter == "databricks":
        from parity.adapters.databricks import DatabricksAdapter

        return DatabricksAdapter(config)
    raise ConfigError(f"unsupported adapter {adapter!r}")
