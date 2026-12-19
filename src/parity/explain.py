"""Heuristic root-cause explainer + sfdb-lint finding correlation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from parity.models import Explanation, ModelResult

# Known Snowflake → Databricks semantic-drift patterns (aligned with sfdb-lint codes).
_SQL_PATTERNS: tuple[tuple[str, str, str, str], ...] = (
    (
        r"\bDATEDIFF\s*\(|\bDATE_DIFF\s*\(|\bTIMEDIFF\s*\(|\bTIMESTAMPDIFF\s*\(",
        "SFDB005",
        "DATEDIFF calendar-part vs elapsed-unit semantics",
        "Snowflake DATEDIFF truncates calendar parts (day/month/week honor WEEK_START). "
        "Databricks 3-arg datediff counts elapsed units, so overnight and month-boundary "
        "rows differ by ±1. Rewrite with date_trunc on both sides or verify boundary keys.",
    ),
    (
        r"\bHASH\s*\(",
        "SFDB029",
        "HASH() is not portable — values will not match",
        "Snowflake HASH() is a stable 64-bit function; Spark hash() is 32-bit Murmur3. "
        "Persisted surrogate keys and fingerprints will mismatch every row.",
    ),
    (
        r"\bTRY_CAST\s*\(|\bTRY_TO_|::\s*(NUMBER|DECIMAL|NUMERIC)",
        "SFDB019",
        "TRY_CAST / decimal rounding vs DOUBLE division",
        "Failed TRY_CAST becomes NULL (null-rate drift). Snowflake NUMBER division is "
        "exact decimal; Spark `/` is DOUBLE, which shows up as SUM/AVG / rounding diffs.",
    ),
    (
        r"\bDIV0(NULL)?\s*\(",
        "SFDB019",
        "DIV0 / DIV0NULL have no Databricks builtin",
        "DIV0 returns 0 on divide-by-zero; DIV0NULL returns NULL. Spark `/` errors or "
        "yields IEEE infinities unless rewritten with try_divide / IF.",
    ),
    (
        r"\bCONVERT_TIMEZONE\s*\(|\bTO_TIMESTAMP_(TZ|LTZ)\s*\(|\bTIMESTAMP_TZ\b|\bTIMESTAMP_LTZ\b",
        "SFDB006",
        "Timezone-aware timestamps do not port 1:1",
        "Snowflake TIMESTAMP_TZ stores a per-row offset; Databricks TIMESTAMP is session TZ. "
        "CONVERT_TIMEZONE 2-arg treats NTZ as UTC in Snowflake and as session TZ on Databricks. "
        "Expect hour-sized MIN/MAX shifts.",
    ),
    (
        r"\bORDER\s+BY\b(?![^;]*NULLS)",
        "SFDB018",
        "ORDER BY NULLS FIRST/LAST default differs",
        "Snowflake defaults NULLS LAST on ASC; Spark defaults NULLS FIRST. QUALIFY / "
        "ROW_NUMBER 'latest row' patterns and LIMIT sorts pick different keys.",
    ),
    (
        r"\bEQUAL_NULL\s*\(",
        "SFDB030",
        "EQUAL_NULL is Snowflake-only",
        "Null-safe equality must be rewritten to `<=>` or IS NOT DISTINCT FROM, or join "
        "keys with NULLs will drop/duplicate rows.",
    ),
    (
        r"\bIFF\s*\(",
        "SFDB003",
        "IFF vs IF",
        "Databricks SQL accepts IFF as a synonym of IF; OSS Spark does not. Usually not "
        "a value mismatch on DBSQL.",
    ),
    (
        r"\bQUALIFY\b",
        "SFDB007",
        "QUALIFY window filter",
        "QUALIFY is DBSQL 12+; cardinality changes if the window rewrite is wrong — often "
        "a row-count mismatch.",
    ),
    (
        r"\bSELECT\s+TOP\s+\d+",
        "SFDB020",
        "SELECT TOP n is not Databricks SQL",
        "Must become LIMIT. If TOP was used for 'latest row' without NULLS ordering, "
        "row identity drifts.",
    ),
)

_HOUR_SECONDS = {3600, 7200, 10800, 14400, 18000, 21600, 25200, 28800, 32400, 36000, 39600, 43200}


@dataclass(frozen=True, slots=True)
class SfdbFinding:
    code: str
    severity: str
    message: str
    filename: str
    explanation: str = ""
    suggestion: str | None = None
    line: int | None = None


def load_sfdb_findings(path: str | Path) -> list[dict[str, Any]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "findings" in raw:
        raw = raw["findings"]
    if not isinstance(raw, list):
        raise ValueError(f"sfdb-lint JSON must be a list of findings, got {type(raw).__name__}")
    return [item for item in raw if isinstance(item, dict)]


def parse_findings(raw: list[dict[str, Any]]) -> list[SfdbFinding]:
    out: list[SfdbFinding] = []
    for item in raw:
        out.append(
            SfdbFinding(
                code=str(item.get("code") or ""),
                severity=str(item.get("severity") or "warning"),
                message=str(item.get("message") or ""),
                filename=str(item.get("filename") or item.get("file") or ""),
                explanation=str(item.get("explanation") or ""),
                suggestion=item.get("suggestion"),
                line=item.get("line"),
            )
        )
    return out


def _filename_matches_model(filename: str, model: str) -> bool:
    path = filename.replace("\\", "/").lower()
    stem = Path(filename).stem.lower()
    name = model.lower()
    if stem == name:
        return True
    if f"/{name}." in f"/{path}":
        return True
    if f"/{name}/" in f"/{path}/":
        return True
    # dbt unique_id style model.project.name
    return path.endswith(f".{name}") or path.endswith(f".{name}.sql")


def _scan_sql(text: str) -> list[Explanation]:
    hits: list[Explanation] = []
    seen: set[str] = set()
    for pattern, code, title, detail in _SQL_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL):
            if code in seen:
                continue
            seen.add(code)
            hits.append(
                Explanation(
                    title=title,
                    detail=detail,
                    sfdb_code=code,
                    source="sql-scan",
                )
            )
    return hits


def _load_model_sql(models_dir: str | Path, model_name: str) -> tuple[str | None, str | None]:
    root = Path(models_dir)
    if not root.exists():
        return None, None
    candidates: list[Path] = []
    for ext in (".sql", ".sql.j2"):
        candidates.extend(root.rglob(f"{model_name}{ext}"))
    if not candidates:
        return None, None
    path = sorted(candidates, key=lambda p: len(p.parts))[0]
    try:
        return path.read_text(encoding="utf-8"), str(path)
    except OSError:
        return None, str(path)


def _shape_heuristics(result: ModelResult) -> list[Explanation]:
    explanations: list[Explanation] = []
    schema = result.check("schema")
    aggs = result.check("aggregates")
    diffs = result.check("row_diffs")
    counts = result.check("row_count")

    if schema and schema.failed:
        missing = [d for d in schema.details if d.get("kind") == "missing_in_target"]
        extra = [d for d in schema.details if d.get("kind") == "extra_in_target"]
        types = [d for d in schema.details if d.get("kind") == "type_mismatch"]
        if missing:
            cols = missing[0].get("columns") or []
            explanations.append(
                Explanation(
                    title="Missing columns in target",
                    detail=(
                        "Target relation is missing "
                        + ", ".join(str(c) for c in cols[:8])
                        + ". Common in SELECT * EXCLUDE / renamed columns / dbt contracts "
                        "that dropped a Snowflake-only column."
                    ),
                    sfdb_code="SFDB024",
                    source="heuristic",
                )
            )
        if extra:
            explanations.append(
                Explanation(
                    title="Extra columns in target",
                    detail="Target has columns the source does not. Confirm generated surrogate "
                    "keys, metadata columns, or a different grain.",
                    source="heuristic",
                )
            )
        if types:
            explanations.append(
                Explanation(
                    title="Incompatible column types",
                    detail="Dialect mapping failed. Recheck NUMBER/DECIMAL/BIGINT and "
                    "TIMESTAMP_NTZ vs TIMESTAMP. Compatible mappings are noted but not failed.",
                    source="heuristic",
                )
            )

    if aggs and aggs.failed:
        stats = {d.get("stat") for d in aggs.details}
        types = {d.get("type") for d in aggs.details}
        if "null_rate" in stats:
            explanations.append(
                Explanation(
                    title="Null-rate drift",
                    detail=(
                        "Null rates diverge. Typical causes: empty-string vs NULL, failed "
                        "TRY_CAST / TRY_TO_* becoming NULL, or an OUTER JOIN rewrite. "
                        "Enable `null_empty_string` if VARCHAR '' should match NULL."
                    ),
                    source="heuristic",
                )
            )
        if types & {"float", "decimal", "integer"} and stats & {"sum", "avg", "min", "max"}:
            explanations.append(
                Explanation(
                    title="Numeric aggregate mismatch (rounding / scale)",
                    detail=(
                        "SUM/AVG/MIN/MAX differ beyond numeric_abs / float_epsilon. "
                        "Snowflake NUMBER `/` is exact decimal; Spark `/` is DOUBLE. "
                        "Also check ROUND / CAST scale and DIV0."
                    ),
                    sfdb_code="SFDB019",
                    source="heuristic",
                )
            )
        if types & {"timestamp_ntz", "timestamp_tz", "date"}:
            explanations.append(
                Explanation(
                    title="Timestamp aggregate mismatch",
                    detail=(
                        "MIN/MAX timestamps differ. If the delta is a whole number of hours, "
                        "suspect TIMESTAMP_TZ/LTZ mapping or CONVERT_TIMEZONE 2-arg. If it is "
                        "sub-second, loosen timestamp_precision."
                    ),
                    sfdb_code="SFDB006",
                    source="heuristic",
                )
            )

        hour_like = False
        for item in aggs.details:
            if item.get("type") not in {"timestamp_ntz", "timestamp_tz"}:
                continue
            try:
                from datetime import datetime

                s = item.get("source")
                t = item.get("target")
                if isinstance(s, str) and isinstance(t, str):
                    ds = datetime.fromisoformat(s.replace("Z", "+00:00"))
                    dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
                    delta = abs((ds - dt).total_seconds())
                    if any(abs(delta - h) < 2 for h in _HOUR_SECONDS):
                        hour_like = True
            except Exception:
                continue
        if hour_like:
            explanations.append(
                Explanation(
                    title="Hour-sized timestamp shift (timezone)",
                    detail="Observed ~N-hour MIN/MAX delta — classic session TZ vs UTC vs "
                    "TIMESTAMP_TZ offset drop.",
                    sfdb_code="SFDB025",
                    source="heuristic",
                )
            )

    if diffs and diffs.failed:
        kinds = [d.get("kind") for d in diffs.details]
        if "value_mismatch" in kinds:
            cols: list[str] = []
            for d in diffs.details:
                for c in d.get("columns") or []:
                    cols.append(str(c.get("column")))
            unique = list(dict.fromkeys(cols))
            intish = [c for c in unique if any(tok in c.lower() for tok in ("day", "diff", "age"))]
            if intish:
                explanations.append(
                    Explanation(
                        title="Integer day/diff column mismatch — likely DATEDIFF",
                        detail=(
                            "Columns "
                            + ", ".join(intish)
                            + " differ on sampled keys. Snowflake DATEDIFF(day, 23:00, 01:00) "
                            "is 1; Databricks elapsed datediff is 0."
                        ),
                        sfdb_code="SFDB005",
                        source="heuristic",
                    )
                )
            if unique and all("hash" in c.lower() for c in unique):
                explanations.append(
                    Explanation(
                        title="Hash column mismatch",
                        detail="Every compared hash-like column differs. Do not expect "
                        "Snowflake HASH() to equal Spark hash()/xxhash64.",
                        sfdb_code="SFDB029",
                        source="heuristic",
                    )
                )
        if "missing_in_target" in kinds or "missing_in_source" in kinds:
            explanations.append(
                Explanation(
                    title="Primary-key grain mismatch",
                    detail="Keys present on only one side. Check JOIN cardinality, QUALIFY / "
                    "ROW_NUMBER NULLS ordering, MERGE duplicates, and DISTINCT rewrites.",
                    sfdb_code="SFDB018",
                    source="heuristic",
                )
            )

    if counts and counts.failed:
        explanations.append(
            Explanation(
                title="Row-count mismatch",
                detail="Filters, joins, QUALIFY, or MERGE cardinality changed during the move. "
                "Use partition checksums to locate the skewed slice, then sampled key diffs.",
                source="heuristic",
            )
        )
    return explanations


def attach_explanations(
    results: list[ModelResult],
    *,
    sfdb_findings: list[dict[str, Any]] | None = None,
    models_dir: str | None = None,
) -> None:
    findings = parse_findings(sfdb_findings or [])
    for result in results:
        if result.status not in {"fail", "error"}:
            continue
        collected: list[Explanation] = []
        collected.extend(_shape_heuristics(result))

        sql_text, sql_path = (None, None)
        if models_dir:
            sql_text, sql_path = _load_model_sql(models_dir, result.name)
            if sql_text:
                for expl in _scan_sql(sql_text):
                    expl.filename = sql_path
                    collected.append(expl)

        for finding in findings:
            if not _filename_matches_model(finding.filename, result.name):
                continue
            collected.append(
                Explanation(
                    title=finding.message or finding.code,
                    detail=finding.explanation or finding.message,
                    sfdb_code=finding.code or None,
                    severity=finding.severity,
                    source="sfdb-lint",
                    filename=finding.filename + (f":{finding.line}" if finding.line else ""),
                    suggestion=finding.suggestion,
                )
            )

        # De-dupe by (sfdb_code, title)
        seen: set[tuple[str, str]] = set()
        unique: list[Explanation] = []
        for item in collected:
            key = (item.sfdb_code or "", item.title)
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        result.explanations = unique
