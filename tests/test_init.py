from __future__ import annotations

import json
from pathlib import Path

from parity.cli import main
from parity.manifest import init_from_manifest, models_from_manifest


def _manifest() -> dict:
    return {
        "metadata": {"project_name": "jaffle"},
        "nodes": {
            "model.jaffle.customers": {
                "resource_type": "model",
                "name": "customers",
                "alias": "customers",
                "schema": "analytics",
                "database": "prod",
                "columns": {
                    "customer_id": {"name": "customer_id"},
                    "email": {"name": "email"},
                },
                "config": {"materialized": "table", "unique_key": "customer_id"},
            },
            "model.jaffle.orders": {
                "resource_type": "model",
                "name": "orders",
                "alias": "orders",
                "schema": "analytics",
                "database": "prod",
                "config": {"unique_key": ["order_id", "line_id"]},
            },
            "seed.jaffle.raw_payments": {
                "resource_type": "seed",
                "name": "raw_payments",
                "alias": "raw_payments",
                "schema": "seed",
                "database": "prod",
            },
            "test.jaffle.not_null_customers_id": {
                "resource_type": "test",
                "name": "not_null_customers_id",
            },
        },
    }


def test_models_from_manifest_skips_tests() -> None:
    mappings = models_from_manifest(_manifest())
    names = [m.name for m in mappings]
    assert names == ["customers", "orders", "raw_payments"]
    customers = next(m for m in mappings if m.name == "customers")
    assert customers.primary_key == ["customer_id"]
    orders = next(m for m in mappings if m.name == "orders")
    assert orders.primary_key == ["order_id", "line_id"]
    assert "prod.analytics.customers" in customers.source


def test_init_yaml_text(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(_manifest()), encoding="utf-8")
    text = init_from_manifest(
        path,
        source_adapter="snowflake",
        target_adapter="databricks",
        source_database="ANALYTICS_SF",
        target_catalog="main",
    )
    assert "adapter: snowflake" in text
    assert "adapter: databricks" in text
    assert "customer_id" in text
    assert "DATABRICKS_TOKEN" in text
    assert "raw_payments" in text


def test_cli_init(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(_manifest()), encoding="utf-8")
    out = tmp_path / "parity.yaml"
    code = main(["init", "--manifest", str(manifest), "--output", str(out)])
    assert code == 0
    text = out.read_text(encoding="utf-8")
    assert "models:" in text
    assert text.count("  - name:") == 3
