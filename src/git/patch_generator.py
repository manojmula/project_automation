from __future__ import annotations

from pathlib import Path

import git
from loguru import logger

from src.config import get_settings


def get_changed_files(repo_path: Path, base_branch: str, bug_branch: str) -> list[str]:
    """Returns list of file paths changed between base_branch and bug_branch."""
    repo = git.Repo(repo_path)
    diff = repo.git.diff(f"{base_branch}...{bug_branch}", "--name-only")
    return [f for f in diff.splitlines() if f.strip()]


def get_commit_messages(repo_path: Path, base_branch: str, bug_branch: str) -> list[str]:
    repo = git.Repo(repo_path)
    log = repo.git.log(f"{base_branch}..{bug_branch}", "--oneline")
    return [line for line in log.splitlines() if line.strip()]


def generate_code_review_summary(
    repo_path: Path,
    base_branch: str,
    bug_branch: str,
    bug_id: str,
    bug_title: str,
) -> str:
    changed_files = get_changed_files(repo_path, base_branch, bug_branch)
    commits = get_commit_messages(repo_path, base_branch, bug_branch)

    lines = [
        f"## Code Review Summary — BUG-{bug_id}",
        f"**Title:** {bug_title}",
        f"**Branch:** `{bug_branch}` ← `{base_branch}`",
        "",
        f"### Changed Files ({len(changed_files)})",
    ]
    for f in changed_files:
        lines.append(f"- `{f}`")

    lines += [
        "",
        f"### Commits ({len(commits)})",
    ]
    for c in commits:
        lines.append(f"- {c}")

    return "\n".join(lines)
