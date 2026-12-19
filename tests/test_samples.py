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
    mapping_kw = {"primary_key": ["id"], **model_kw}
    return ParityConfig(
        source=WarehouseConfig(adapter="duckdb", path=db_path, schema="src"),
        target=WarehouseConfig(adapter="duckdb", path=db_path, schema="tgt"),
        models=[ModelMapping(name="t", source="t", target="t", **mapping_kw)],
        defaults=Defaults(
            checks=Checks(
                schema=True, row_count=True, aggregates=False, partitions=False, row_diffs=True
            )
        ),
    )


def test_row_diffs_match(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'b')) t(id, name)")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM src.t")
    report = run(_cfg(str(path)), source=src, target=tgt)
    assert report.models[0].check("row_diffs").status == "pass"


def test_value_mismatch_pinpoints_pk_and_column(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'b')) t(id, name)")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'Z')) t(id, name)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    check = report.models[0].check("row_diffs")
    assert check.status == "fail"
    mismatch = [d for d in check.details if d.get("kind") == "value_mismatch"]
    assert mismatch
    assert mismatch[0]["pk"] == {"id": 2}
    assert mismatch[0]["columns"][0]["column"] == "name"
    assert mismatch[0]["columns"][0]["source"] == "a" or mismatch[0]["columns"][0]["target"] == "Z"


def test_missing_key_in_target(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'b')) t(id, name)")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM (VALUES (1, 'a')) t(id, name)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    check = report.models[0].check("row_diffs")
    kinds = {d.get("kind") for d in check.details}
    assert "missing_in_target" in kinds


def test_missing_key_in_source(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 'a')) t(id, name)")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'b')) t(id, name)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    kinds = {d.get("kind") for d in report.models[0].check("row_diffs").details}
    assert "missing_in_source" in kinds


def test_composite_primary_key(adapters) -> None:
    src, tgt, path = adapters
    src.execute(
        "CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 'a', 10), (1, 'b', 20)) t(id, kind, n)"
    )
    tgt.execute(
        "CREATE TABLE tgt.t AS SELECT * FROM (VALUES (1, 'a', 10), (1, 'b', 99)) t(id, kind, n)"
    )
    report = run(_cfg(str(path), primary_key=["id", "kind"]), source=src, target=tgt)
    mismatch = [
        d for d in report.models[0].check("row_diffs").details if d.get("kind") == "value_mismatch"
    ]
    assert mismatch[0]["pk"] == {"id": 1, "kind": "b"}


def test_sampled_mode_still_finds_diffs(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT i AS id, i AS n FROM range(50) t(i)")
    tgt.execute(
        "CREATE TABLE tgt.t AS SELECT i AS id, CASE WHEN i = 7 THEN 0 ELSE i END AS n FROM range(50) t(i)"
    )
    report = run(_cfg(str(path), max_full_scan_rows=10, sample_size=50), source=src, target=tgt)
    check = report.models[0].check("row_diffs")
    assert check.status == "fail"
    stats = next(d for d in check.details if d.get("kind") == "stats")
    assert stats["sampled"] is True


def test_row_diffs_skipped_without_pk(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT 1 AS id")
    tgt.execute("CREATE TABLE tgt.t AS SELECT 1 AS id")
    report = run(_cfg(str(path), primary_key=[]), source=src, target=tgt)
    assert report.models[0].check("row_diffs").status == "skip"
