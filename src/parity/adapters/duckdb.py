"""Built-in DuckDB adapter — local, zero warehouse credentials."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

import duckdb

from parity.adapters.base import Column, WarehouseAdapter
from parity.config import WarehouseConfig
from parity.errors import AdapterError
from parity.sql import split_ident

_CONNECTIONS: dict[str, duckdb.DuckDBPyConnection] = {}


def reset_connections() -> None:
    """Close cached file-backed connections (used by the demo rebuild)."""
    for con in _CONNECTIONS.values():
        with contextlib.suppress(Exception):
            con.close()
    _CONNECTIONS.clear()


def _connect(path: str) -> tuple[duckdb.DuckDBPyConnection, bool]:
    if path == ":memory:":
        return duckdb.connect(":memory:"), True
    resolved = str(Path(path).expanduser().resolve())
    if resolved not in _CONNECTIONS:
        Path(resolved).parent.mkdir(parents=True, exist_ok=True)
        _CONNECTIONS[resolved] = duckdb.connect(resolved)
    return _CONNECTIONS[resolved], False


class DuckDBAdapter(WarehouseAdapter):
    dialect = "duckdb"

    def __init__(
        self,
        config: WarehouseConfig,
        *,
        connection: duckdb.DuckDBPyConnection | None = None,
    ):
        super().__init__(config)
        self._owns = False
        if connection is not None:
            self._con = connection
        else:
            path = config.path or ":memory:"
            self._con, self._owns = _connect(path)
        schema = config.schema
        if schema:
            self._con.execute(f"CREATE SCHEMA IF NOT EXISTS {self.quote(schema)}")

    def get_schema(self, table: str) -> list[Column]:
        qname = self.resolve(table)
        try:
            rows = self._con.execute(f"DESCRIBE {qname}").fetchall()
        except Exception as exc:
            raise AdapterError(f"DuckDB DESCRIBE failed for {qname}: {exc}") from exc
        columns: list[Column] = []
        for row in rows:
            name = str(row[0])
            data_type = str(row[1])
            nullable = None
            if len(row) > 2 and row[2] is not None:
                nullable = str(row[2]).upper() in {"YES", "Y", "TRUE"}
            columns.append(
                Column(name=name, data_type=data_type, dialect=self.dialect, nullable=nullable)
            )
        return columns

    def fetchall(self, sql: str) -> list[tuple[Any, ...]]:
        try:
            return list(self._con.execute(sql).fetchall())
        except Exception as exc:
            raise AdapterError(f"DuckDB query failed: {exc}\nSQL: {sql}") from exc

    def execute(self, sql: str) -> None:
        try:
            self._con.execute(sql)
        except Exception as exc:
            raise AdapterError(f"DuckDB execute failed: {exc}\nSQL: {sql}") from exc

    def close(self) -> None:
        if self._owns:
            self._con.close()

    def table_exists(self, table: str) -> bool:
        parts = split_ident(table)
        name = parts[-1]
        schema = parts[-2] if len(parts) >= 2 else (self.config.schema or "main")
        row = self.fetchone(
            "SELECT 1 FROM information_schema.tables "
            f"WHERE lower(table_schema) = lower({self.literal(schema)}) "
            f"AND lower(table_name) = lower({self.literal(name)})"
        )
        return row is not None
