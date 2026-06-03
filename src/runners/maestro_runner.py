from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class MaestroResult:
    passed: int = 0
    failed: int = 0
    failing_flows: list[str] = field(default_factory=list)
    raw_output: str = ""

    @property
    def success(self) -> bool:
        return self.failed == 0


class MaestroRunner:
    """Runs Maestro YAML flow files against a connected Android device/emulator."""

    def __init__(self, worktree_path: Path) -> None:
        self._worktree = worktree_path
        self._flows_dir = worktree_path / "maestro-flows"

    def run(self) -> MaestroResult:
        if not self._flows_dir.exists():
            return MaestroResult(raw_output="No maestro-flows directory found")

        result = subprocess.run(
            ["maestro", "test", str(self._flows_dir)],
            capture_output=True,
            text=True,
            timeout=600,
        )

        return self._parse_output(result.stdout + result.stderr)

    def _parse_output(self, output: str) -> MaestroResult:
        result = MaestroResult(raw_output=output[:3000])

        for line in output.splitlines():
            if "✅" in line or "PASSED" in line:
                result.passed += 1
            elif "❌" in line or "FAILED" in line:
                result.failed += 1
                result.failing_flows.append(line.strip())

        return result
