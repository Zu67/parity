"""Reconciliation engine: schema, counts, aggregates, partitions, row diffs."""

from __future__ import annotations

import time
from typing import Any

from parity.adapters import WarehouseAdapter, get_adapter
from parity.adapters.base import Column
from parity.compare import (
    format_value,
    normalize_string,
    numbers_close,
    pk_tuple,
    to_float,
    values_equal,
)
from parity.config import ParityConfig, ResolvedModel, Tolerances
from parity.errors import AdapterError, ParityError
from parity.explain import attach_explanations
from parity.models import CheckResult, ModelResult, RunReport, utc_now
from parity.types import CanonicalType, parse_type, types_compatible


def run(
    config: ParityConfig,
    *,
    source: WarehouseAdapter | None = None,
    target: WarehouseAdapter | None = None,
    sfdb_findings: list[dict[str, Any]] | None = None,
    models_dir: str | None = None,
) -> RunReport:
    started = time.perf_counter()
    own_source = source is None
    own_target = target is None
    src = source or get_adapter(config.source)
    tgt = target or get_adapter(config.target)
    results: list[ModelResult] = []
    try:
        for mapping in config.models:
            resolved = config.resolved(mapping)
            results.append(_reconcile_model(src, tgt, resolved))
    finally:
        if own_source:
            src.close()
        if own_target:
            tgt.close()

    attach_explanations(results, sfdb_findings=sfdb_findings, models_dir=models_dir)

    passed = sum(1 for r in results if r.status == "pass")
    failed = sum(1 for r in results if r.status == "fail")
    skipped = sum(1 for r in results if r.status == "skip")
    errors = sum(1 for r in results if r.status == "error")
    if errors:
        overall: str = "error"
    elif failed:
        overall = "fail"
    else:
        overall = "pass"
    return RunReport(
        status=overall,  # type: ignore[arg-type]
        generated_at=utc_now(),
        source_adapter=config.source.adapter,
        target_adapter=config.target.adapter,
        models=results,
        passed=passed,
        failed=failed,
        skipped=skipped,
        errors=errors,
        duration_ms=(time.perf_counter() - started) * 1000,
        config_path=str(config.path) if config.path else None,
    )


def _reconcile_model(
    source: WarehouseAdapter,
    target: WarehouseAdapter,
    model: ResolvedModel,
) -> ModelResult:
    started = time.perf_counter()
    result = ModelResult(
        name=model.name,
        source_table=model.source,
        target_table=model.target,
        status="pass",
    )
    try:
        src_cols = source.get_schema(model.source)
        tgt_cols = target.get_schema(model.target)
        schema_check = _check_schema(src_cols, tgt_cols, model)
        result.checks.append(schema_check)

        comparable = _comparable_columns(src_cols, tgt_cols, model)
        if model.checks.row_count:
            result.checks.append(_check_row_count(source, target, model))
        if model.checks.aggregates:
            result.checks.append(_check_aggregates(source, target, model, comparable))
        if model.checks.partitions:
            result.checks.append(_check_partitions(source, target, model, comparable))
        if model.checks.row_diffs:
            result.checks.append(_check_row_diffs(source, target, model, comparable))
    except (AdapterError, ParityError) as exc:
        result.status = "error"
        result.error = str(exc)
        result.duration_ms = (time.perf_counter() - started) * 1000
        return result
    except Exception as exc:
        result.status = "error"
        result.error = f"{type(exc).__name__}: {exc}"
        result.duration_ms = (time.perf_counter() - started) * 1000
        return result

    if any(c.status == "fail" for c in result.checks):
        result.status = "fail"
    elif result.checks and all(c.status == "skip" for c in result.checks):
        result.status = "skip"
    else:
        result.status = "pass"
    result.duration_ms = (time.perf_counter() - started) * 1000
    return result


def _check_schema(
    src_cols: list[Column],
    tgt_cols: list[Column],
    model: ResolvedModel,
) -> CheckResult:
    exclude = model.excluded()
    src_map = {c.name.lower(): c for c in src_cols if c.name.lower() not in exclude}
    tgt_map = {c.name.lower(): c for c in tgt_cols if c.name.lower() not in exclude}
    missing = sorted(set(src_map) - set(tgt_map))
    extra = sorted(set(tgt_map) - set(src_map))
    type_fails: list[dict[str, Any]] = []
    type_notes: list[dict[str, Any]] = []
    for key in sorted(set(src_map) & set(tgt_map)):
        left, right = src_map[key], tgt_map[key]
        a = parse_type(left.data_type, left.dialect)
        b = parse_type(right.data_type, right.dialect)
        ok, note = types_compatible(a, b)
        payload = {
            "column": left.name,
            "source_type": left.data_type,
            "target_type": right.data_type,
            "note": note,
        }
        if not ok:
            type_fails.append(payload)
        elif note:
            type_notes.append(payload)

    details: list[dict[str, Any]] = []
    if missing:
        details.append({"kind": "missing_in_target", "columns": [src_map[k].name for k in missing]})
    if extra:
        details.append({"kind": "extra_in_target", "columns": [tgt_map[k].name for k in extra]})
    details.extend({"kind": "type_mismatch", **row} for row in type_fails)
    details.extend({"kind": "type_compatible", **row} for row in type_notes)

    failed = bool(missing or extra or type_fails)
    bits: list[str] = []
    if missing:
        bits.append(f"{len(missing)} missing in target")
    if extra:
        bits.append(f"{len(extra)} extra in target")
    if type_fails:
        bits.append(f"{len(type_fails)} incompatible types")
    if type_notes and not failed:
        bits.append(f"{len(type_notes)} compatible dialect mappings")
    summary = (
        "; ".join(bits)
        if bits
        else (
            f"{len(src_map)} columns match ({len(type_notes)} dialect mappings)"
            if type_notes
            else f"{len(src_map)} columns match"
        )
    )
    return CheckResult(
        name="schema",
        status="fail" if failed else "pass",
        summary=summary,
        details=details,
    )


def _comparable_columns(
    src_cols: list[Column],
    tgt_cols: list[Column],
    model: ResolvedModel,
) -> list[tuple[Column, Column, CanonicalType]]:
    exclude = model.excluded()
    tgt_map = {c.name.lower(): c for c in tgt_cols}
    out: list[tuple[Column, Column, CanonicalType]] = []
    for col in src_cols:
        if col.name.lower() in exclude:
            continue
        other = tgt_map.get(col.name.lower())
        if other is None:
            continue
        canon = parse_type(col.data_type, col.dialect)
        out.append((col, other, canon))
    return out


def _check_row_count(
    source: WarehouseAdapter,
    target: WarehouseAdapter,
    model: ResolvedModel,
) -> CheckResult:
    src_n = source.row_count(model.source)
    tgt_n = target.row_count(model.target)
    diff = abs(src_n - tgt_n)
    pct = (diff / src_n) if src_n else (0.0 if tgt_n == 0 else 1.0)
    abs_ok = diff <= model.row_count_tolerance
    pct_ok = pct <= model.row_count_tolerance_pct
    # Either tolerance may pass the check when configured; both default to 0.
    ok = abs_ok or (model.row_count_tolerance_pct > 0 and pct_ok)
    if model.row_count_tolerance == 0 and model.row_count_tolerance_pct == 0.0:
        ok = diff == 0
    summary = f"{src_n} vs {tgt_n} (Δ {diff})"
    return CheckResult(
        name="row_count",
        status="pass" if ok else "fail",
        summary=summary,
        details=[{"source": src_n, "target": tgt_n, "abs_diff": diff, "rel_diff": pct}],
    )


def _check_aggregates(
    source: WarehouseAdapter,
    target: WarehouseAdapter,
    model: ResolvedModel,
    comparable: list[tuple[Column, Column, CanonicalType]],
) -> CheckResult:
    src_aggs = source.aggregates(
        model.source,
        [c for c, _, _ in comparable],
        null_empty_string=model.tolerances.null_empty_string,
    )
    tgt_aggs = target.aggregates(
        model.target,
        [c for _, c, _ in comparable],
        null_empty_string=model.tolerances.null_empty_string,
    )
    mismatches: list[dict[str, Any]] = []
    tols = model.tolerances
    for src_col, _tgt_col, canon in comparable:
        left = src_aggs.get(src_col.name) or src_aggs.get(_tgt_col.name) or {}
        # target may preserve its own casing
        right = tgt_aggs.get(_tgt_col.name) or tgt_aggs.get(src_col.name) or {}
        stats = ["min", "max", "sum", "avg", "ndv", "null_rate"]
        for stat in stats:
            lv, rv = left.get(stat), right.get(stat)
            if lv is None and rv is None:
                continue
            if stat == "null_rate":
                close = numbers_close(lv, rv, Tolerances(numeric_abs=1e-12, numeric_rel=0.0))
            elif stat == "ndv":
                close = lv == rv
            elif canon.family == "float" or stat in {"sum", "avg"}:
                close = numbers_close(lv, rv, tols, is_float=canon.family == "float")
            elif canon.is_numeric:
                close = numbers_close(lv, rv, tols, is_float=False)
            elif canon.is_temporal:
                close = values_equal(lv, rv, canon, tols)
            elif canon.family == "string":
                close = normalize_string(lv, tols) == normalize_string(rv, tols)
            else:
                close = lv == rv
            if not close:
                mismatches.append(
                    {
                        "column": src_col.name,
                        "stat": stat,
                        "source": _jsonable(lv),
                        "target": _jsonable(rv),
                        "type": canon.family,
                    }
                )
    n_cols = len(comparable)
    if mismatches:
        cols = sorted({m["column"] for m in mismatches})
        summary = f"{len(mismatches)} aggregate diffs on {len(cols)} columns"
        status = "fail"
    else:
        summary = f"{n_cols} columns within tolerance"
        status = "pass"
    return CheckResult(name="aggregates", status=status, summary=summary, details=mismatches)


def _check_partitions(
    source: WarehouseAdapter,
    target: WarehouseAdapter,
    model: ResolvedModel,
    comparable: list[tuple[Column, Column, CanonicalType]],
) -> CheckResult:
    if not model.partition_by:
        return CheckResult(
            name="partitions",
            status="skip",
            summary="no partition_by configured",
        )
    numeric = [
        src.name
        for src, _, canon in comparable
        if canon.is_numeric and src.name.lower() not in {p.lower() for p in model.partition_by}
    ]
    src_parts = source.partition_stats(model.source, model.partition_by, numeric)
    tgt_parts = target.partition_stats(model.target, model.partition_by, numeric)

    def key_of(row: dict[str, Any]) -> tuple[Any, ...]:
        part = row["partition"]
        return tuple(part.get(c) for c in model.partition_by)

    src_map = {key_of(r): r for r in src_parts}
    tgt_map = {key_of(r): r for r in tgt_parts}
    details: list[dict[str, Any]] = []
    for key in sorted(set(src_map) - set(tgt_map), key=lambda x: tuple(str(i) for i in x)):
        details.append(
            {
                "kind": "missing_in_target",
                "partition": dict(zip(model.partition_by, key, strict=False)),
                "source_n": src_map[key]["n"],
            }
        )
    for key in sorted(set(tgt_map) - set(src_map), key=lambda x: tuple(str(i) for i in x)):
        details.append(
            {
                "kind": "extra_in_target",
                "partition": dict(zip(model.partition_by, key, strict=False)),
                "target_n": tgt_map[key]["n"],
            }
        )
    tols = model.tolerances
    for key in sorted(set(src_map) & set(tgt_map), key=lambda x: tuple(str(i) for i in x)):
        s, t = src_map[key], tgt_map[key]
        issues: list[str] = []
        if s["n"] != t["n"]:
            issues.append(f"count {s['n']} vs {t['n']}")
        for col in numeric:
            if not numbers_close(s["sums"].get(col), t["sums"].get(col), tols):
                issues.append(f"sum({col})")
        if issues:
            details.append(
                {
                    "kind": "checksum_mismatch",
                    "partition": dict(zip(model.partition_by, key, strict=False)),
                    "source_n": s["n"],
                    "target_n": t["n"],
                    "issues": issues,
                }
            )
    if details:
        summary = f"{len(details)} partition diffs ({len(src_map)} source / {len(tgt_map)} target)"
        status = "fail"
    else:
        summary = f"{len(src_map)} partitions match"
        status = "pass"
    return CheckResult(name="partitions", status=status, summary=summary, details=details)


def _check_row_diffs(
    source: WarehouseAdapter,
    target: WarehouseAdapter,
    model: ResolvedModel,
    comparable: list[tuple[Column, Column, CanonicalType]],
) -> CheckResult:
    if not model.primary_key:
        return CheckResult(
            name="row_diffs",
            status="skip",
            summary="no primary_key configured",
        )
    pk = model.primary_key
    compare_names = [src.name for src, _, _ in comparable]
    # Always include PK columns for identity even if excluded from value compare.
    fetch_cols = list(dict.fromkeys([*pk, *compare_names]))
    src_n = source.row_count(model.source)
    tgt_n = target.row_count(model.target)
    sampled = max(src_n, tgt_n) > model.max_full_scan_rows
    if sampled:
        src_probe = source.fetch_rows(
            model.source,
            fetch_cols,
            limit=model.sample_size,
            order_by_md5=True,
            pk_cols=pk,
        )
        tgt_probe = target.fetch_rows(
            model.target,
            fetch_cols,
            limit=model.sample_size,
            order_by_md5=True,
            pk_cols=pk,
        )
        keys = list(
            dict.fromkeys([_pk_key(r, pk) for r in src_probe] + [_pk_key(r, pk) for r in tgt_probe])
        )
        src_rows = source.fetch_rows(model.source, fetch_cols, pk_cols=pk, pk_values=keys)
        tgt_rows = target.fetch_rows(model.target, fetch_cols, pk_cols=pk, pk_values=keys)
    else:
        src_rows = source.fetch_rows(model.source, fetch_cols)
        tgt_rows = target.fetch_rows(model.target, fetch_cols)
    src_map = {_pk_key(r, pk): r for r in src_rows}
    tgt_map = {_pk_key(r, pk): r for r in tgt_rows}

    canons = {src.name.lower(): canon for src, _, canon in comparable}
    details: list[dict[str, Any]] = []
    missing_target = 0
    missing_source = 0
    value_mismatch = 0

    all_keys = list(dict.fromkeys([*src_map, *tgt_map]))
    for key in all_keys:
        srow = src_map.get(key)
        trow = tgt_map.get(key)
        pk_obj = dict(zip(pk, key, strict=False))
        if srow is None:
            missing_source += 1
            if len(details) < model.sample_size:
                details.append({"kind": "missing_in_source", "pk": pk_obj})
            continue
        if trow is None:
            missing_target += 1
            if len(details) < model.sample_size:
                details.append({"kind": "missing_in_target", "pk": pk_obj})
            continue
        if not srow or not trow:
            continue
        col_diffs: list[dict[str, Any]] = []
        for col in compare_names:
            if col.lower() in {p.lower() for p in pk}:
                # still compare PK-equal rows' non-key values; PK itself should match
                pass
            canon = canons.get(col.lower())
            if canon is None:
                continue
            lv = _row_get(srow, col)
            rv = _row_get(trow, col)
            if not values_equal(lv, rv, canon, model.tolerances):
                col_diffs.append(
                    {
                        "column": col,
                        "source": format_value(lv),
                        "target": format_value(rv),
                    }
                )
        if col_diffs:
            value_mismatch += 1
            if len(details) < model.sample_size:
                details.append(
                    {
                        "kind": "value_mismatch",
                        "pk": pk_obj,
                        "columns": col_diffs,
                    }
                )

    total = missing_source + missing_target + value_mismatch
    prefix = "sampled " if sampled else ""
    if total:
        summary = (
            f"{prefix}{value_mismatch} value diffs, "
            f"{missing_target} missing in target, {missing_source} missing in source"
        )
        status = "fail"
    else:
        n = len(src_map)
        summary = f"{prefix}{n} keys match"
        status = "pass"
    details.insert(
        0,
        {
            "kind": "stats",
            "sampled": sampled,
            "source_rows": src_n,
            "target_rows": tgt_n,
            "value_mismatch": value_mismatch,
            "missing_in_target": missing_target,
            "missing_in_source": missing_source,
        },
    )
    return CheckResult(name="row_diffs", status=status, summary=summary, details=details)


def _pk_key(row: dict[str, Any], pk: list[str]) -> tuple[Any, ...]:
    return pk_tuple(row, pk)


def _row_get(row: dict[str, Any], column: str) -> Any:
    if column in row:
        return row[column]
    lower = column.lower()
    for key, value in row.items():
        if str(key).lower() == lower:
            return value
    return None


def _jsonable(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float):
        f = to_float(value)
        return f
    try:
        if hasattr(value, "isoformat"):
            return value.isoformat()  # type: ignore[no-any-return]
    except Exception:
        pass
    if hasattr(value, "__float__") and not isinstance(value, bool):
        try:
            return float(value)
        except Exception:
            return str(value)
    if isinstance(value, (int, str, bool)):
        return value
    return str(value)
