from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class E2EResult:
    passed: int = 0
    failed: int = 0
    flaky: int = 0
    failing_tests: list[str] = field(default_factory=list)
    raw_output: str = ""

    @property
    def success(self) -> bool:
        return self.failed == 0


class E2ERunner:
    """Runs Playwright E2E tests in the worktree against a live ng serve."""

    def __init__(self, worktree_path: Path, app_port: int = 4201) -> None:
        self._worktree = worktree_path
        self._port = app_port

    def run(self, test_pattern: str = "e2e/**/*.spec.ts") -> E2EResult:
        serve_proc = self._start_serve()
        try:
            self._wait_for_server()
            return self._run_playwright(test_pattern)
        finally:
            serve_proc.terminate()
            serve_proc.wait(timeout=10)

    def _start_serve(self) -> subprocess.Popen:
        return subprocess.Popen(
            ["npx", "ng", "serve", f"--port={self._port}", "--watch=false"],
            cwd=str(self._worktree),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _wait_for_server(self, timeout: int = 60) -> None:
        import urllib.request
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                urllib.request.urlopen(f"http://localhost:{self._port}", timeout=2)
                return
            except Exception:
                time.sleep(2)
        raise TimeoutError(f"Angular dev server did not start within {timeout}s")

    def _run_playwright(self, pattern: str) -> E2EResult:
        report_path = self._worktree / "playwright-report" / "results.json"

        result = subprocess.run(
            [
                "npx", "playwright", "test",
                pattern,
                "--reporter=json",
                f"--output={report_path.parent}",
            ],
            cwd=str(self._worktree),
            capture_output=True,
            text=True,
            timeout=300,
            env={"BASE_URL": f"http://localhost:{self._port}"},
        )

        return self._parse_results(result.stdout + result.stderr, report_path)

    def _parse_results(self, output: str, report_path: Path) -> E2EResult:
        e2e = E2EResult(raw_output=output[:5000])

        if report_path.exists():
            try:
                data = json.loads(report_path.read_text())
                stats = data.get("stats", {})
                e2e.passed = stats.get("expected", 0)
                e2e.failed = stats.get("unexpected", 0)
                e2e.flaky = stats.get("flaky", 0)
                e2e.failing_tests = [
                    t.get("title", "")
                    for suite in data.get("suites", [])
                    for spec in suite.get("specs", [])
                    for t in spec.get("tests", [])
                    if t.get("status") == "unexpected"
                ]
            except (json.JSONDecodeError, KeyError):
                pass

        return e2e
