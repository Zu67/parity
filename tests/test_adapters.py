from __future__ import annotations

from parity.adapters import get_adapter
from parity.config import WarehouseConfig
from parity.sql import quote_ident, split_ident, sql_literal


def test_split_and_quote() -> None:
    assert split_ident('analytics."My Table".customers') == ["analytics", "My Table", "customers"]
    assert quote_ident("my`col", "databricks") == "`my``col`"
    assert quote_ident('he said "hi"', "snowflake") == '"he said ""hi"""'
    assert sql_literal(None) == "NULL"
    assert sql_literal(True) == "TRUE"
    assert "O''Brien" in sql_literal("O'Brien")


def test_duckdb_resolve_and_schema(adapters) -> None:
    src, _tgt, _path = adapters
    src.execute("CREATE TABLE src.dim_x (id INTEGER, name VARCHAR)")
    cols = src.get_schema("dim_x")
    names = [c.name.lower() for c in cols]
    assert names == ["id", "name"]
    assert src.row_count("dim_x") == 0
    q = src.resolve("dim_x")
    assert "src" in q.lower() or "src" in q


def test_get_adapter_duckdb(db_path) -> None:
    adapter = get_adapter(WarehouseConfig(adapter="duckdb", path=str(db_path), schema="src"))
    adapter.execute("CREATE TABLE src.z AS SELECT 1 AS id")
    assert adapter.row_count("z") == 1
    adapter.close()
