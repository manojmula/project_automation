import subprocess
from pathlib import Path

import git
import pytest

from src.git.branch_namer import make_branch_name


@pytest.fixture()
def local_repo(tmp_path: Path) -> Path:
    """Creates a minimal local git repo with a dev branch for testing."""
    repo = git.Repo.init(tmp_path)
    repo.config_writer().set_value("user", "name", "Test").release()
    repo.config_writer().set_value("user", "email", "test@test.com").release()

    (tmp_path / "README.md").write_text("Banking App")
    repo.index.add(["README.md"])
    repo.index.commit("Initial commit")

    # Create dev branch
    dev = repo.create_head("dev")
    dev.checkout()
    (tmp_path / "app.ts").write_text("export const app = true;")
    repo.index.add(["app.ts"])
    repo.index.commit("Add app.ts on dev")

    return tmp_path


def test_create_bug_branch(local_repo: Path) -> None:
    repo = git.Repo(local_repo)
    branch_name = make_branch_name("1234", "Login crash on biometric")

    repo.git.checkout("dev")
    existing = [h.name for h in repo.heads]
    final_name = make_branch_name("1234", "Login crash on biometric", existing)
    repo.create_head(final_name)

    branch_names = [h.name for h in repo.heads]
    assert final_name in branch_names
    assert final_name.startswith("bugfix/BUG-1234-")


def test_branch_from_dev_has_dev_content(local_repo: Path) -> None:
    repo = git.Repo(local_repo)
    repo.git.checkout("dev")
    existing = [h.name for h in repo.heads]
    branch_name = make_branch_name("9999", "Test bug", existing)
    repo.create_head(branch_name)
    repo.git.checkout(branch_name)

    assert (local_repo / "app.ts").exists(), "Bug branch should contain dev content"


def test_worktree_isolation(local_repo: Path, tmp_path: Path) -> None:
    repo = git.Repo(local_repo)
    existing = [h.name for h in repo.heads]
    branch_name = make_branch_name("5555", "isolation test", existing)
    repo.create_head(branch_name)

    worktree_path = tmp_path / "worktree-5555"
    repo.git.worktree("add", str(worktree_path), branch_name)

    assert worktree_path.exists()
    wt_repo = git.Repo(worktree_path)
    assert wt_repo.active_branch.name == branch_name

    # Main clone remains on dev
    assert repo.active_branch.name == "dev"

    repo.git.worktree("remove", "--force", str(worktree_path))


def test_patch_generation(local_repo: Path, tmp_path: Path) -> None:
    repo = git.Repo(local_repo)
    existing = [h.name for h in repo.heads]
    branch_name = make_branch_name("7777", "patch test", existing)
    repo.create_head(branch_name)

    worktree_path = tmp_path / "worktree-7777"
    repo.git.worktree("add", str(worktree_path), branch_name)

    # Make a change in the worktree
    wt_repo = git.Repo(worktree_path)
    (worktree_path / "app.ts").write_text("export const app = false;  // fixed")
    wt_repo.index.add(["app.ts"])
    wt_repo.index.commit("Fix: BUG-7777 patch test")

    # Generate patch
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    patch = repo.git.diff(f"dev...{branch_name}")
    patch_path = output_dir / "fix.patch"
    patch_path.write_text(patch)

    assert patch_path.exists()
    assert "app.ts" in patch_path.read_text()

    repo.git.worktree("remove", "--force", str(worktree_path))
