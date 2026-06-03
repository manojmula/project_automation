from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import git
from loguru import logger

from src.config import get_settings
from src.git.branch_namer import make_branch_name


class RepoManager:
    """
    Manages the local clone of the Angular banking repo.

    All code modifications happen inside isolated git worktrees — the main
    clone always stays on the base branch (default: dev).
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._clone_path = self._settings.clone_path
        self._base_branch = self._settings.git_base_branch
        self._remote = self._settings.git_remote_name
        self._worktree_base = Path(
            self._settings.__class__.__fields__.get("worktree_base", {}).default
            if hasattr(self._settings.__class__.__fields__, "get")
            else "/tmp/bugagent-worktrees"
        )
        self._worktree_base = Path("/tmp/bugagent-worktrees")
        self._worktree_base.mkdir(parents=True, exist_ok=True)

    # ── Connectivity ──────────────────────────────────────────────────────────

    def validate_remote(self) -> None:
        """Raises if the remote URL is unreachable."""
        url = self._settings.git_repo_url
        if not url:
            raise ValueError("GIT_REPO_URL is not configured. Set it in .env")
        result = subprocess.run(
            ["git", "ls-remote", url],
            capture_output=True,
            timeout=30,
        )
        if result.returncode != 0:
            raise ConnectionError(
                f"Cannot reach git remote '{url}'.\n"
                f"Hint: check SSH keys or GIT_TOKEN in .env\n"
                f"Error: {result.stderr.decode()}"
            )
        logger.info(f"Remote reachable: {url}")

    # ── Clone / Update ────────────────────────────────────────────────────────

    def clone_or_update(self) -> git.Repo:
        """Clone the repo if not present, otherwise fetch and pull dev."""
        url = self._settings.git_repo_url
        if not url:
            raise ValueError("GIT_REPO_URL is not configured.")

        if (self._clone_path / ".git").exists():
            logger.info(f"Repo already cloned at {self._clone_path}. Pulling latest {self._base_branch}…")
            repo = git.Repo(self._clone_path)
            repo.remotes[self._remote].fetch()
            repo.git.checkout(self._base_branch)
            repo.git.pull(self._remote, self._base_branch)
        else:
            logger.info(f"Cloning {url} → {self._clone_path} …")
            self._clone_path.parent.mkdir(parents=True, exist_ok=True)
            repo = git.Repo.clone_from(url, self._clone_path)
            repo.git.checkout(self._base_branch)

        logger.info(f"Repo ready at {self._clone_path} on branch '{self._base_branch}'")
        return repo

    # ── Branch creation ───────────────────────────────────────────────────────

    def create_bug_branch(self, bug_id: str, bug_title: str) -> str:
        """
        Pulls latest dev then creates bugfix/BUG-{id}-{slug}.
        Returns the branch name.
        """
        repo = git.Repo(self._clone_path)

        # Always branch from the latest dev
        repo.git.checkout(self._base_branch)
        repo.git.pull(self._remote, self._base_branch)

        existing = [h.name for h in repo.heads]
        branch_name = make_branch_name(bug_id, bug_title, existing)
        repo.create_head(branch_name)
        logger.info(f"Created branch '{branch_name}' from '{self._base_branch}'")
        return branch_name

    # ── Worktree ──────────────────────────────────────────────────────────────

    def add_worktree(self, bug_id: str, branch_name: str) -> Path:
        """
        Creates a git worktree for the bug branch so the main clone
        remains untouched on dev.
        Returns the worktree path.
        """
        worktree_path = self._worktree_base / f"banking-app-BUG-{bug_id}"

        if worktree_path.exists():
            logger.warning(f"Worktree already exists at {worktree_path}. Removing stale worktree.")
            self.remove_worktree(bug_id)

        repo = git.Repo(self._clone_path)
        repo.git.worktree("add", str(worktree_path), branch_name)
        logger.info(f"Worktree created at {worktree_path} for branch '{branch_name}'")
        return worktree_path

    def remove_worktree(self, bug_id: str) -> None:
        worktree_path = self._worktree_base / f"banking-app-BUG-{bug_id}"
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)
        repo = git.Repo(self._clone_path)
        try:
            repo.git.worktree("remove", "--force", str(worktree_path))
        except git.GitCommandError:
            repo.git.worktree("prune")
        logger.info(f"Worktree removed for BUG-{bug_id}")

    def get_worktree_path(self, bug_id: str) -> Path:
        return self._worktree_base / f"banking-app-BUG-{bug_id}"

    # ── Patch ─────────────────────────────────────────────────────────────────

    def generate_patch(self, bug_id: str, branch_name: str, output_dir: Path) -> Path:
        """
        Generates a unified diff between dev and the bug branch.
        Saves to output_dir/fix.patch.
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        patch_path = output_dir / "fix.patch"

        repo = git.Repo(self._clone_path)
        diff = repo.git.diff(f"{self._base_branch}...{branch_name}")

        patch_path.write_text(diff, encoding="utf-8")
        logger.info(f"Patch written to {patch_path} ({len(diff)} bytes)")
        return patch_path

    def verify_patch_applies(self, patch_path: Path, worktree_path: Path) -> bool:
        """Dry-run applies the patch to verify it is clean."""
        result = subprocess.run(
            ["git", "apply", "--check", str(patch_path)],
            cwd=str(worktree_path),
            capture_output=True,
        )
        if result.returncode != 0:
            logger.error(f"Patch check failed: {result.stderr.decode()}")
        return result.returncode == 0

    # ── State ─────────────────────────────────────────────────────────────────

    def get_current_branch(self) -> str:
        repo = git.Repo(self._clone_path)
        return repo.active_branch.name

    def has_uncommitted_changes(self) -> bool:
        repo = git.Repo(self._clone_path)
        return repo.is_dirty(untracked_files=True)

    def reset_to_base(self, bug_id: str, branch_name: str) -> None:
        """Abort: remove worktree and delete local branch."""
        self.remove_worktree(bug_id)
        repo = git.Repo(self._clone_path)
        repo.git.checkout(self._base_branch)
        if branch_name in [h.name for h in repo.heads]:
            repo.delete_head(branch_name, force=True)
        logger.info(f"Reset to '{self._base_branch}' and deleted branch '{branch_name}'")

    def push_branch(self, branch_name: str, *, confirmed: bool = False) -> None:
        """Push branch to remote. Requires confirmed=True as an explicit human gate."""
        if not confirmed:
            raise PermissionError(
                "push_branch() called without human confirmation. "
                "Pass confirmed=True only after the user has explicitly approved."
            )
        repo = git.Repo(self._clone_path)
        repo.git.push(self._remote, branch_name, "--set-upstream")
        logger.info(f"Branch '{branch_name}' pushed to {self._remote}")

    def list_remote_branches(self) -> list[str]:
        repo = git.Repo(self._clone_path)
        return [ref.name for ref in repo.remotes[self._remote].refs]
