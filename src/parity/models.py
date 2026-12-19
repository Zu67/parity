"""Result dataclasses for a reconciliation run."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

Status = Literal["pass", "fail", "skip", "error"]


@dataclass
class CheckResult:
    name: str
    status: Status
    summary: str
    details: list[dict[str, Any]] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return self.status == "fail"


@dataclass
class Explanation:
    title: str
    detail: str
    sfdb_code: str | None = None
    severity: str = "warning"
    source: str = "heuristic"  # heuristic | sfdb-lint | sql-scan
    filename: str | None = None
    suggestion: str | None = None


@dataclass
class ModelResult:
    name: str
    source_table: str
    target_table: str
    status: Status
    checks: list[CheckResult] = field(default_factory=list)
    explanations: list[Explanation] = field(default_factory=list)
    duration_ms: float = 0.0
    error: str | None = None

    def check(self, name: str) -> CheckResult | None:
        for item in self.checks:
            if item.name == name:
                return item
        return None


@dataclass
class RunReport:
    status: Status
    generated_at: str
    source_adapter: str
    target_adapter: str
    models: list[ModelResult]
    passed: int
    failed: int
    skipped: int
    errors: int
    duration_ms: float = 0.0
    config_path: str | None = None

    @property
    def exit_code(self) -> int:
        if self.status == "error" or self.errors:
            return 2
        if self.status == "fail" or self.failed:
            return 1
        return 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
