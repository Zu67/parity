"""Value comparison with dialect-aware tolerances."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from parity.config import Tolerances
from parity.types import CanonicalType

_MISSING = object()


def to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return value
        return float(value)
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return Decimal(str(value))
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def numbers_close(
    left: Any,
    right: Any,
    tolerances: Tolerances,
    *,
    is_float: bool = False,
) -> bool:
    if left is None and right is None:
        return True
    if left is None or right is None:
        return False
    lf = to_float(left)
    rf = to_float(right)
    if lf is None or rf is None:
        return False
    if math.isnan(lf) and math.isnan(rf):
        return True
    if math.isnan(lf) or math.isnan(rf) or math.isinf(lf) or math.isinf(rf):
        return lf == rf
    diff = abs(lf - rf)
    eps = tolerances.float_epsilon if is_float else min(tolerances.float_epsilon, 1e-12)
    if diff <= eps:
        return True
    if diff <= tolerances.numeric_abs:
        return True
    scale = max(abs(lf), abs(rf), 1e-15)
    return (diff / scale) <= tolerances.numeric_rel


def truncate_datetime(value: datetime, precision: str) -> datetime:
    if precision == "seconds":
        return value.replace(microsecond=0)
    if precision == "milliseconds":
        return value.replace(microsecond=(value.microsecond // 1000) * 1000)
    if precision == "microseconds":
        return value.replace(microsecond=value.microsecond)
    # nanoseconds: datetime has no ns; keep microseconds
    return value


def normalize_datetime(value: Any, tolerances: Tolerances) -> datetime | date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        tz_mode = tolerances.timestamp_timezone
        if tz_mode == "normalize" and dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)
        elif tz_mode == "ignore":
            dt = dt.replace(tzinfo=None)
        return truncate_datetime(dt, tolerances.timestamp_precision)
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return normalize_datetime(parsed, tolerances)
    return None


def normalize_string(value: Any, tolerances: Tolerances) -> str | None:
    if value is None:
        return None
    text = str(value)
    if tolerances.null_empty_string and text.strip() == "":
        return None
    return text


def normalize_value(value: Any, canon: CanonicalType, tolerances: Tolerances) -> Any:
    if canon.family == "string":
        return normalize_string(value, tolerances)
    if canon.is_temporal:
        return normalize_datetime(value, tolerances)
    if canon.family == "float":
        return to_float(value)
    if canon.is_numeric:
        return to_decimal(value)
    if canon.family == "boolean":
        if value is None:
            return None
        return bool(value)
    if tolerances.null_empty_string and isinstance(value, str) and value.strip() == "":
        return None
    return value


def values_equal(left: Any, right: Any, canon: CanonicalType, tolerances: Tolerances) -> bool:
    lv = normalize_value(left, canon, tolerances)
    rv = normalize_value(right, canon, tolerances)
    if lv is None and rv is None:
        return True
    if lv is None or rv is None:
        return False
    if canon.family == "float":
        return numbers_close(lv, rv, tolerances, is_float=True)
    if canon.is_numeric:
        return numbers_close(lv, rv, tolerances, is_float=False)
    return lv == rv


def pk_tuple(row: dict[str, Any], pk_cols: list[str]) -> tuple[Any, ...]:
    return tuple(row.get(c) for c in pk_cols)


def format_value(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, float):
        return repr(value)
    return str(value)
