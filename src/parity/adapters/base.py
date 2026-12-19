"""Warehouse adapter protocol and shared SQL helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from parity.config import WarehouseConfig
from parity.sql import qualify, quote_ident, split_ident, sql_literal


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    data_type: str
    dialect: str = ""
    nullable: bool | None = None


class WarehouseAdapter(ABC):
    """Pluggable warehouse. Implementations must quote identifiers safely."""

    dialect: str = ""

    def __init__(self, config: WarehouseConfig):
        self.config = config

    # -- naming -------------------------------------------------------------

    def quote(self, name: str) -> str:
        return quote_ident(name, self.dialect)

    def resolve(self, table: str) -> str:
        parts = split_ident(table)
        if not parts:
            raise ValueError("empty table name")
        catalog = self.config.catalog or (
            self.config.database if self.dialect != "snowflake" else None
        )
        schema = self.config.schema
        database = self.config.database if self.dialect == "snowflake" else None
        if len(parts) >= 3:
            return qualify(parts[-3:], self.dialect)
        if len(parts) == 2:
            prefix = [p for p in (catalog or database,) if p]
            return qualify([*prefix, *parts], self.dialect)
        bits = [p for p in (catalog, database, schema, parts[0]) if p]
        # Avoid duplicating database+catalog when both set to the same value.
        deduped: list[str] = []
        for bit in bits:
            if not deduped or deduped[-1] != bit:
                deduped.append(bit)
        return qualify(deduped, self.dialect)

    def table_parts(self, table: str) -> list[str]:
        return split_ident(table)

    def literal(self, value: Any) -> str:
        return sql_literal(value)

    def coalesce_varchar(self, ident: str) -> str:
        return f"COALESCE(CAST({self.quote(ident)} AS VARCHAR), '<NULL>')"

    def concat_ws(self, exprs: list[str]) -> str:
        return "CONCAT_WS('|', " + ", ".join(exprs) + ")"

    def md5(self, expr: str) -> str:
        return f"MD5({expr})"

    def cast_double(self, ident: str) -> str:
        return f"CAST({self.quote(ident)} AS DOUBLE)"

    def is_null_or_empty(self, ident: str) -> str:
        q = self.quote(ident)
        return f"({q} IS NULL OR CAST({q} AS VARCHAR) = '')"

    # -- execution ----------------------------------------------------------

    @abstractmethod
    def get_schema(self, table: str) -> list[Column]:
        raise NotImplementedError

    @abstractmethod
    def fetchall(self, sql: str) -> list[tuple[Any, ...]]:
        raise NotImplementedError

    def fetchone(self, sql: str) -> tuple[Any, ...] | None:
        rows = self.fetchall(sql)
        return rows[0] if rows else None

    def execute(self, sql: str) -> None:
        self.fetchall(sql)

    def close(self) -> None:
        return None

    # -- high-level reads used by the engine --------------------------------

    def row_count(self, table: str) -> int:
        row = self.fetchone(f"SELECT COUNT(*) FROM {self.resolve(table)}")
        if row is None or row[0] is None:
            return 0
        return int(row[0])

    def fetch_rows(
        self,
        table: str,
        columns: list[str],
        *,
        limit: int | None = None,
        order_by_md5: bool = False,
        pk_cols: list[str] | None = None,
        pk_values: list[tuple[Any, ...]] | None = None,
    ) -> list[dict[str, Any]]:
        if not columns:
            return []
        select = ", ".join(self.quote(c) for c in columns)
        sql = f"SELECT {select} FROM {self.resolve(table)}"
        clauses: list[str] = []
        if pk_values is not None and pk_cols:
            if not pk_values:
                return []
            clauses.append(self._pk_in_clause(pk_cols, pk_values))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        if order_by_md5 and pk_cols:
            key = self.concat_ws([self.coalesce_varchar(c) for c in pk_cols])
            sql += f" ORDER BY {self.md5(key)}"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        rows = self.fetchall(sql)
        return [dict(zip(columns, row, strict=False)) for row in rows]

    def _pk_in_clause(self, pk_cols: list[str], pk_values: list[tuple[Any, ...]]) -> str:
        if not pk_values:
            return "TRUE"
        or_parts: list[str] = []
        for values in pk_values:
            ands = [
                f"{self.quote(col)} = {self.literal(val)}"
                if val is not None
                else f"{self.quote(col)} IS NULL"
                for col, val in zip(pk_cols, values, strict=False)
            ]
            or_parts.append("(" + " AND ".join(ands) + ")")
        return "(" + " OR ".join(or_parts) + ")"

    def aggregates(
        self,
        table: str,
        columns: list[Column],
        *,
        null_empty_string: bool,
    ) -> dict[str, dict[str, Any]]:
        from parity.types import parse_type

        if not columns:
            row = self.fetchone(f"SELECT COUNT(*) FROM {self.resolve(table)}")
            n = int(row[0]) if row and row[0] is not None else 0
            return {"__count": {"n": n}}

        pieces = ["COUNT(*) AS _n"]
        for col in columns:
            canon = parse_type(col.data_type, self.dialect)
            ident = col.name
            q = self.quote(ident)
            alias = _agg_alias(ident)
            if canon.family == "string" and null_empty_string:
                null_pred = self.is_null_or_empty(ident)
                distinct_expr = f"NULLIF(TRIM(CAST({q} AS VARCHAR)), '')"
            else:
                null_pred = f"{q} IS NULL"
                distinct_expr = q
            pieces.append(f"SUM(CASE WHEN {null_pred} THEN 1 ELSE 0 END) AS {alias}_nulls")
            pieces.append(f"COUNT(DISTINCT {distinct_expr}) AS {alias}_ndv")
            if canon.is_numeric:
                d = self.cast_double(ident)
                pieces.append(f"MIN({d}) AS {alias}_min")
                pieces.append(f"MAX({d}) AS {alias}_max")
                pieces.append(f"SUM({d}) AS {alias}_sum")
                pieces.append(f"AVG({d}) AS {alias}_avg")
            elif canon.is_temporal or canon.family in {"string", "boolean"}:
                pieces.append(f"MIN({q}) AS {alias}_min")
                pieces.append(f"MAX({q}) AS {alias}_max")
                if canon.family == "boolean":
                    pieces.append(f"SUM(CASE WHEN {q} THEN 1 ELSE 0 END) AS {alias}_sum")
        sql = f"SELECT {', '.join(pieces)} FROM {self.resolve(table)}"
        row = self.fetchone(sql)
        if row is None:
            return {}
        mapping = dict(zip(_select_aliases(pieces), row, strict=False))
        n = int(mapping.get("_n") or 0)
        out: dict[str, dict[str, Any]] = {"__count": {"n": n}}
        for col in columns:
            alias = _agg_alias(col.name)
            nulls = mapping.get(f"{alias}_nulls")
            out[col.name] = {
                "min": mapping.get(f"{alias}_min"),
                "max": mapping.get(f"{alias}_max"),
                "sum": mapping.get(f"{alias}_sum"),
                "avg": mapping.get(f"{alias}_avg"),
                "ndv": mapping.get(f"{alias}_ndv"),
                "nulls": int(nulls or 0),
                "n": n,
                "null_rate": (int(nulls or 0) / n) if n else 0.0,
            }
        return out

    def partition_stats(
        self,
        table: str,
        partition_cols: list[str],
        numeric_cols: list[str],
    ) -> list[dict[str, Any]]:
        if not partition_cols:
            return []
        select_parts = [self.quote(c) for c in partition_cols]
        select_parts.append("COUNT(*) AS _n")
        for col in numeric_cols:
            alias = _agg_alias(col)
            select_parts.append(f"SUM({self.cast_double(col)}) AS {alias}_sum")
        group = ", ".join(self.quote(c) for c in partition_cols)
        order = group
        sql = (
            f"SELECT {', '.join(select_parts)} FROM {self.resolve(table)} "
            f"GROUP BY {group} ORDER BY {order}"
        )
        rows = self.fetchall(sql)
        results: list[dict[str, Any]] = []
        for row in rows:
            part = dict(zip(partition_cols, row[: len(partition_cols)], strict=False))
            rest = row[len(partition_cols) :]
            n = int(rest[0] or 0)
            sums = {col: rest[i + 1] for i, col in enumerate(numeric_cols)}
            results.append({"partition": part, "n": n, "sums": sums})
        return results


def _agg_alias(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in name)
    return f"c_{cleaned.lower()}"


def _select_aliases(pieces: list[str]) -> list[str]:
    aliases: list[str] = []
    for piece in pieces:
        if " AS " in piece.upper():
            aliases.append(piece.rsplit(" AS ", 1)[-1].rsplit(" as ", 1)[-1].strip())
        else:
            aliases.append(piece)
    return aliases
