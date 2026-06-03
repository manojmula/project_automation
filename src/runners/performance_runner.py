from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class BundleStats:
    total_bytes: int = 0
    main_bytes: int = 0
    vendor_bytes: int = 0
    lazy_bytes: int = 0


@dataclass
class PerformanceResult:
    before: BundleStats
    after: BundleStats
    bundle_delta_percent: float = 0.0
    passed: bool = True
    failure_reason: str = ""

    @classmethod
    def compare(
        cls,
        before: BundleStats,
        after: BundleStats,
        max_delta_percent: float = 2.0,
    ) -> "PerformanceResult":
        if before.total_bytes == 0:
            return cls(before=before, after=after, bundle_delta_percent=0.0, passed=True)

        delta = ((after.total_bytes - before.total_bytes) / before.total_bytes) * 100
        passed = delta <= max_delta_percent
        reason = f"Bundle grew by {delta:.1f}% (max allowed: {max_delta_percent}%)" if not passed else ""
        return cls(
            before=before,
            after=after,
            bundle_delta_percent=round(delta, 2),
            passed=passed,
            failure_reason=reason,
        )


class PerformanceRunner:
    """Measures Angular bundle size before and after the fix."""

    def __init__(self, worktree_path: Path, max_delta_percent: float = 2.0) -> None:
        self._worktree = worktree_path
        self._max_delta = max_delta_percent

    def build_and_measure(self) -> BundleStats:
        """Run `ng build --stats-json` and extract bundle sizes."""
        subprocess.run(
            ["npx", "ng", "build", "--stats-json", "--configuration=production"],
            cwd=str(self._worktree),
            capture_output=True,
            timeout=300,
            check=True,
        )
        return self._parse_stats()

    def _parse_stats(self) -> BundleStats:
        stats_path = self._worktree / "dist" / "stats.json"
        if not stats_path.exists():
            # Try alternate location
            candidates = list(self._worktree.glob("dist/**/stats.json"))
            if not candidates:
                return BundleStats()
            stats_path = candidates[0]

        try:
            data = json.loads(stats_path.read_text())
            assets = data.get("assets", [])
            total = sum(a.get("size", 0) for a in assets)
            main = sum(a.get("size", 0) for a in assets if "main" in a.get("name", ""))
            vendor = sum(a.get("size", 0) for a in assets if "vendor" in a.get("name", ""))
            lazy = sum(a.get("size", 0) for a in assets if "chunk" in a.get("name", ""))
            return BundleStats(
                total_bytes=total,
                main_bytes=main,
                vendor_bytes=vendor,
                lazy_bytes=lazy,
            )
        except (json.JSONDecodeError, KeyError):
            return BundleStats()

    def compare(self, before: BundleStats, after: BundleStats) -> PerformanceResult:
        return PerformanceResult.compare(before, after, self._max_delta)
