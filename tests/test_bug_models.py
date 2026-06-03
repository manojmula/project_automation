from datetime import datetime

import pytest

from src.models.attachment import Attachment, AttachmentType
from src.models.bug import (
    BugReport,
    BugStatus,
    ImpactLevel,
    Priority,
    Severity,
    Solution,
    SolutionScore,
)


def _make_bug(**kwargs) -> BugReport:
    defaults = dict(
        id="1",
        title="Test Bug",
        description="Something is broken",
        status=BugStatus.NEW,
        priority=Priority.P2,
        severity=Severity.HIGH,
        reporter="reporter@bank.com",
        assignee="dev@bank.com",
        project="BankingApp",
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 2),
    )
    defaults.update(kwargs)
    return BugReport(**defaults)


def test_bug_report_creation() -> None:
    bug = _make_bug()
    assert bug.id == "1"
    assert bug.pipeline_stage == "INGESTED"
    assert bug.branch_name is None


def test_bug_report_serialization_round_trip() -> None:
    bug = _make_bug()
    json_str = bug.model_dump_json()
    recovered = BugReport.model_validate_json(json_str)
    assert recovered.id == bug.id
    assert recovered.title == bug.title


def test_attachment_type_inference() -> None:
    assert Attachment.infer_type("screenshot.png", "image/png") == AttachmentType.SCREENSHOT
    assert Attachment.infer_type("trace.har", "application/json") == AttachmentType.NETWORK_TRACE
    assert Attachment.infer_type("error.log", "text/plain") == AttachmentType.LOG
    assert Attachment.infer_type("app-debug.apk", "application/vnd.android.package-archive") == AttachmentType.APK
    assert Attachment.infer_type("video.mp4", "video/mp4") == AttachmentType.VIDEO


def test_solution_score_weighted_total() -> None:
    score = SolutionScore(complexity=3, risk=2, maintainability=9, performance=8, security=9)
    assert 0 < score.weighted_total <= 10


def test_solution_score_high_risk_lowers_total() -> None:
    low_risk = SolutionScore(complexity=5, risk=1, maintainability=8, performance=8, security=8)
    high_risk = SolutionScore(complexity=5, risk=9, maintainability=8, performance=8, security=8)
    assert low_risk.weighted_total > high_risk.weighted_total


def test_bug_with_attachments() -> None:
    from pathlib import Path
    attachment = Attachment(
        id="att-1",
        bug_id="1",
        filename="screenshot.png",
        content_type="image/png",
        size_bytes=102400,
        attachment_type=AttachmentType.SCREENSHOT,
    )
    bug = _make_bug(attachments=[attachment])
    assert len(bug.attachments) == 1
    assert bug.attachments[0].filename == "screenshot.png"
