"""Terminal, Markdown, JSON, and HTML sign-off reports."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

from parity.models import CheckResult, ModelResult, RunReport

_STATUS_BADGE = {
    "pass": "PASS",
    "fail": "FAIL",
    "skip": "SKIP",
    "error": "ERROR",
}


def _mark(status: str) -> str:
    return {"pass": "ok", "fail": "X", "skip": "-", "error": "!"}.get(status, status)


def render_terminal(report: RunReport) -> str:
    lines: list[str] = []
    lines.append(
        f"parity  ·  {len(report.models)} models  ·  "
        f"{report.source_adapter} → {report.target_adapter}  ·  {report.status.upper()}"
    )
    lines.append("")
    for model in report.models:
        checks = {c.name: c for c in model.checks}
        schema = checks.get("schema")
        rows = checks.get("row_count")
        aggs = checks.get("aggregates")
        diffs = checks.get("row_diffs")
        bits = [
            f"schema {_mark(schema.status) if schema else '-'}",
            f"rows {rows.summary if rows else '-'}",
            f"aggs {_mark(aggs.status) if aggs else '-'}",
            f"diffs {_mark(diffs.status) if diffs else '-'}",
        ]
        lines.append(
            f"  {_STATUS_BADGE.get(model.status, model.status):<5}  {model.name:<22}  "
            + "  ".join(bits)
        )
        if model.error:
            lines.append(f"        ↳ {model.error}")
        for expl in model.explanations[:3]:
            code = f" ({expl.sfdb_code})" if expl.sfdb_code else ""
            lines.append(f"        ↳ {expl.title}{code}")
    lines.append("")
    lines.append(
        f"{report.passed} passed · {report.failed} failed · "
        f"{report.errors} errors · exit {report.exit_code}"
    )
    return "\n".join(lines) + "\n"


def _check_cell(model: ModelResult, name: str) -> str:
    check = model.check(name)
    if check is None:
        return "-"
    if check.status == "skip":
        return "skip"
    return "pass" if check.status == "pass" else "FAIL"


def _md_table_row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def render_markdown(report: RunReport) -> str:
    lines: list[str] = []
    badge = "PASS" if report.status == "pass" else "FAIL"
    lines.append(f"# Parity Sign-Off Report — **{badge}**")
    lines.append("")
    lines.append(f"- Generated: `{report.generated_at}`")
    lines.append(f"- Adapters: `{report.source_adapter}` → `{report.target_adapter}`")
    if report.config_path:
        lines.append(f"- Config: `{report.config_path}`")
    lines.append(
        f"- Models: **{len(report.models)}** compared · "
        f"**{report.passed}** passed · **{report.failed}** failed"
        + (f" · **{report.errors}** errors" if report.errors else "")
    )
    lines.append(f"- Duration: {report.duration_ms:.0f} ms")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(
        _md_table_row(
            ["Model", "Schema", "Row count", "Aggregates", "Partitions", "Row diffs", "Status"]
        )
    )
    lines.append(_md_table_row(["---"] * 7))
    for model in report.models:
        lines.append(
            _md_table_row(
                [
                    f"`{model.name}`",
                    _check_cell(model, "schema"),
                    _check_cell(model, "row_count"),
                    _check_cell(model, "aggregates"),
                    _check_cell(model, "partitions"),
                    _check_cell(model, "row_diffs"),
                    f"**{model.status.upper()}**",
                ]
            )
        )
    lines.append("")

    failures = [m for m in report.models if m.status in {"fail", "error"}]
    if failures:
        lines.append("## Failures")
        lines.append("")
        for model in failures:
            lines.append(f"### `{model.name}`")
            lines.append("")
            lines.append(f"`{model.source_table}` → `{model.target_table}`")
            lines.append("")
            if model.error:
                lines.append(f"**Error:** {model.error}")
                lines.append("")
            if model.explanations:
                lines.append("**Likely causes**")
                lines.append("")
                for expl in model.explanations:
                    code = f" `{expl.sfdb_code}`" if expl.sfdb_code else ""
                    origin = expl.source
                    lines.append(f"- **{expl.title}**{code} _{origin}_")
                    lines.append(f"  {expl.detail}")
                    if expl.suggestion:
                        lines.append(f"  Suggestion: {expl.suggestion}")
                    if expl.filename:
                        lines.append(f"  Source: `{expl.filename}`")
                lines.append("")
            for check in model.checks:
                if check.status not in {"fail", "error"}:
                    continue
                lines.append(f"#### {check.name}: {check.summary}")
                lines.append("")
                _render_check_details_md(lines, check)
            lines.append("")

    passing = [m for m in report.models if m.status == "pass"]
    if passing:
        lines.append("## Passed models")
        lines.append("")
        for model in passing:
            schema = model.check("schema")
            rows = model.check("row_count")
            note = []
            if schema:
                note.append(schema.summary)
            if rows:
                note.append(f"rows {rows.summary}")
            extra = f" — {'; '.join(note)}" if note else ""
            lines.append(f"- `{model.name}`{extra}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append(
        "Generated by [parity](https://github.com/Zu67/parity). "
        "Pair with [`sfdb-lint`](https://github.com/Zu67/snowflake-databricks-lint) "
        "to attach Snowflake→Databricks semantic-drift rules to each mismatch."
    )
    lines.append("")
    return "\n".join(lines)


def _render_check_details_md(lines: list[str], check: CheckResult) -> None:
    details = [d for d in check.details if d.get("kind") != "stats"]
    stats = next((d for d in check.details if d.get("kind") == "stats"), None)
    if stats:
        lines.append(
            f"Sampled={stats.get('sampled')} · "
            f"value mismatches={stats.get('value_mismatch')} · "
            f"missing in target={stats.get('missing_in_target')} · "
            f"missing in source={stats.get('missing_in_source')}"
        )
        lines.append("")
    if check.name == "schema":
        for item in details:
            kind = item.get("kind")
            if kind in {"missing_in_target", "extra_in_target"}:
                cols = ", ".join(f"`{c}`" for c in item.get("columns") or [])
                lines.append(f"- {kind.replace('_', ' ')}: {cols}")
            elif kind in {"type_mismatch", "type_compatible"}:
                lines.append(
                    f"- `{item.get('column')}`: `{item.get('source_type')}` vs "
                    f"`{item.get('target_type')}`"
                    + (f" — {item.get('note')}" if item.get("note") else "")
                )
        lines.append("")
        return
    if check.name == "row_count" and check.details:
        d0 = check.details[0]
        lines.append(
            f"- source `{d0.get('source')}` vs target `{d0.get('target')}` "
            f"(abs Δ {d0.get('abs_diff')})"
        )
        lines.append("")
        return
    if check.name == "aggregates":
        lines.append(_md_table_row(["Column", "Stat", "Source", "Target"]))
        lines.append(_md_table_row(["---", "---", "---", "---"]))
        for item in details[:40]:
            lines.append(
                _md_table_row(
                    [
                        f"`{item.get('column')}`",
                        str(item.get("stat")),
                        str(item.get("source")),
                        str(item.get("target")),
                    ]
                )
            )
        if len(details) > 40:
            lines.append(f"- … {len(details) - 40} more")
        lines.append("")
        return
    if check.name == "partitions":
        for item in details[:30]:
            part = item.get("partition")
            lines.append(f"- `{item.get('kind')}` {part} {item.get('issues') or ''}")
        lines.append("")
        return
    if check.name == "row_diffs":
        for item in details[:25]:
            kind = item.get("kind")
            pk = item.get("pk")
            if kind == "value_mismatch":
                cols = item.get("columns") or []
                shown = ", ".join(
                    f"`{c.get('column')}` {c.get('source')} → {c.get('target')}" for c in cols[:6]
                )
                lines.append(f"- pk `{pk}`: {shown}")
            else:
                lines.append(f"- {kind}: pk `{pk}`")
        if len(details) > 25:
            lines.append(f"- … {len(details) - 25} more sampled diffs")
        lines.append("")


def render_json(report: RunReport) -> str:
    return json.dumps(report.to_dict(), indent=2, default=_json_default) + "\n"


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def render_html(report: RunReport) -> str:
    rows = []
    for model in report.models:
        color = {"pass": "#0a7", "fail": "#c23", "error": "#c23", "skip": "#888"}.get(
            model.status, "#444"
        )
        causes = "".join(
            f"<li><strong>{_esc(e.title)}</strong>"
            + (f" <code>{_esc(e.sfdb_code)}</code>" if e.sfdb_code else "")
            + f" — {_esc(e.detail)}</li>"
            for e in model.explanations
        )
        rows.append(
            f"<tr><td><code>{_esc(model.name)}</code></td>"
            f"<td style='color:{color};font-weight:600'>{model.status.upper()}</td>"
            f"<td>{_esc(model.check('schema').summary if model.check('schema') else '')}</td>"
            f"<td>{_esc(model.check('row_count').summary if model.check('row_count') else '')}</td>"
            f"<td>{_esc(model.check('aggregates').summary if model.check('aggregates') else '')}</td>"
            f"<td><ul>{causes}</ul></td></tr>"
        )
    badge_bg = "#0a7" if report.status == "pass" else "#c23"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Parity sign-off — {report.status.upper()}</title>
<style>
 body {{ font-family: ui-sans-serif, system-ui, sans-serif; margin: 2rem; color: #222; }}
 h1 {{ display: flex; gap: 1rem; align-items: center; }}
 .badge {{ background: {badge_bg}; color: #fff; padding: .15rem .6rem; border-radius: 999px; font-size: .85rem; }}
 table {{ border-collapse: collapse; width: 100%; }}
 th, td {{ border-bottom: 1px solid #e5e5e5; text-align: left; padding: .5rem .6rem; vertical-align: top; }}
 th {{ background: #fafafa; }}
 code {{ font-size: .92em; }}
 ul {{ margin: 0; padding-left: 1.1rem; }}
 .meta {{ color: #555; }}
</style>
</head>
<body>
<h1>Parity sign-off <span class="badge">{report.status.upper()}</span></h1>
<p class="meta">{_esc(report.generated_at)} · {_esc(report.source_adapter)} → {_esc(report.target_adapter)}
 · {report.passed} passed / {report.failed} failed</p>
<table>
<thead><tr><th>Model</th><th>Status</th><th>Schema</th><th>Rows</th><th>Aggregates</th><th>Likely causes</th></tr></thead>
<tbody>
{"".join(rows)}
</tbody>
</table>
<p class="meta">Pair with <a href="https://github.com/Zu67/snowflake-databricks-lint">sfdb-lint</a>.
 Markdown source is the canonical sign-off artifact.</p>
</body></html>
"""


def _esc(text: Any) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def write_reports(
    report: RunReport,
    *,
    markdown: str | Path | None = None,
    json_path: str | Path | None = None,
    html: str | Path | None = None,
) -> list[Path]:
    written: list[Path] = []
    if markdown:
        path = Path(markdown)
        path.write_text(render_markdown(report), encoding="utf-8")
        written.append(path)
    if json_path:
        path = Path(json_path)
        path.write_text(render_json(report), encoding="utf-8")
        written.append(path)
    if html:
        path = Path(html)
        path.write_text(render_html(report), encoding="utf-8")
        written.append(path)
    return written


def print_terminal(report: RunReport, stream: TextIO) -> None:
    stream.write(render_terminal(report))
