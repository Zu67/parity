"""Command-line interface: ``parity init``, ``parity run``, ``parity demo``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from parity import __version__
from parity.errors import ParityError
from parity.explain import load_sfdb_findings
from parity.reports import print_terminal, write_reports

EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_ERROR = 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parity",
        description=(
            "Reconcile dbt models between source and target warehouses and explain every mismatch."
        ),
    )
    parser.add_argument("--version", action="version", version=f"parity {__version__}")
    sub = parser.add_subparsers(dest="command")

    init = sub.add_parser("init", help="Generate parity.yaml from a dbt manifest.json")
    init.add_argument(
        "--manifest",
        required=True,
        help="Path to dbt target/manifest.json",
    )
    init.add_argument("--output", "-o", default="parity.yaml", help="Write YAML here")
    init.add_argument("--source-adapter", default="snowflake")
    init.add_argument("--target-adapter", default="databricks")
    init.add_argument("--source-database")
    init.add_argument("--source-schema")
    init.add_argument("--target-database")
    init.add_argument("--target-schema")
    init.add_argument("--target-catalog")

    run_p = sub.add_parser("run", help="Run reconciliation from parity.yaml")
    run_p.add_argument("--config", "-c", default="parity.yaml")
    run_p.add_argument("--markdown", help="Write a Markdown sign-off report")
    run_p.add_argument("--json", dest="json_path", help="Write a JSON report")
    run_p.add_argument("--html", help="Write an HTML report")
    run_p.add_argument(
        "--sfdb-lint-json",
        help="sfdb-lint --format json findings to correlate with mismatches",
    )
    run_p.add_argument(
        "--models-dir",
        help="Directory of SQL models to scan for Snowflake→Databricks drift patterns",
    )

    demo = sub.add_parser(
        "demo",
        help="Synthetic DuckDB demo (3 passing models, 2 explained mismatches)",
    )
    demo.add_argument("--output-dir", default="parity-demo")

    return parser


def _cmd_init(args: argparse.Namespace) -> int:
    from parity.manifest import init_from_manifest

    text = init_from_manifest(
        args.manifest,
        source_adapter=args.source_adapter,
        target_adapter=args.target_adapter,
        source_database=args.source_database,
        source_schema=args.source_schema,
        target_database=args.target_database,
        target_schema=args.target_schema,
        target_catalog=args.target_catalog,
    )
    out = Path(args.output)
    out.write_text(text, encoding="utf-8")
    n_models = text.count("\n  - name:")
    sys.stdout.write(f"wrote {out} ({n_models} models)\n")
    return EXIT_OK


def _cmd_run(args: argparse.Namespace) -> int:
    from parity.config import load_config
    from parity.engine import run

    config = load_config(args.config)
    findings = None
    if args.sfdb_lint_json:
        findings = load_sfdb_findings(args.sfdb_lint_json)
    report = run(
        config,
        sfdb_findings=findings,
        models_dir=args.models_dir,
    )
    print_terminal(report, sys.stdout)
    written = write_reports(
        report,
        markdown=args.markdown,
        json_path=args.json_path,
        html=args.html,
    )
    if written:
        sys.stdout.write("wrote " + "  ".join(str(p) for p in written) + "\n")
    return report.exit_code


def _cmd_demo(args: argparse.Namespace) -> int:
    from parity.demo import run_demo

    report, paths = run_demo(args.output_dir)
    print_terminal(report, sys.stdout)
    sys.stdout.write(
        "wrote " + "  ".join(str(paths[k]) for k in ("markdown", "json", "html", "yaml")) + "\n"
    )
    sys.stdout.write(
        "This demo is supposed to FAIL (fct_sessions DATEDIFF/rounding, "
        "stg_events missing column + null-rate).\n"
    )
    return report.exit_code


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not args.command:
        parser.print_help()
        return EXIT_ERROR
    try:
        if args.command == "init":
            return _cmd_init(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "demo":
            return _cmd_demo(args)
        parser.print_help()
        return EXIT_ERROR
    except ParityError as exc:
        sys.stderr.write(f"parity: {exc}\n")
        return EXIT_ERROR
    except FileNotFoundError as exc:
        sys.stderr.write(f"parity: {exc}\n")
        return EXIT_ERROR
    except Exception as exc:
        sys.stderr.write(f"parity: {type(exc).__name__}: {exc}\n")
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
