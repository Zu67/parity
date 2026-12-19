# parity

**Model-scale dbt migration reconciliation.** Prove hundreds of migrated dbt models match between source and target warehouses (Snowflake → Databricks, or a local DuckDB pair), and explain every mismatch.

`parity` emits a Markdown/HTML/JSON sign-off report, a CI exit code, and — when you pass SQL or [`sfdb-lint`](https://github.com/Zu67/snowflake-databricks-lint) findings — the likely Snowflake→Databricks *semantic* cause (`HASH`, `DATEDIFF` boundaries, `NULLS FIRST/LAST`, `TRY_CAST` / decimal rounding, timezones).

```text
pip install -e .
parity demo          # 10 seconds, no warehouse credentials
```

## Why this exists

Linting SQL (`sfdb-lint`) catches the *code* that will silently change meaning. It cannot prove the *tables* match after you run dbt on Databricks.

`parity` is the sign-off step:

1. Map source→target models (`parity.yaml`, or generate it from `manifest.json`).
2. Compare schema, row counts, per-column aggregates / null rates, partition checksums, and sampled primary-key row diffs.
3. Fail CI on mismatches (`exit 1`) and paste the Markdown report into the migration PR.

## Quickstart

```bash
# Python 3.11+
pip install -e ".[dev]"          # DuckDB is a core dependency
parity demo --output-dir parity-demo
```

The demo builds five realistic dbt-shaped tables in DuckDB:

| Model | Result | What it shows |
| --- | --- | --- |
| `dim_customers` | PASS | Exact match |
| `fct_orders` | PASS | Float noise inside `float_epsilon` |
| `dim_products` | PASS | Timestamp precision (µs vs ms) |
| `fct_sessions` | FAIL | `DATEDIFF` day-boundary + `ROUND` (SFDB005 / SFDB019) |
| `stg_events` | FAIL | Missing column + null-rate drift (`TRY_CAST`) |

It writes `parity-demo/parity-report.md` (paste into a PR), `.json`, and `.html`. **Exit code 1 is expected** — the demo is a failing sign-off.

### Snowflake → Databricks

```bash
pip install -e ".[snowflake,databricks]"   # or 'parity[all]' from PyPI later

parity init --manifest target/manifest.json \
  --source-adapter snowflake --target-adapter databricks \
  --source-database ANALYTICS --target-catalog main \
  --output parity.yaml

# edit primary keys / exclude_columns, then:
sfdb-lint models --format json -o sfdb-lint.json
parity run --config parity.yaml \
  --markdown parity-report.md --json parity-report.json \
  --sfdb-lint-json sfdb-lint.json \
  --models-dir models
```

Local DuckDB pairs need no extras:

```yaml
source: {adapter: duckdb, path: source.duckdb, schema: src}
target: {adapter: duckdb, path: target.duckdb, schema: tgt}
```

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Every mapped model passed |
| `1` | One or more mismatches (the report explains them) |
| `2` | Config / adapter error (missing YAML, extra not installed, query failed) |

## What `parity run` checks

For each model:

1. **Schema diff** — missing/extra columns; dialect-aware type compatibility (`NUMBER(38,0)` ≈ `BIGINT` / `DECIMAL(38,0)`, `VARCHAR` ≈ `STRING`, `TIMESTAMP_NTZ` ≈ `TIMESTAMP`). Incompatible types fail; compatible dialect mappings are noted.
2. **Row count** — exact, or within `row_count_tolerance` / `row_count_tolerance_pct`.
3. **Per-column aggregates & null rates** — `MIN`, `MAX`, `SUM`/`AVG` (numeric, with tolerance), `COUNT(DISTINCT)`, null rate. Empty strings can be treated as NULL.
4. **Partition checksums** — `GROUP BY partition_by` counts and numeric sums, so a 500-model warehouse can isolate a bad slice.
5. **Sampled key-hash diffs** — deterministic PK sample (full scan below `max_full_scan_rows`) that pinpoints the exact keys and columns that differ.

## Sample Markdown sign-off (excerpt)

```markdown
# Parity Sign-Off Report — **FAIL**

- Adapters: `duckdb` → `duckdb`
- Models: **5** compared · **3** passed · **2** failed

## Summary

| Model | Schema | Row count | Aggregates | Partitions | Row diffs | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `dim_customers` | pass | pass | pass | skip | pass | **PASS** |
| `fct_sessions`  | pass | pass | FAIL | FAIL | FAIL | **FAIL** |
| `stg_events`    | FAIL | pass | FAIL | skip | FAIL | **FAIL** |

### `fct_sessions`

**Likely causes**

- **DATEDIFF calendar-part vs elapsed-unit semantics** `SFDB005` _sfdb-lint_
  Snowflake DATEDIFF(day, 23:00, 01:00) is 1; Databricks elapsed datediff is 0.
- **Numeric aggregate mismatch (rounding / scale)** `SFDB019` _heuristic_
```

## `parity.yaml` reference

```yaml
version: 1

source:
  adapter: snowflake          # duckdb | snowflake | databricks
  account: ${SNOWFLAKE_ACCOUNT}
  user: ${SNOWFLAKE_USER}
  warehouse: ${SNOWFLAKE_WAREHOUSE}
  database: ANALYTICS
  schema: MARTS

target:
  adapter: databricks
  server_hostname: ${DATABRICKS_SERVER_HOSTNAME}
  http_path: ${DATABRICKS_HTTP_PATH}
  access_token: ${DATABRICKS_TOKEN}
  catalog: main
  schema: marts

defaults:
  sample_size: 100
  max_full_scan_rows: 10000
  row_count_tolerance: 0
  row_count_tolerance_pct: 0.0
  exclude_columns: [_loaded_at]
  tolerances:
    numeric_abs: 0.0            # alias: numeric_scale
    numeric_rel: 0.0
    float_epsilon: 1.0e-9
    timestamp_precision: microseconds   # nanoseconds|microseconds|milliseconds|seconds
    timestamp_timezone: normalize       # exact|normalize|ignore
    null_empty_string: true

models:
  - name: fct_orders
    source: ANALYTICS.MARTS.FCT_ORDERS
    target: main.marts.fct_orders
    primary_key: [order_id]
    partition_by: [order_date]
    exclude_columns: [_loaded_at]
    tolerances: { numeric_abs: 0.01 }
```

`${ENV_VAR}` is expanded when the config is loaded.

`parity init --manifest target/manifest.json` walks dbt `models` / `seeds` / `snapshots`, copies `config.unique_key` into `primary_key`, and writes a commented starter YAML so a 500-model project is not hand-typed.

## Pairing with `sfdb-lint`

[`sfdb-lint`](https://github.com/Zu67/snowflake-databricks-lint) is the static half of a Snowflake→Databricks move. `parity` is the data half.

```bash
sfdb-lint models --format json -o sfdb-lint.json
parity run --sfdb-lint-json sfdb-lint.json --models-dir models
```

Findings are joined to mismatched models by SQL filename / model name (`models/fct_sessions.sql` → `fct_sessions`). Built-in heuristics still fire when you only have the warehouse diffs: overnight `*_days` columns → `SFDB005`, hour-sized timestamp MIN/MAX → `SFDB006`/`SFDB025`, hash-like columns → `SFDB029`, null-rate jumps → `TRY_CAST` / empty-string.

## Adapters

| Adapter | Install | Notes |
| --- | --- | --- |
| DuckDB | core | Local files or tests. Zero credentials. Shared connection when source and target are the same file. |
| Snowflake | `pip install 'parity[snowflake]'` | `snowflake-connector-python`. Password from `SNOWFLAKE_PASSWORD` / `PARITY_SNOWFLAKE_PASSWORD`. Identifiers are double-quoted. |
| Databricks | `pip install 'parity[databricks]'` | `databricks-sql-connector`. Token from `DATABRICKS_TOKEN`. Identifiers are backtick-quoted. |

Missing extras raise a clear `AdapterNotInstalledError` (CLI exit `2`).

## Development

```bash
pip install -e ".[dev]"
ruff check src tests && ruff format src tests
pytest
parity demo --output-dir /tmp/parity-demo
```

CI (`.github/workflows/ci.yml`) runs Ruff + pytest on Python 3.11, 3.12, and 3.13.

## License

MIT
