from __future__ import annotations

from datetime import UTC, datetime

from parity.compare import numbers_close, values_equal
from parity.config import (
    Checks,
    Defaults,
    ModelMapping,
    ParityConfig,
    Tolerances,
    WarehouseConfig,
    config_from_dict,
)
from parity.engine import run
from parity.types import parse_type


def test_numeric_abs_and_rel() -> None:
    tight = Tolerances(numeric_abs=0.0, numeric_rel=0.0, float_epsilon=0.0)
    assert not numbers_close(10.0, 10.2, tight)
    assert numbers_close(10.0, 10.2, Tolerances(numeric_abs=0.25))
    assert numbers_close(100.0, 101.0, Tolerances(numeric_rel=0.02))
    assert not numbers_close(100.0, 101.0, Tolerances(numeric_rel=0.005))


def test_float_epsilon() -> None:
    t = Tolerances(float_epsilon=1e-6, numeric_abs=0.0, numeric_rel=0.0)
    assert numbers_close(1.0, 1.0 + 1e-9, t, is_float=True)


def test_null_empty_string_normalization() -> None:
    t = Tolerances(null_empty_string=True)
    canon = parse_type("VARCHAR")
    assert values_equal(None, "", canon, t)
    assert values_equal("", "  ", canon, t) is True or values_equal("", None, canon, t)
    assert values_equal(None, "", canon, Tolerances(null_empty_string=False)) is False


def test_timestamp_precision() -> None:
    canon = parse_type("TIMESTAMP")
    a = datetime(2024, 6, 15, 12, 0, 0, 123456)
    b = datetime(2024, 6, 15, 12, 0, 0, 123000)
    assert values_equal(a, b, canon, Tolerances(timestamp_precision="milliseconds"))
    assert not values_equal(a, b, canon, Tolerances(timestamp_precision="microseconds"))


def test_timestamp_timezone_normalize() -> None:
    canon = parse_type("TIMESTAMP_TZ")
    naive = datetime(2024, 1, 1, 12, 0, 0)
    aware = datetime(2024, 1, 1, 12, 0, 0, tzinfo=UTC)
    assert values_equal(naive, aware, canon, Tolerances(timestamp_timezone="normalize"))


def test_engine_applies_float_epsilon(adapters) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT 1 AS id, 10.0::DOUBLE AS amount")
    tgt.execute("CREATE TABLE tgt.t AS SELECT 1 AS id, 10.0000005::DOUBLE AS amount")
    cfg = ParityConfig(
        source=WarehouseConfig(adapter="duckdb", path=str(path), schema="src"),
        target=WarehouseConfig(adapter="duckdb", path=str(path), schema="tgt"),
        models=[ModelMapping(name="t", source="t", target="t", primary_key=["id"])],
        defaults=Defaults(
            tolerances=Tolerances(float_epsilon=1e-6),
            checks=Checks(partitions=False),
        ),
    )
    report = run(cfg, source=src, target=tgt)
    assert report.status == "pass"


def test_numeric_scale_alias_in_yaml() -> None:
    cfg = config_from_dict(
        {
            "source": {"adapter": "duckdb", "path": "a.duckdb"},
            "target": {"adapter": "duckdb", "path": "b.duckdb"},
            "defaults": {"tolerances": {"numeric_scale": 0.01}},
            "models": [{"name": "m", "source": "s.t", "target": "t.t"}],
        }
    )
    assert cfg.defaults.tolerances.numeric_abs == 0.01
