"""Identifier quoting, name splitting, and SQL literal helpers."""

from __future__ import annotations

import math
from datetime import date, datetime
from decimal import Decimal
from typing import Any


def split_ident(name: str) -> list[str]:
    """Split a possibly-quoted dotted identifier into parts."""
    text = name.strip()
    if not text:
        return []
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                nxt = text[i + 1] if i + 1 < len(text) else ""
                if nxt == quote:
                    buf.append(quote)
                    i += 2
                    continue
                quote = None
                i += 1
                continue
            buf.append(ch)
            i += 1
            continue
        if ch in {'"', "`", "["}:
            quote = "]" if ch == "[" else ch
            i += 1
            continue
        if ch == ".":
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def quote_ident(name: str, dialect: str) -> str:
    """Quote a single identifier for the given dialect."""
    if dialect == "databricks":
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def qualify(parts: list[str], dialect: str) -> str:
    return ".".join(quote_ident(p, dialect) for p in parts if p)


def sql_literal(value: Any) -> str:
    """Render a Python value as a SQL literal (ANSI-ish)."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return "NULL"
        return repr(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return f"TIMESTAMP '{value.strftime('%Y-%m-%d %H:%M:%S.%f')}'"
    if isinstance(value, date):
        return f"DATE '{value.isoformat()}'"
    text = str(value).replace("'", "''")
    return f"'{text}'"
