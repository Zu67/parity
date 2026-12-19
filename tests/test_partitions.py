from __future__ import annotations

from parity.config import (
    Checks,
    Defaults,
    ModelMapping,
    ParityConfig,
    WarehouseConfig,
)
from parity.engine import run


def _cfg(db_path: str) -> ParityConfig:
    return ParityConfig(
        source=WarehouseConfig(adapter="duckdb", path=db_path, schema="src"),
        target=WarehouseConfig(adapter="duckdb", path=db_path, schema="tgt"),
        models=[
            ModelMapping(
                name="t",
                source="t",
                target="t",
                primary_key=["id"],
                partition_by=["region"],
            )
        ],
        defaults=Defaults(
            checks=Checks(
                schema=True, row_count=True, aggregates=False, partitions=True, row_diffs=False
            )
        ),
    )


def test_partition_checksums_match(adapters) -> None:
    src, tgt, path = adapters
    sql = """
    CREATE TABLE {sch}.t AS SELECT * FROM (VALUES
      (1, 'west', 10.0), (2, 'west', 20.0), (3, 'east', 5.0)
    ) t(id, region, amount)
    """
    src.execute(sql.format(sch="src"))
    tgt.execute(sql.format(sch="tgt"))
    report = run(_cfg(str(path)), source=src, target=tgt)
    assert report.models[0].check("partitions").status == "pass"


def test_partition_count_and_sum_mismatch(adapters) -> None:
    src, tgt, path = adapters
    src.execute(
        """
        CREATE TABLE src.t AS SELECT * FROM (VALUES
          (1, 'west', 10.0), (2, 'west', 20.0), (3, 'east', 5.0)
        ) t(id, region, amount)
        """
    )
    tgt.execute(
        """
        CREATE TABLE tgt.t AS SELECT * FROM (VALUES
          (1, 'west', 10.0), (2, 'west', 99.0), (3, 'east', 5.0), (4, 'north', 1.0)
        ) t(id, region, amount)
        """
    )
    report = run(_cfg(str(path)), source=src, target=tgt)
    check = report.models[0].check("partitions")
    assert check.status == "fail"
    kinds = {d["kind"] for d in check.details}
    assert "checksum_mismatch" in kinds
    assert "extra_in_target" in kinds


def test_partitions_skipped_without_config(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT 1 AS id")
    tgt.execute("CREATE TABLE tgt.t AS SELECT 1 AS id")
    cfg = ParityConfig(
        source=WarehouseConfig(adapter="duckdb", path=str(path), schema="src"),
        target=WarehouseConfig(adapter="duckdb", path=str(path), schema="tgt"),
        models=[ModelMapping(name="t", source="t", target="t", primary_key=["id"])],
        defaults=Defaults(checks=Checks(aggregates=False, row_diffs=False)),
    )
    report = run(cfg, source=src, target=tgt)
    assert report.models[0].check("partitions").status == "skip"
