from __future__ import annotations

from pathlib import Path

from parity.cli import main
from parity.config import ConfigError, config_from_dict
from parity.errors import AdapterNotInstalledError


def test_help_without_command() -> None:
    assert main([]) == 2


def test_run_missing_config(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["run", "--config", "nope.yaml"]) == 2


def test_run_with_mismatch_exit_1(adapters, tmp_path: Path) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'b')) t(id, name)")
    tgt.execute("CREATE TABLE tgt.t AS SELECT * FROM (VALUES (1, 'a'), (2, 'Z')) t(id, name)")
    yaml = tmp_path / "parity.yaml"
    yaml.write_text(
        f"""
version: 1
source:
  adapter: duckdb
  path: {path}
  schema: src
target:
  adapter: duckdb
  path: {path}
  schema: tgt
models:
  - name: t
    source: t
    target: t
    primary_key: [id]
""",
        encoding="utf-8",
    )
    md = tmp_path / "out.md"
    js = tmp_path / "out.json"
    code = main(["run", "--config", str(yaml), "--markdown", str(md), "--json", str(js)])
    assert code == 1
    assert "FAIL" in md.read_text(encoding="utf-8")
    assert '"status": "fail"' in js.read_text(encoding="utf-8")


def test_run_pass_exit_0(adapters, tmp_path: Path) -> None:
    src, tgt, path = adapters
    src.execute("CREATE TABLE src.t AS SELECT 1 AS id, 'a' AS name")
    tgt.execute("CREATE TABLE tgt.t AS SELECT 1 AS id, 'a' AS name")
    yaml = tmp_path / "parity.yaml"
    yaml.write_text(
        f"""
source:
  adapter: duckdb
  path: {path}
  schema: src
target:
  adapter: duckdb
  path: {path}
  schema: tgt
models:
  - name: t
    source: t
    target: t
    primary_key: [id]
""",
        encoding="utf-8",
    )
    assert main(["run", "--config", str(yaml)]) == 0


def test_invalid_yaml_exit_2(tmp_path: Path) -> None:
    p = tmp_path / "bad.yaml"
    p.write_text("source: []\n", encoding="utf-8")
    assert main(["run", "--config", str(p)]) == 2


def test_config_requires_models() -> None:
    try:
        config_from_dict(
            {
                "source": {"adapter": "duckdb", "path": "a.duckdb"},
                "target": {"adapter": "duckdb", "path": "b.duckdb"},
            }
        )
    except ConfigError:
        return
    raise AssertionError("expected ConfigError")


def test_snowflake_missing_extra() -> None:
    try:
        import snowflake.connector  # noqa: F401

        return
    except ImportError:
        pass
    from parity.adapters.snowflake import SnowflakeAdapter
    from parity.config import WarehouseConfig

    try:
        SnowflakeAdapter(WarehouseConfig(adapter="snowflake", account="x", user="y"))
    except AdapterNotInstalledError as exc:
        assert "parity[snowflake]" in str(exc)
        return
    raise AssertionError("expected AdapterNotInstalledError")


def test_databricks_missing_extra() -> None:
    try:
        from databricks import sql  # noqa: F401

        return
    except ImportError:
        pass
    from parity.adapters.databricks import DatabricksAdapter
    from parity.config import WarehouseConfig

    try:
        DatabricksAdapter(
            WarehouseConfig(
                adapter="databricks",
                server_hostname="h",
                http_path="/sql",
                access_token="t",
            )
        )
    except AdapterNotInstalledError as exc:
        assert "parity[databricks]" in str(exc)
        return
    raise AssertionError("expected AdapterNotInstalledError")
