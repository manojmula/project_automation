from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SecurityFinding:
    tool: str
    severity: str   # "critical" | "high" | "medium" | "low" | "info"
    title: str
    file_path: str
    line: int
    description: str
    cwe: str = ""


@dataclass
class SecurityResult:
    findings: list[SecurityFinding] = field(default_factory=list)
    raw_outputs: dict[str, str] = field(default_factory=dict)

    @property
    def critical_or_high(self) -> list[SecurityFinding]:
        return [f for f in self.findings if f.severity in ("critical", "high")]

    @property
    def passed(self) -> bool:
        return len(self.critical_or_high) == 0


class SecurityRunner:
    """Runs Semgrep, npm audit, and secret detection on the worktree."""

    def __init__(self, worktree_path: Path) -> None:
        self._worktree = worktree_path

    def run(self) -> SecurityResult:
        result = SecurityResult()
        result.findings.extend(self._run_semgrep())
        result.findings.extend(self._run_npm_audit())
        result.findings.extend(self._run_secret_detection())
        return result

    def _run_semgrep(self) -> list[SecurityFinding]:
        proc = subprocess.run(
            ["semgrep", "--config=auto", "--json", "--quiet", "src/"],
            cwd=str(self._worktree),
            capture_output=True,
            text=True,
            timeout=120,
        )
        findings = []
        try:
            data = json.loads(proc.stdout)
            for r in data.get("results", []):
                findings.append(SecurityFinding(
                    tool="semgrep",
                    severity=r.get("extra", {}).get("severity", "info").lower(),
                    title=r.get("check_id", ""),
                    file_path=r.get("path", ""),
                    line=r.get("start", {}).get("line", 0),
                    description=r.get("extra", {}).get("message", ""),
                ))
        except (json.JSONDecodeError, KeyError):
            pass
        return findings

    def _run_npm_audit(self) -> list[SecurityFinding]:
        proc = subprocess.run(
            ["npm", "audit", "--json"],
            cwd=str(self._worktree),
            capture_output=True,
            text=True,
            timeout=60,
        )
        findings = []
        try:
            data = json.loads(proc.stdout)
            for vuln_id, vuln in data.get("vulnerabilities", {}).items():
                findings.append(SecurityFinding(
                    tool="npm_audit",
                    severity=vuln.get("severity", "info").lower(),
                    title=vuln.get("name", vuln_id),
                    file_path="package.json",
                    line=0,
                    description=vuln.get("title", ""),
                    cwe=str(vuln.get("cwe", "")),
                ))
        except (json.JSONDecodeError, KeyError):
            pass
        return findings

    def _run_secret_detection(self) -> list[SecurityFinding]:
        """Simple pattern-based secret detection (no trufflehog required)."""
        import re
        SECRET_PATTERNS = [
            (r"(?i)(api.?key|secret|password|token|auth)\s*[:=]\s*['\"][^'\"]{8,}", "hardcoded secret"),
            (r"-----BEGIN (RSA |EC )?PRIVATE KEY-----", "private key"),
            (r"['\"][0-9a-f]{32,40}['\"]", "potential hash/token"),
        ]
        findings = []
        for ts_file in self._worktree.rglob("*.ts"):
            if "node_modules" in str(ts_file) or ".spec." in str(ts_file):
                continue
            try:
                content = ts_file.read_text(encoding="utf-8", errors="replace")
                for pattern, title in SECRET_PATTERNS:
                    for match in re.finditer(pattern, content):
                        line_no = content[: match.start()].count("\n") + 1
                        findings.append(SecurityFinding(
                            tool="secret_scan",
                            severity="high",
                            title=title,
                            file_path=str(ts_file.relative_to(self._worktree)),
                            line=line_no,
                            description=f"Potential secret detected: {match.group()[:60]}",
                        ))
            except OSError:
                continue
        return findings
