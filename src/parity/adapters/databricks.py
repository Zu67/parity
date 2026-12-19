"""Databricks SQL adapter (optional extra: ``pip install 'parity[databricks]'``)."""

from __future__ import annotations

import contextlib
import os
from typing import Any

from parity.adapters.base import Column, WarehouseAdapter
from parity.config import WarehouseConfig
from parity.errors import AdapterError, AdapterNotInstalledError
from parity.sql import split_ident


class DatabricksAdapter(WarehouseAdapter):
    dialect = "databricks"

    def __init__(self, config: WarehouseConfig):
        super().__init__(config)
        try:
            from databricks import sql as _dbsql  # noqa: F401
        except ImportError as exc:
            raise AdapterNotInstalledError(
                "The Databricks adapter requires an extra package. "
                "Install it with: pip install 'parity[databricks]'"
            ) from exc
        self._connect()

    def _connect(self) -> None:
        from databricks import sql as dbsql

        cfg = self.config
        hostname = cfg.server_hostname or os.environ.get("DATABRICKS_SERVER_HOSTNAME")
        http_path = cfg.http_path or os.environ.get("DATABRICKS_HTTP_PATH")
        token = (
            cfg.access_token
            or os.environ.get("DATABRICKS_TOKEN")
            or os.environ.get("PARITY_DATABRICKS_TOKEN")
        )
        if not hostname or not http_path:
            raise AdapterError(
                "Databricks adapter needs `server_hostname` and `http_path` "
                "(or DATABRICKS_SERVER_HOSTNAME / DATABRICKS_HTTP_PATH)"
            )
        if not token:
            raise AdapterError("Databricks adapter needs `access_token` or DATABRICKS_TOKEN")
        kwargs: dict[str, Any] = {
            "server_hostname": hostname,
            "http_path": http_path,
            "access_token": token,
        }
        if cfg.catalog:
            kwargs["catalog"] = cfg.catalog
        if cfg.schema:
            kwargs["schema"] = cfg.schema
        kwargs.update(cfg.extra)
        try:
            self._con = dbsql.connect(**kwargs)
        except Exception as exc:
            raise AdapterError(f"Databricks connection failed: {exc}") from exc

    def get_schema(self, table: str) -> list[Column]:
        qname = self.resolve(table)
        rows = self.fetchall(f"DESCRIBE TABLE {qname}")
        columns: list[Column] = []
        for row in rows:
            if not row:
                break
            name = str(row[0] or "").strip()
            if not name or name.startswith("#"):
                break
            data_type = str(row[1] if len(row) > 1 else "")
            columns.append(Column(name=name, data_type=data_type, dialect=self.dialect))
        if not columns:
            # Unity Catalog information_schema fallback.
            parts = split_ident(table)
            tbl = parts[-1]
            schema = parts[-2] if len(parts) >= 2 else (self.config.schema or "")
            catalog = parts[-3] if len(parts) >= 3 else (self.config.catalog or "")
            where = [f"lower(table_name) = lower({self.literal(tbl)})"]
            if schema:
                where.append(f"lower(table_schema) = lower({self.literal(schema)})")
            if catalog:
                where.append(f"lower(table_catalog) = lower({self.literal(catalog)})")
            sql = (
                "SELECT column_name, full_data_type FROM information_schema.columns "
                f"WHERE {' AND '.join(where)} ORDER BY ordinal_position"
            )
            try:
                info_rows = self.fetchall(sql)
            except AdapterError:
                info_rows = []
            columns = [
                Column(name=str(r[0]), data_type=str(r[1]), dialect=self.dialect) for r in info_rows
            ]
        if not columns:
            raise AdapterError(f"Databricks table not found or has no columns: {qname}")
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
            raise AdapterError(f"Databricks query failed: {exc}\nSQL: {sql}") from exc

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._con.close()
