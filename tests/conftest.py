from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from parity.adapters.duckdb import DuckDBAdapter, reset_connections
from parity.config import WarehouseConfig


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    reset_connections()
    path = tmp_path / "pair.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA src")
    con.execute("CREATE SCHEMA tgt")
    con.close()
    return path


@pytest.fixture
def adapters(db_path: Path) -> tuple[DuckDBAdapter, DuckDBAdapter, Path]:
    src = DuckDBAdapter(WarehouseConfig(adapter="duckdb", path=str(db_path), schema="src"))
    tgt = DuckDBAdapter(WarehouseConfig(adapter="duckdb", path=str(db_path), schema="tgt"))
    return src, tgt, db_path


def exec_sql(adapter: DuckDBAdapter, sql: str) -> None:
    adapter.execute(sql)
