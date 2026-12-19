"""Dialect-aware SQL type parsing and compatibility."""

from __future__ import annotations

import re
from dataclasses import dataclass

_TYPE_RE = re.compile(
    r"""
    ^\s*
    (?P<name>[A-Z][A-Z0-9_ ]*?)
    (?:\s*\(\s*(?P<p>\d+)\s*(?:,\s*(?P<s>\d+))?\s*\))?
    (?P<tz>\s+(?:WITH|WITHOUT)\s+TIME\s+ZONE)?
    \s*$
    """,
    re.IGNORECASE | re.VERBOSE,
)

_FAMILY_ALIASES: dict[str, str] = {
    "INT": "integer",
    "INTEGER": "integer",
    "BIGINT": "integer",
    "SMALLINT": "integer",
    "TINYINT": "integer",
    "BYTEINT": "integer",
    "HUGEINT": "integer",
    "INT32": "integer",
    "INT64": "integer",
    "INT16": "integer",
    "INT8": "integer",
    "LONG": "integer",
    "SHORT": "integer",
    "UINT8": "integer",
    "UINT16": "integer",
    "UINT32": "integer",
    "UINT64": "integer",
    "UBIGINT": "integer",
    "UINTEGER": "integer",
    "DECIMAL": "decimal",
    "NUMERIC": "decimal",
    "NUMBER": "decimal",
    "MONEY": "decimal",
    "FLOAT": "float",
    "FLOAT4": "float",
    "FLOAT8": "float",
    "DOUBLE": "float",
    "DOUBLE PRECISION": "float",
    "REAL": "float",
    "HALF": "float",
    "VARCHAR": "string",
    "CHAR": "string",
    "CHARACTER": "string",
    "CHARACTER VARYING": "string",
    "NCHAR": "string",
    "NVARCHAR": "string",
    "TEXT": "string",
    "STRING": "string",
    "CLOB": "string",
    "BPCHAR": "string",
    "BOOLEAN": "boolean",
    "BOOL": "boolean",
    "DATE": "date",
    "TIME": "time",
    "TIMETZ": "time",
    "TIME WITH TIME ZONE": "time",
    "TIME WITHOUT TIME ZONE": "time",
    "TIMESTAMP": "timestamp_ntz",
    "DATETIME": "timestamp_ntz",
    "TIMESTAMP_NTZ": "timestamp_ntz",
    "TIMESTAMPNTZ": "timestamp_ntz",
    "TIMESTAMP WITHOUT TIME ZONE": "timestamp_ntz",
    "TIMESTAMP_LTZ": "timestamp_tz",
    "TIMESTAMPLTZ": "timestamp_tz",
    "TIMESTAMP_TZ": "timestamp_tz",
    "TIMESTAMPTZ": "timestamp_tz",
    "TIMESTAMP WITH TIME ZONE": "timestamp_tz",
    "BINARY": "binary",
    "VARBINARY": "binary",
    "BYTES": "binary",
    "BYTEA": "binary",
    "BLOB": "binary",
    "VARIANT": "json",
    "OBJECT": "json",
    "ARRAY": "json",
    "MAP": "json",
    "STRUCT": "json",
    "JSON": "json",
    "JSONB": "json",
    "LIST": "json",
    "UUID": "string",
}


@dataclass(frozen=True, slots=True)
class CanonicalType:
    family: str
    precision: int | None = None
    scale: int | None = None
    raw: str = ""

    @property
    def is_numeric(self) -> bool:
        return self.family in {"integer", "decimal", "float"}

    @property
    def is_temporal(self) -> bool:
        return self.family in {"date", "time", "timestamp_ntz", "timestamp_tz"}

    @property
    def is_integer_like(self) -> bool:
        return self.family == "integer" or (self.family == "decimal" and (self.scale or 0) == 0)


def _normalize_name(raw: str) -> str:
    text = raw.strip().upper()
    text = re.sub(r"\s+", " ", text)
    return text


def parse_type(raw: str, dialect: str = "") -> CanonicalType:
    """Parse a warehouse type string into a canonical family."""
    del dialect
    original = raw.strip()
    text = _normalize_name(original)
    # Collapse Snowflake TIMESTAMP_* with precision: TIMESTAMP_NTZ(9)
    text = re.sub(r"(TIMESTAMP_(?:NTZ|LTZ|TZ))\s*\(\s*\d+\s*\)", r"\1", text)
    match = _TYPE_RE.match(text)
    if not match:
        # DuckDB nested types e.g. DECIMAL(18,3) already handled; STRUCT(...)
        head = text.split("(", 1)[0].strip()
        family = _FAMILY_ALIASES.get(head, "unknown")
        return CanonicalType(family=family, raw=original)

    name = _normalize_name(match.group("name"))
    tz = match.group("tz")
    if tz:
        if "WITHOUT" in tz.upper():
            name = "TIMESTAMP WITHOUT TIME ZONE"
        elif name.startswith("TIME") and "TIMESTAMP" not in name:
            name = "TIME WITH TIME ZONE"
        else:
            name = "TIMESTAMP WITH TIME ZONE"
    if name == "DOUBLE PRECISION":
        family = "float"
    else:
        family = _FAMILY_ALIASES.get(name, "unknown")

    precision = int(match.group("p")) if match.group("p") else None
    scale = int(match.group("s")) if match.group("s") else None

    # Snowflake NUMBER / NUMBER(38,0) is integer-like.
    if name == "NUMBER" and scale is None and precision is None:
        precision, scale = 38, 0
    if family == "decimal" and scale is None and precision is not None:
        scale = 0
    return CanonicalType(family=family, precision=precision, scale=scale, raw=original)


def types_compatible(source: CanonicalType, target: CanonicalType) -> tuple[bool, str | None]:
    """Return (compatible, optional note). Compatible includes dialect mappings."""
    if source.family == "unknown" or target.family == "unknown":
        a = _normalize_name(source.raw).split("(")[0]
        b = _normalize_name(target.raw).split("(")[0]
        if a == b:
            return True, None
        return False, f"unrecognized types {source.raw!r} vs {target.raw!r}"

    if source.family == target.family:
        if (
            source.family == "decimal"
            and source.scale is not None
            and target.scale is not None
            and source.scale != target.scale
        ):
            return True, f"decimal scale {source.scale} vs {target.scale}"
        return True, None

    if source.is_integer_like and target.is_integer_like:
        return True, f"{source.raw} ↔ {target.raw} (integer-like, e.g. NUMBER(38,0) ≈ BIGINT)"

    numeric = {"integer", "decimal", "float"}
    if source.family in numeric and target.family in numeric:
        return True, f"{source.family} vs {target.family} (numeric widening / float)"

    temporal_ts = {"timestamp_ntz", "timestamp_tz"}
    if source.family in temporal_ts and target.family in temporal_ts:
        return True, (
            f"{source.family} vs {target.family} "
            "(TIMESTAMP_NTZ/LTZ/TZ mapping — check timezone semantics)"
        )

    if {source.family, target.family} == {"string", "json"}:
        return True, "string vs semi-structured"

    return False, f"{source.raw} ({source.family}) vs {target.raw} ({target.family})"
