from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class UnitTestResult:
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    coverage_percent: float = 0.0
    failing_tests: list[str] = field(default_factory=list)
    coverage_by_file: dict[str, float] = field(default_factory=dict)
    raw_output: str = ""

    @property
    def success(self) -> bool:
        return self.failed == 0

    @property
    def coverage_ok(self, threshold: float = 80.0) -> bool:
        return self.coverage_percent >= threshold


class UnitTestRunner:
    """Runs Angular unit tests via `ng test` in the worktree."""

    def __init__(self, worktree_path: Path) -> None:
        self._worktree = worktree_path

    def run(self, changed_files: list[str] | None = None) -> UnitTestResult:
        result = subprocess.run(
            [
                "npx", "ng", "test",
                "--watch=false",
                "--browsers=ChromeHeadless",
                "--code-coverage",
                "--coverage-reporters=json-summary",
            ],
            cwd=str(self._worktree),
            capture_output=True,
            text=True,
            timeout=300,
        )

        return self._parse_output(result.stdout + result.stderr, changed_files or [])

    def _parse_output(self, output: str, changed_files: list[str]) -> UnitTestResult:
        result = UnitTestResult(raw_output=output[:5000])

        # Parse test counts from Karma output
        summary_match = re.search(r"(\d+) FAILED, (\d+) SUCCESS", output)
        if summary_match:
            result.failed = int(summary_match.group(1))
            result.passed = int(summary_match.group(2))
        else:
            executed = re.search(r"Executed (\d+) of (\d+)", output)
            if executed:
                result.passed = int(executed.group(1))

        # Parse failing test names
        result.failing_tests = re.findall(r"FAILED\s+(.+?)(?:\n|$)", output)

        # Parse coverage from coverage-summary.json
        coverage_path = self._worktree / "coverage" / "coverage-summary.json"
        if coverage_path.exists():
            try:
                data = json.loads(coverage_path.read_text())
                total = data.get("total", {})
                result.coverage_percent = total.get("lines", {}).get("pct", 0.0)

                # Per-file coverage for changed files
                for file_path in changed_files:
                    for key, val in data.items():
                        if file_path in key:
                            result.coverage_by_file[file_path] = val.get("lines", {}).get("pct", 0.0)
            except (json.JSONDecodeError, KeyError):
                pass

        return result
