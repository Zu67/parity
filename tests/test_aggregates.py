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
                schema=True, row_count=True, aggregates=True, partitions=False, row_diffs=False
            )
        ),
    )


def test_aggregates_match(adapters) -> None:
    src, tgt, path = adapters
    src.execute(
        "CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 10.0), (2, 20.0), (3, NULL)) t(id, amount)"
    )
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM src.t")
    report = run(_cfg(str(path)), source=src, target=tgt)
    assert report.models[0].check("aggregates").status == "pass"


def test_sum_mismatch(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 10.0), (2, 20.0)) t(id, amount)")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM (VALUES (1, 10.0), (2, 21.0)) t(id, amount)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    check = report.models[0].check("aggregates")
    assert check.status == "fail"
    stats = {d["stat"] for d in check.details if d["column"] == "amount"}
    assert "sum" in stats or "avg" in stats or "max" in stats


def test_null_rate_mismatch(adapters) -> None:
    src, tgt, path = adapters
    src.execute(
        "CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 1), (2, 2), (3, 3)) t(id, user_id)"
    )
    tgt.execute(
        "CREATE TABLE tgt.t AS SELECT * FROM (VALUES (1, 1), (2, NULL), (3, 3)) t(id, user_id)"
    )
    report = run(_cfg(str(path)), source=src, target=tgt)
    check = report.models[0].check("aggregates")
    assert check.status == "fail"
    assert any(d["stat"] == "null_rate" for d in check.details)


def test_distinct_count_mismatch(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'b')) t(id, name)")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'a')) t(id, name)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    check = report.models[0].check("aggregates")
    assert check.status == "fail"
    assert any(d["stat"] == "ndv" for d in check.details)
