from __future__ import annotations

from pathlib import Path

from parity.explain import attach_explanations, load_sfdb_findings
from parity.models import CheckResult, ModelResult


def _failing(
    name: str, *, aggs: list[dict] | None = None, diffs: list[dict] | None = None
) -> ModelResult:
    result = ModelResult(name=name, source_table=name, target_table=name, status="fail")
    if aggs is not None:
        result.checks.append(CheckResult("aggregates", "fail", "diffs", aggs))
    if diffs is not None:
        result.checks.append(CheckResult("row_diffs", "fail", "diffs", diffs))
    return result


def test_datediff_heuristic_from_row_diffs() -> None:
    result = _failing(
        "fct_sessions",
        diffs=[
            {
                "kind": "value_mismatch",
                "pk": {"session_id": 2},
                "columns": [{"column": "session_days", "source": "1", "target": "0"}],
            }
        ],
    )
    attach_explanations([result])
    codes = {e.sfdb_code for e in result.explanations}
    assert "SFDB005" in codes


def test_null_rate_heuristic() -> None:
    result = _failing(
        "stg_events",
        aggs=[
            {
                "column": "user_id",
                "stat": "null_rate",
                "source": 0.0,
                "target": 0.3,
                "type": "integer",
            }
        ],
    )
    attach_explanations([result])
    titles = [e.title for e in result.explanations]
    assert any("Null-rate" in t for t in titles)


def test_sfdb_lint_json_correlation(tmp_path: Path) -> None:
    payload = [
        {
            "code": "SFDB005",
            "severity": "warning",
            "message": "DATEDIFF calendar vs elapsed",
            "filename": "models/marts/fct_sessions.sql",
            "line": 4,
            "explanation": "boundary rows",
            "suggestion": "date_trunc",
            "fix": None,
        },
        {
            "code": "SFDB029",
            "severity": "warning",
            "message": "HASH",
            "filename": "models/other.sql",
            "line": 1,
            "explanation": "nope",
        },
    ]
    path = tmp_path / "findings.json"
    path.write_text(__import__("json").dumps(payload), encoding="utf-8")
    findings = load_sfdb_findings(path)
    result = _failing("fct_sessions", diffs=[{"kind": "value_mismatch", "pk": {}, "columns": []}])
    attach_explanations([result], sfdb_findings=findings)
    sfdb = [e for e in result.explanations if e.source == "sfdb-lint"]
    assert len(sfdb) == 1
    assert sfdb[0].sfdb_code == "SFDB005"


def test_models_dir_sql_scan(tmp_path: Path) -> None:
    models = tmp_path / "models"
    models.mkdir()
    (models / "fct_sessions.sql").write_text(
        "select datediff(day, start_ts, end_ts) as session_days from s",
        encoding="utf-8",
    )
    result = _failing("fct_sessions", diffs=[{"kind": "value_mismatch", "pk": {}, "columns": []}])
    attach_explanations([result], models_dir=str(models))
    assert any(e.source == "sql-scan" and e.sfdb_code == "SFDB005" for e in result.explanations)


def test_passing_models_get_no_explanations() -> None:
    result = ModelResult(name="ok", source_table="ok", target_table="ok", status="pass")
    attach_explanations([result])
    assert result.explanations == []
