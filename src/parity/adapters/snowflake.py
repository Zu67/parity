"""Snowflake adapter (optional extra: ``pip install 'parity[snowflake]'``)."""

from __future__ import annotations

import contextlib
import os
from typing import Any

from parity.adapters.base import Column, WarehouseAdapter
from parity.config import WarehouseConfig
from parity.errors import AdapterError, AdapterNotInstalledError
from parity.sql import split_ident


class SnowflakeAdapter(WarehouseAdapter):
    dialect = "snowflake"

    def __init__(self, config: WarehouseConfig):
        super().__init__(config)
        try:
            import snowflake.connector  # noqa: F401
        except ImportError as exc:
            raise AdapterNotInstalledError(
                "The Snowflake adapter requires an extra package. "
                "Install it with: pip install 'parity[snowflake]'"
            ) from exc
        self._connect()

    def _connect(self) -> None:
        import snowflake.connector

        cfg = self.config
        if not cfg.account or not cfg.user:
            raise AdapterError("Snowflake adapter needs `account` and `user`")
        password = (
            cfg.password
            or os.environ.get("SNOWFLAKE_PASSWORD")
            or os.environ.get("PARITY_SNOWFLAKE_PASSWORD")
        )
        kwargs: dict[str, Any] = {
            "account": cfg.account,
            "user": cfg.user,
        }
        if cfg.authenticator:
            kwargs["authenticator"] = cfg.authenticator
        if password:
            kwargs["password"] = password
        if cfg.warehouse:
            kwargs["warehouse"] = cfg.warehouse
        if cfg.database:
            kwargs["database"] = cfg.database
        if cfg.schema:
            kwargs["schema"] = cfg.schema
        if cfg.role:
            kwargs["role"] = cfg.role
        if cfg.private_key_path:
            kwargs["private_key_file"] = cfg.private_key_path
        kwargs.update(cfg.extra)
        try:
            self._con = snowflake.connector.connect(**kwargs)
        except Exception as exc:
            raise AdapterError(f"Snowflake connection failed: {exc}") from exc

    def get_schema(self, table: str) -> list[Column]:
        parts = split_ident(table)
        name = parts[-1].upper()
        schema = (parts[-2] if len(parts) >= 2 else self.config.schema or "").upper()
        database = (parts[-3] if len(parts) >= 3 else self.config.database or "").upper()
        if not schema:
            raise AdapterError(f"Snowflake table {table!r} is missing a schema")
        info = "information_schema.columns"
        if database:
            info = f"{self.quote(database)}.information_schema.columns"
        sql = (
            f"SELECT column_name, data_type, numeric_precision, numeric_scale "
            f"FROM {info} "
            f"WHERE table_schema = {self.literal(schema)} "
            f"AND table_name = {self.literal(name)} "
            f"ORDER BY ordinal_position"
        )
        rows = self.fetchall(sql)
        columns: list[Column] = []
        for col_name, data_type, precision, scale in rows:
            type_sql = str(data_type)
            if str(data_type).upper() in {"NUMBER", "DECIMAL", "NUMERIC"} and precision is not None:
                scale_i = int(scale or 0)
                type_sql = f"{data_type}({int(precision)},{scale_i})"
            columns.append(Column(name=str(col_name), data_type=type_sql, dialect=self.dialect))
        if not columns:
            raise AdapterError(
                f"Snowflake table not found or has no columns: {self.resolve(table)}"
            )
        return columns

    def fetchall(self, sql: str) -> list[tuple[Any, ...]]:
        try:
            cur = self._con.cursor()
            try:
                cur.execute(sql)
                rows = cur.fetchall() or []
                return [tuple(row) for row in rows]
            finally:
                cur.close()
        except AdapterError:
            raise
        except Exception as exc:
            raise AdapterError(f"Snowflake query failed: {exc}\nSQL: {sql}") from exc

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._con.close()
