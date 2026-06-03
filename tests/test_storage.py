from datetime import datetime
from pathlib import Path

import pytest

from src.models.bug import BugReport, BugStatus, PipelineStatus, Priority, Severity
from src.storage.bug_store import BugStore


def _make_bug(bug_id: str = "42") -> BugReport:
    return BugReport(
        id=bug_id,
        title="Test Bug",
        description="Broken",
        status=BugStatus.NEW,
        priority=Priority.P1,
        severity=Severity.CRITICAL,
        reporter="r@bank.com",
        assignee="d@bank.com",
        project="Banking",
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 2),
    )


@pytest.fixture()
def store(tmp_path: Path) -> BugStore:
    return BugStore(db_path=tmp_path / "test.db")


def test_save_and_get(store: BugStore) -> None:
    bug = _make_bug("1")
    store.save_bug(bug)
    retrieved = store.get_bug("1")
    assert retrieved is not None
    assert retrieved.id == "1"
    assert retrieved.title == "Test Bug"


def test_get_missing_returns_none(store: BugStore) -> None:
    assert store.get_bug("nonexistent") is None


def test_update_stage(store: BugStore) -> None:
    bug = _make_bug("2")
    store.save_bug(bug)
    store.update_stage("2", PipelineStatus.RCA_DONE)
    updated = store.get_bug("2")
    assert updated.pipeline_stage == "RCA_DONE"


def test_update_stage_with_branch(store: BugStore) -> None:
    bug = _make_bug("3")
    store.save_bug(bug)
    store.update_stage("3", PipelineStatus.FIX_CODED, branch_name="bugfix/BUG-3-test")
    updated = store.get_bug("3")
    assert updated.branch_name == "bugfix/BUG-3-test"


def test_list_bugs_all(store: BugStore) -> None:
    for i in range(5):
        store.save_bug(_make_bug(str(i)))
    bugs = store.list_bugs()
    assert len(bugs) == 5


def test_list_queued(store: BugStore) -> None:
    b1 = _make_bug("10")
    b2 = _make_bug("11")
    store.save_bug(b1)
    store.save_bug(b2)
    store.update_stage("11", PipelineStatus.RCA_DONE)
    queued = store.list_queued()
    ids = [b.id for b in queued]
    assert "10" in ids
    assert "11" not in ids


def test_save_and_get_analysis(store: BugStore) -> None:
    bug = _make_bug("20")
    store.save_bug(bug)
    store.save_analysis("20", "rca", {"key": "value"})
    result = store.get_analysis("20", "rca")
    assert result is not None
    assert "key" in result


def test_record_fix_attempt(store: BugStore) -> None:
    bug = _make_bug("30")
    store.save_bug(bug)
    store.record_fix_attempt("30", 1, "unit_test", "failed", "Test failed")
    store.record_fix_attempt("30", 2, "unit_test", "passed")
    count = store.count_fix_attempts("30")
    assert count == 2


def test_upsert_replaces_on_duplicate_id(store: BugStore) -> None:
    bug = _make_bug("99")
    store.save_bug(bug)
    bug.title = "Updated Title"
    store.save_bug(bug)
    updated = store.get_bug("99")
    assert updated.title == "Updated Title"
