"""One-command local demo: synthetic DuckDB source/target + sign-off report."""

from __future__ import annotations

import json
from pathlib import Path

from parity.adapters.duckdb import DuckDBAdapter
from parity.config import WarehouseConfig, load_config
from parity.engine import run
from parity.explain import load_sfdb_findings
from parity.models import RunReport
from parity.reports import write_reports

DEMO_MODELS_SQL = {
    "dim_customers": """\
-- Exact match. Grain: customer_id
select customer_id, name, email, region, created_at
from {{ ref('stg_customers') }}
""",
    "fct_orders": """\
-- Amounts match within float epsilon.
select order_id, customer_id, amount, ordered_at
from {{ ref('stg_orders') }}
""",
    "dim_products": """\
-- Timestamp precision within milliseconds.
select product_id, sku, updated_at
from {{ ref('stg_products') }}
""",
    "fct_sessions": """\
-- Intentional semantic drift: Snowflake DATEDIFF vs Databricks elapsed datediff,
-- plus ROUND on revenue.
select
  session_id,
  user_id,
  start_ts,
  end_ts,
  datediff(day, start_ts, end_ts) as session_days,
  round(revenue, 2) as revenue,
  region
from {{ ref('stg_sessions') }}
""",
    "stg_events": """\
-- Target dropped event_source; TRY_CAST of bad user ids → null-rate drift.
select
  event_id,
  try_cast(user_id as number) as user_id,
  event_type,
  event_source
from {{ source('raw', 'events') }}
""",
}


def _write_yaml(db_path: Path) -> str:
    return f"""\
version: 1

source:
  adapter: duckdb
  path: {db_path}
  schema: src

target:
  adapter: duckdb
  path: {db_path}
  schema: tgt

defaults:
  sample_size: 50
  max_full_scan_rows: 10000
  row_count_tolerance: 0
  tolerances:
    numeric_abs: 0.0
    numeric_rel: 0.0
    float_epsilon: 1.0e-6
    timestamp_precision: milliseconds
    timestamp_timezone: normalize
    null_empty_string: true

models:
  - name: dim_customers
    source: dim_customers
    target: dim_customers
    primary_key: [customer_id]
  - name: fct_orders
    source: fct_orders
    target: fct_orders
    primary_key: [order_id]
    tolerances:
      float_epsilon: 1.0e-6
  - name: dim_products
    source: dim_products
    target: dim_products
    primary_key: [product_id]
  - name: fct_sessions
    source: fct_sessions
    target: fct_sessions
    primary_key: [session_id]
    partition_by: [region]
  - name: stg_events
    source: stg_events
    target: stg_events
    primary_key: [event_id]
"""


def _sfdb_findings() -> list[dict[str, object]]:
    return [
        {
            "code": "SFDB005",
            "severity": "warning",
            "message": (
                "Snowflake DATEDIFF subtracts calendar parts; "
                "Databricks 3-arg datediff counts elapsed units"
            ),
            "filename": "models/fct_sessions.sql",
            "line": 8,
            "col": 3,
            "end_line": 8,
            "end_col": 40,
            "explanation": (
                "Snowflake DATEDIFF(day, '2024-01-01 23:00', '2024-01-02 01:00') is 1 "
                "because the DATE part changed. Databricks elapsed datediff is 0 (2 hours)."
            ),
            "suggestion": (
                "Use datediff(DAY, date_trunc('DAY', start), date_trunc('DAY', end)) "
                "or verify overnight keys."
            ),
            "fix": None,
        },
        {
            "code": "SFDB019",
            "severity": "warning",
            "message": "Snowflake `/` on NUMBER is exact decimal; Spark `/` is DOUBLE",
            "filename": "models/fct_sessions.sql",
            "line": 9,
            "col": 3,
            "end_line": 9,
            "end_col": 28,
            "explanation": "ROUND(revenue, 2) plus DOUBLE arithmetic drifts SUM/AVG.",
            "suggestion": "CAST to DECIMAL(38, 12) before rounding.",
            "fix": None,
        },
        {
            "code": "SFDB019",
            "severity": "warning",
            "message": "TRY_CAST failed values become NULL — null-rate drift",
            "filename": "models/stg_events.sql",
            "line": 5,
            "col": 3,
            "end_line": 5,
            "end_col": 36,
            "explanation": (
                "Target TRY_CAST of malformed user_id values yields NULL; source kept the ids."
            ),
            "suggestion": "Filter invalid ids or preserve original VARCHAR.",
            "fix": None,
        },
    ]


def seed_demo(connection) -> None:
    """Create the five demo models on an existing DuckDB connection."""
    connection.execute("CREATE SCHEMA IF NOT EXISTS src")
    connection.execute("CREATE SCHEMA IF NOT EXISTS tgt")

    connection.execute(
        """
        CREATE OR REPLACE TABLE src.dim_customers AS
        SELECT * FROM (VALUES
          (1, 'Alice', 'alice@example.com', 'west', TIMESTAMP '2024-01-01 00:00:00'),
          (2, 'Bob',   'bob@example.com',   'east', TIMESTAMP '2024-01-02 00:00:00'),
          (3, 'Cara',  'cara@example.com',  'west', TIMESTAMP '2024-01-03 00:00:00'),
          (4, 'Dee',   'dee@example.com',   'east', TIMESTAMP '2024-01-04 00:00:00'),
          (5, 'Ed',    'ed@example.com',    'west', TIMESTAMP '2024-01-05 00:00:00')
        ) AS t(customer_id, name, email, region, created_at)
        """
    )
    connection.execute(
        "CREATE OR REPLACE TABLE tgt.dim_customers AS SELECT * FROM src.dim_customers"
    )

    connection.execute(
        """
        CREATE OR REPLACE TABLE src.fct_orders AS
        SELECT * FROM (VALUES
          (10, 1, 10.00::DOUBLE, TIMESTAMP '2024-02-01 12:00:00'),
          (11, 1, 20.50::DOUBLE, TIMESTAMP '2024-02-02 12:00:00'),
          (12, 2, 30.25::DOUBLE, TIMESTAMP '2024-02-03 12:00:00'),
          (13, 3, 40.00::DOUBLE, TIMESTAMP '2024-02-04 12:00:00'),
          (14, 4, 55.55::DOUBLE, TIMESTAMP '2024-02-05 12:00:00')
        ) AS t(order_id, customer_id, amount, ordered_at)
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TABLE tgt.fct_orders AS
        SELECT order_id, customer_id,
               CASE WHEN order_id = 10 THEN amount + 1e-9 ELSE amount END AS amount,
               ordered_at
        FROM src.fct_orders
        """
    )

    connection.execute(
        """
        CREATE OR REPLACE TABLE src.dim_products AS
        SELECT * FROM (VALUES
          (1, 'SKU-A', TIMESTAMP '2024-06-15 12:00:00.123456'),
          (2, 'SKU-B', TIMESTAMP '2024-06-16 08:30:00.123456'),
          (3, 'SKU-C', TIMESTAMP '2024-06-17 18:45:00.500000')
        ) AS t(product_id, sku, updated_at)
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TABLE tgt.dim_products AS
        SELECT product_id, sku,
               date_trunc('milliseconds', updated_at) AS updated_at
        FROM src.dim_products
        """
    )

    # Overnight sessions: calendar DATEDIFF(day)=1 vs elapsed=0; revenue rounded.
    connection.execute(
        """
        CREATE OR REPLACE TABLE src.fct_sessions AS
        SELECT * FROM (VALUES
          (1, 1, TIMESTAMP '2024-01-01 10:00:00', TIMESTAMP '2024-01-01 11:00:00', 0, 10.00, 'west'),
          (2, 1, TIMESTAMP '2024-01-01 23:00:00', TIMESTAMP '2024-01-02 01:00:00', 1, 10.126, 'west'),
          (3, 2, TIMESTAMP '2024-01-02 23:30:00', TIMESTAMP '2024-01-03 00:15:00', 1, 20.555, 'east'),
          (4, 2, TIMESTAMP '2024-01-03 08:00:00', TIMESTAMP '2024-01-03 09:00:00', 0, 5.00,  'east'),
          (5, 3, TIMESTAMP '2024-01-31 23:00:00', TIMESTAMP '2024-02-01 00:30:00', 1, 99.999,'west')
        ) AS t(session_id, user_id, start_ts, end_ts, session_days, revenue, region)
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TABLE tgt.fct_sessions AS
        SELECT
          session_id,
          user_id,
          start_ts,
          end_ts,
          CASE WHEN session_id IN (2, 3, 5) THEN 0 ELSE session_days END AS session_days,
          round(revenue, 2) AS revenue,
          region
        FROM src.fct_sessions
        """
    )

    connection.execute(
        """
        CREATE OR REPLACE TABLE src.stg_events AS
        SELECT * FROM (VALUES
          (1, 1,    'click', 'web'),
          (2, 1,    'view',  'web'),
          (3, 2,    'click', 'ios'),
          (4, 2,    'buy',   'ios'),
          (5, 3,    'click', 'web'),
          (6, 3,    'view',  'web'),
          (7, 4,    'click', 'android'),
          (8, 5,    'view',  'web'),
          (9, 5,    'buy',   'web'),
          (10, 1,   'click', 'web')
        ) AS t(event_id, user_id, event_type, event_source)
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TABLE tgt.stg_events AS
        SELECT
          event_id,
          CASE WHEN event_id IN (3, 4, 7) THEN NULL ELSE user_id END AS user_id,
          event_type
        FROM src.stg_events
        """
    )


def build_demo_files(output_dir: str | Path) -> dict[str, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    db_path = (root / "parity_demo.duckdb").resolve()
    from parity.adapters.duckdb import reset_connections

    reset_connections()
    if db_path.exists():
        db_path.unlink()
    wal = Path(str(db_path) + ".wal")
    if wal.exists():
        wal.unlink()

    yaml_path = root / "parity.yaml"
    yaml_path.write_text(_write_yaml(db_path), encoding="utf-8")

    models_dir = root / "models"
    models_dir.mkdir(exist_ok=True)
    for name, sql in DEMO_MODELS_SQL.items():
        (models_dir / f"{name}.sql").write_text(sql, encoding="utf-8")

    findings_path = root / "sfdb-lint.json"
    findings_path.write_text(json.dumps(_sfdb_findings(), indent=2) + "\n", encoding="utf-8")

    cfg = WarehouseConfig(adapter="duckdb", path=str(db_path), schema="src")
    adapter = DuckDBAdapter(cfg)
    try:
        seed_demo(adapter._con)
    finally:
        adapter.close()

    return {
        "root": root,
        "db": db_path,
        "yaml": yaml_path,
        "models": models_dir,
        "findings": findings_path,
        "markdown": root / "parity-report.md",
        "json": root / "parity-report.json",
        "html": root / "parity-report.html",
    }


def run_demo(output_dir: str | Path = "parity-demo") -> tuple[RunReport, dict[str, Path]]:
    paths = build_demo_files(output_dir)
    config = load_config(paths["yaml"])
    findings = load_sfdb_findings(paths["findings"])
    report = run(
        config,
        sfdb_findings=findings,
        models_dir=str(paths["models"]),
    )
    write_reports(
        report,
        markdown=paths["markdown"],
        json_path=paths["json"],
        html=paths["html"],
    )
    return report, paths
