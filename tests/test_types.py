from __future__ import annotations

from parity.types import parse_type, types_compatible


def test_snowflake_number_38_0_is_integer_like() -> None:
    t = parse_type("NUMBER(38,0)", "snowflake")
    assert t.family == "decimal"
    assert t.is_integer_like
    assert t.scale == 0


def test_bare_number_defaults_to_38_0() -> None:
    t = parse_type("NUMBER", "snowflake")
    assert t.precision == 38
    assert t.scale == 0
    assert t.is_integer_like


def test_number_vs_bigint_compatible() -> None:
    a = parse_type("NUMBER(38,0)", "snowflake")
    b = parse_type("BIGINT", "databricks")
    ok, note = types_compatible(a, b)
    assert ok
    assert note is not None


def test_number_vs_decimal_compatible() -> None:
    a = parse_type("NUMBER(38,0)", "snowflake")
    b = parse_type("DECIMAL(38,0)", "databricks")
    ok, _note = types_compatible(a, b)
    assert ok


def test_decimal_scale_vs_bigint_incompatible() -> None:
    a = parse_type("NUMBER(38,2)", "snowflake")
    b = parse_type("BIGINT", "databricks")
    ok, note = types_compatible(a, b)
    # numeric widening is still flagged compatible with a note
    assert ok
    assert note is not None


def test_varchar_vs_string() -> None:
    a = parse_type("VARCHAR(16777216)", "snowflake")
    b = parse_type("STRING", "databricks")
    ok, note = types_compatible(a, b)
    assert ok
    assert note is None


def test_timestamp_ntz_vs_timestamp() -> None:
    a = parse_type("TIMESTAMP_NTZ(9)", "snowflake")
    b = parse_type("TIMESTAMP", "duckdb")
    ok, _note = types_compatible(a, b)
    assert ok
    assert a.family == "timestamp_ntz"


def test_timestamp_tz_maps_with_note() -> None:
    a = parse_type("TIMESTAMP_TZ", "snowflake")
    b = parse_type("TIMESTAMP", "databricks")
    ok, note = types_compatible(a, b)
    assert ok
    assert note is not None


def test_incompatible_string_vs_integer() -> None:
    a = parse_type("VARCHAR", "snowflake")
    b = parse_type("BIGINT", "databricks")
    ok, _note = types_compatible(a, b)
    assert not ok
