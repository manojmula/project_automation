from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class VisualDiff:
    screen_name: str
    viewport: str
    diff_pixels: int
    diff_percent: float
    baseline_path: str
    current_path: str
    diff_image_path: str


@dataclass
class VisualResult:
    diffs: list[VisualDiff] = field(default_factory=list)
    passed: bool = True
    failure_reason: str = ""

    @property
    def regressions(self) -> list[VisualDiff]:
        return [d for d in self.diffs if d.diff_percent > 0.1]


VIEWPORTS = [
    ("desktop", "1920,1080"),
    ("tablet", "768,1024"),
    ("mobile", "375,812"),
]


class VisualRunner:
    """
    Captures screenshots via Playwright and compares before/after fix.
    Baselines are stored in e2e/visual-baselines/.
    """

    def __init__(self, worktree_path: Path, app_port: int = 4201) -> None:
        self._worktree = worktree_path
        self._port = app_port
        self._baseline_dir = worktree_path / "e2e" / "visual-baselines"
        self._current_dir = worktree_path / "e2e" / "visual-current"

    def capture_baselines(self, routes: list[str]) -> None:
        """Capture baseline screenshots before patch is applied."""
        self._baseline_dir.mkdir(parents=True, exist_ok=True)
        self._capture_screenshots(routes, self._baseline_dir)

    def capture_current(self, routes: list[str]) -> None:
        """Capture current screenshots after patch is applied."""
        self._current_dir.mkdir(parents=True, exist_ok=True)
        self._capture_screenshots(routes, self._current_dir)

    def compare(self, routes: list[str]) -> VisualResult:
        result = VisualResult()
        for route in routes:
            for viewport_name, _ in VIEWPORTS:
                slug = route.strip("/").replace("/", "-") or "home"
                baseline = self._baseline_dir / f"{slug}-{viewport_name}.png"
                current = self._current_dir / f"{slug}-{viewport_name}.png"

                if not baseline.exists() or not current.exists():
                    continue

                diff_path = self._current_dir / f"{slug}-{viewport_name}-diff.png"
                diff_pixels, diff_pct = self._pixel_diff(baseline, current, diff_path)
                result.diffs.append(VisualDiff(
                    screen_name=route,
                    viewport=viewport_name,
                    diff_pixels=diff_pixels,
                    diff_percent=diff_pct,
                    baseline_path=str(baseline),
                    current_path=str(current),
                    diff_image_path=str(diff_path),
                ))

        regressions = result.regressions
        if regressions:
            result.passed = False
            result.failure_reason = (
                f"{len(regressions)} visual regression(s) detected. "
                f"Max diff: {max(d.diff_percent for d in regressions):.1f}%"
            )
        return result

    def _capture_screenshots(self, routes: list[str], output_dir: Path) -> None:
        for route in routes:
            slug = route.strip("/").replace("/", "-") or "home"
            for viewport_name, viewport_size in VIEWPORTS:
                out_path = output_dir / f"{slug}-{viewport_name}.png"
                subprocess.run(
                    [
                        "npx", "playwright", "screenshot",
                        f"http://localhost:{self._port}{route}",
                        str(out_path),
                        f"--viewport-size={viewport_size}",
                    ],
                    cwd=str(self._worktree),
                    capture_output=True,
                    timeout=30,
                )

    def _pixel_diff(self, img_a: Path, img_b: Path, diff_out: Path) -> tuple[int, float]:
        """Use Playwright's built-in comparison or fall back to basic byte diff."""
        try:
            from PIL import Image, ImageChops
            import numpy as np

            a = Image.open(img_a).convert("RGB")
            b = Image.open(img_b).convert("RGB")
            if a.size != b.size:
                return 0, 100.0
            diff = ImageChops.difference(a, b)
            arr = np.array(diff)
            diff_pixels = int(np.count_nonzero(arr.sum(axis=2)))
            total = a.size[0] * a.size[1]
            diff_pct = (diff_pixels / total) * 100
            diff.save(diff_out)
            return diff_pixels, round(diff_pct, 2)
        except ImportError:
            # PIL not available — do byte-level comparison
            bytes_a = img_a.read_bytes()
            bytes_b = img_b.read_bytes()
            if bytes_a == bytes_b:
                return 0, 0.0
            return -1, 100.0
