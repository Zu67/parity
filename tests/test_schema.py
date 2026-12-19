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
    mapping = ModelMapping(
        name="t",
        source="t",
        target="t",
        primary_key=["id"],
        **model_kw,
    )
    return ParityConfig(
        source=WarehouseConfig(adapter="duckdb", path=db_path, schema="src"),
        target=WarehouseConfig(adapter="duckdb", path=db_path, schema="tgt"),
        models=[mapping],
        defaults=Defaults(checks=Checks(aggregates=False, partitions=False, row_diffs=False)),
    )


def test_schema_match(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t (id INTEGER, name VARCHAR)")
    tgt.execute("CREATE TABLE tgt.t (id INTEGER, name VARCHAR)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    assert report.status == "pass"
    assert report.models[0].check("schema").status == "pass"


def test_missing_and_extra_columns(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t (id INTEGER, name VARCHAR, extra VARCHAR)")
    tgt.execute("CREATE TABLE tgt.t (id INTEGER, name VARCHAR, bonus INTEGER)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    schema = report.models[0].check("schema")
    assert schema.status == "fail"
    kinds = {d["kind"] for d in schema.details}
    assert "missing_in_target" in kinds
    assert "extra_in_target" in kinds


def test_number_bigint_compatible_via_types(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t (id DECIMAL(38,0), name VARCHAR)")
    tgt.execute("CREATE TABLE tgt.t (id BIGINT, name VARCHAR)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    schema = report.models[0].check("schema")
    assert schema.status == "pass"
    notes = [d for d in schema.details if d["kind"] == "type_compatible"]
    assert notes


def test_incompatible_types_fail(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t (id INTEGER, name VARCHAR)")
    tgt.execute("CREATE TABLE tgt.t (id INTEGER, name INTEGER)")
    report = run(_cfg(str(path)), source=src, target=tgt)
    assert report.models[0].check("schema").status == "fail"


def test_exclude_columns_ignored(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t (id INTEGER, name VARCHAR, _loaded_at TIMESTAMP)")
    tgt.execute("CREATE TABLE tgt.t (id INTEGER, name VARCHAR)")
    report = run(_cfg(str(path), exclude_columns=["_loaded_at"]), source=src, target=tgt)
    assert report.models[0].check("schema").status == "pass"
