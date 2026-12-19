from __future__ import annotations

import json
from pathlib import Path

from parity.models import CheckResult, Explanation, ModelResult, RunReport
from parity.reports import render_html, render_json, render_markdown, render_terminal, write_reports


def _report() -> RunReport:
    failed = ModelResult(
        name="fct_sessions",
        source_table="src.fct_sessions",
        target_table="tgt.fct_sessions",
        status="fail",
        checks=[
            CheckResult("schema", "pass", "7 columns match"),
            CheckResult(
                "row_count", "pass", "5 vs 5 (Δ 0)", [{"source": 5, "target": 5, "abs_diff": 0}]
            ),
            CheckResult(
                "aggregates",
                "fail",
                "2 aggregate diffs on 1 columns",
                [
                    {
                        "column": "session_days",
                        "stat": "sum",
                        "source": 3,
                        "target": 0,
                        "type": "integer",
                    }
                ],
            ),
            CheckResult(
                "row_diffs",
                "fail",
                "3 value diffs",
                [
                    {"kind": "stats", "sampled": False, "value_mismatch": 3},
                    {
                        "kind": "value_mismatch",
                        "pk": {"session_id": 2},
                        "columns": [{"column": "session_days", "source": "1", "target": "0"}],
                    },
                ],
            ),
        ],
        explanations=[
            Explanation(
                title="DATEDIFF calendar-part vs elapsed-unit semantics",
                detail="overnight rows",
                sfdb_code="SFDB005",
                source="sfdb-lint",
            )
        ],
    )
    passed = ModelResult(
        name="dim_customers",
        source_table="src.dim_customers",
        target_table="tgt.dim_customers",
        status="pass",
        checks=[
            CheckResult("schema", "pass", "5 columns match"),
            CheckResult("row_count", "pass", "5 vs 5 (Δ 0)"),
        ],
    )
    return RunReport(
        status="fail",
        generated_at="2026-12-19T00:00:00Z",
        source_adapter="duckdb",
        target_adapter="duckdb",
        models=[passed, failed],
        passed=1,
        failed=1,
        skipped=0,
        errors=0,
        duration_ms=12.0,
    )


def test_markdown_signoff_contains_causes() -> None:
    md = render_markdown(_report())
    assert "# Parity Sign-Off Report" in md
    assert "FAIL" in md
    assert "SFDB005" in md
    assert "fct_sessions" in md
    assert "dim_customers" in md
    assert "Likely causes" in md


def test_json_roundtrip() -> None:
    payload = json.loads(render_json(_report()))
    assert payload["status"] == "fail"
    assert payload["failed"] == 1
    assert payload["models"][1]["explanations"][0]["sfdb_code"] == "SFDB005"


def test_html_and_terminal() -> None:
    html = render_html(_report())
    assert "<table>" in html
    assert "fct_sessions" in html
    term = render_terminal(_report())
    assert "FAIL" in term
    assert "fct_sessions" in term


def test_write_reports(tmp_path: Path) -> None:
    report = _report()
    written = write_reports(
        report,
        markdown=tmp_path / "r.md",
        json_path=tmp_path / "r.json",
        html=tmp_path / "r.html",
    )
    assert len(written) == 3
    assert (tmp_path / "r.md").read_text(encoding="utf-8").startswith("# Parity")


def test_exit_codes() -> None:
    report = _report()
    assert report.exit_code == 1
    report.status = "pass"
    report.failed = 0
    assert report.exit_code == 0
    report.status = "error"
    report.errors = 1
    assert report.exit_code == 2
