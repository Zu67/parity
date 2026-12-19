from __future__ import annotations

from pathlib import Path

from parity.cli import main
from parity.demo import run_demo


def test_demo_fails_with_explained_mismatches(tmp_path: Path) -> None:
    report, paths = run_demo(tmp_path / "demo")
    assert report.exit_code == 1
    by_name = {m.name: m for m in report.models}
    assert by_name["dim_customers"].status == "pass"
    assert by_name["fct_orders"].status == "pass"
    assert by_name["dim_products"].status == "pass"
    assert by_name["fct_sessions"].status == "fail"
    assert by_name["stg_events"].status == "fail"
    session_codes = {e.sfdb_code for e in by_name["fct_sessions"].explanations}
    assert "SFDB005" in session_codes
    events = by_name["stg_events"]
    schema = events.check("schema")
    assert schema and schema.status == "fail"
    md = paths["markdown"].read_text(encoding="utf-8")
    assert "fct_sessions" in md
    assert "SFDB005" in md
    assert paths["json"].is_file()
    assert paths["html"].is_file()


def test_cli_demo(tmp_path: Path) -> None:
    out = tmp_path / "parity-demo"
    code = main(["demo", "--output-dir", str(out)])
    assert code == 1
    assert (out / "parity-report.md").is_file()
    assert (out / "parity.yaml").is_file()
    assert (out / "models" / "fct_sessions.sql").is_file()
