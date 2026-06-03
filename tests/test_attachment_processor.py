from pathlib import Path

import pytest

from src.models.attachment import Attachment, AttachmentType
from src.processors.attachment_processor import AttachmentProcessor


@pytest.fixture()
def processor() -> AttachmentProcessor:
    return AttachmentProcessor()


def _make_attachment(tmp_path: Path, filename: str, content: str, atype: AttachmentType) -> Attachment:
    p = tmp_path / filename
    p.write_text(content, encoding="utf-8")
    return Attachment(
        id="1",
        bug_id="100",
        filename=filename,
        content_type="text/plain",
        size_bytes=len(content),
        attachment_type=atype,
        local_path=p,
    )


def test_log_extracts_errors(tmp_path: Path, processor: AttachmentProcessor) -> None:
    log_content = (
        "INFO: App started\n"
        "ERROR TypeError: Cannot read property 'id' of undefined at LoginComponent (login.component.ts:42:10)\n"
        "INFO: Normal log line\n"
        "at LoginComponent.ngOnInit (login.component.ts:42)\n"
    )
    att = _make_attachment(tmp_path, "error.log", log_content, AttachmentType.LOG)
    text = processor.process(att)
    assert "TypeError" in text
    assert "LoginComponent" in text


def test_log_returns_last_lines_when_no_errors(tmp_path: Path, processor: AttachmentProcessor) -> None:
    lines = "\n".join(f"INFO: Log line {i}" for i in range(100))
    att = _make_attachment(tmp_path, "app.log", lines, AttachmentType.LOG)
    text = processor.process(att)
    assert len(text) > 0


def test_har_extracts_failed_requests(tmp_path: Path, processor: AttachmentProcessor) -> None:
    import json
    har = {
        "log": {
            "entries": [
                {
                    "request": {"method": "POST", "url": "https://api.bank.com/transfer"},
                    "response": {"status": 500, "content": {"text": '{"error":"Internal Server Error"}'}},
                },
                {
                    "request": {"method": "GET", "url": "https://api.bank.com/accounts"},
                    "response": {"status": 200, "content": {"text": "[]"}},
                },
            ]
        }
    }
    att = _make_attachment(tmp_path, "trace.har", json.dumps(har), AttachmentType.NETWORK_TRACE)
    text = processor.process(att)
    assert "POST" in text
    assert "500" in text
    assert "/transfer" in text


def test_har_no_failures(tmp_path: Path, processor: AttachmentProcessor) -> None:
    import json
    har = {
        "log": {
            "entries": [
                {
                    "request": {"method": "GET", "url": "https://api.bank.com/accounts"},
                    "response": {"status": 200, "content": {"text": "[]"}},
                }
            ]
        }
    }
    att = _make_attachment(tmp_path, "ok.har", json.dumps(har), AttachmentType.NETWORK_TRACE)
    text = processor.process(att)
    assert "No failed" in text


def test_missing_file_returns_empty(processor: AttachmentProcessor) -> None:
    att = Attachment(
        id="2", bug_id="100", filename="missing.log",
        content_type="text/plain", size_bytes=0,
        attachment_type=AttachmentType.LOG,
        local_path=Path("/nonexistent/path.log"),
    )
    assert processor.process(att) == ""


def test_process_all_populates_extracted_text(tmp_path: Path, processor: AttachmentProcessor) -> None:
    log_content = "ERROR Something broke\n"
    att = _make_attachment(tmp_path, "app.log", log_content, AttachmentType.LOG)
    results = processor.process_all([att])
    assert results[0].extracted_text is not None
    assert "ERROR" in results[0].extracted_text
