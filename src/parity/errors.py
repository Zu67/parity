"""Public exception types. CLI maps these to exit code 2."""

from __future__ import annotations


class ParityError(Exception):
    """Base error for configuration and adapter failures."""


class ConfigError(ParityError):
    """Invalid or missing parity.yaml / CLI options."""


class AdapterError(ParityError):
    """Warehouse adapter failed to connect or execute SQL."""


class AdapterNotInstalledError(AdapterError):
    """Optional extra (Snowflake / Databricks) is not installed."""
