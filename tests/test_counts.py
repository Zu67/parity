from __future__ import annotations

from parity.config import (
    Checks,
    Defaults,
    ModelMapping,
    ParityConfig,
    WarehouseConfig,
)
from parity.engine import run


def _cfg(db_path: str, **model_kw: object) -> ParityConfig:
    return ParityConfig(
        source=WarehouseConfig(adapter="duckdb", path=db_path, schema="src"),
        target=WarehouseConfig(adapter="duckdb", path=db_path, schema="tgt"),
        models=[ModelMapping(name="t", source="t", target="t", primary_key=["id"], **model_kw)],
        defaults=Defaults(
            checks=Checks(
                schema=True, row_count=True, aggregates=False, partitions=False, row_diffs=False
            )
        ),
    )


def test_row_count_match(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT 1 AS id UNION ALL SELECT 2")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM src.t")
    report = run(_cfg(str(path)), source=src, target=tgt)
    assert report.models[0].check("row_count").status == "pass"
    assert report.status == "pass"


def test_row_count_mismatch(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT 1 AS id UNION ALL SELECT 2 UNION ALL SELECT 3")
    tgt.execute("CREATE TABLE tgt.t AS SELECT 1 AS id UNION ALL SELECT 2")
    report = run(_cfg(str(path)), source=src, target=tgt)
    check = report.models[0].check("row_count")
    assert check.status == "fail"
    assert check.details[0]["abs_diff"] == 1


def test_row_count_absolute_tolerance(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT 1 AS id UNION ALL SELECT 2 UNION ALL SELECT 3")
    tgt.execute("CREATE TABLE tgt.t AS SELECT 1 AS id UNION ALL SELECT 2")
    report = run(_cfg(str(path), row_count_tolerance=1), source=src, target=tgt)
    assert report.models[0].check("row_count").status == "pass"


def test_row_count_pct_tolerance(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT * FROM range(100) t(id)")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM range(98) t(id)")
    report = run(_cfg(str(path), row_count_tolerance_pct=0.03), source=src, target=tgt)
    assert report.models[0].check("row_count").status == "pass"
    report = run(_cfg(str(path), row_count_tolerance_pct=0.01), source=src, target=tgt)
    assert report.models[0].check("row_count").status == "fail"
