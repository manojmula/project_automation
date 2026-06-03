from __future__ import annotations

import json
import re
from pathlib import Path

from loguru import logger

from src.models.attachment import Attachment, AttachmentType


class AttachmentProcessor:
    """
    Extracts useful text from bug attachments.
    Screenshots: described via LLM vision (if available).
    Logs: extracts stack traces and HTTP errors.
    Network traces (HAR): extracts failed requests and API contract issues.
    """

    def process(self, attachment: Attachment) -> str:
        if not attachment.local_path or not attachment.local_path.exists():
            return ""

        if attachment.attachment_type == AttachmentType.LOG:
            return self._process_log(attachment.local_path)
        elif attachment.attachment_type == AttachmentType.NETWORK_TRACE:
            return self._process_har(attachment.local_path)
        elif attachment.attachment_type == AttachmentType.SCREENSHOT:
            return f"[Screenshot: {attachment.filename}] (vision analysis not available)"
        return ""

    def _process_log(self, path: Path) -> str:
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

        lines = content.splitlines()
        relevant = []

        # Extract Angular/JavaScript errors
        error_patterns = [
            r"ERROR\s+.+",
            r"Error:.+",
            r"at\s+\w+\s+\(.+:\d+:\d+\)",
            r"HttpErrorResponse.+",
            r"ExpressionChangedAfterItHasBeenCheckedError.+",
            r"NullInjectorError.+",
        ]
        for line in lines:
            if any(re.search(p, line) for p in error_patterns):
                relevant.append(line.strip())

        if not relevant:
            # Return last 50 lines if no specific errors found
            relevant = lines[-50:]

        return "\n".join(relevant[:100])

    def _process_har(self, path: Path) -> str:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (json.JSONDecodeError, OSError):
            return ""

        entries = data.get("log", {}).get("entries", [])
        failed = []

        for entry in entries:
            req = entry.get("request", {})
            resp = entry.get("response", {})
            status = resp.get("status", 200)

            if status >= 400:
                url = req.get("url", "")
                method = req.get("method", "")
                resp_body = resp.get("content", {}).get("text", "")[:200]
                failed.append(
                    f"{method} {url} → {status}\n"
                    f"Response: {resp_body}"
                )

        if not failed:
            return "No failed HTTP requests found in network trace."

        return f"Failed HTTP Requests ({len(failed)}):\n" + "\n\n".join(failed[:10])

    def process_all(self, attachments: list[Attachment]) -> list[Attachment]:
        """Process a list of attachments in place, populating extracted_text."""
        for attachment in attachments:
            text = self.process(attachment)
            if text:
                attachment.extracted_text = text
                logger.debug(f"Processed attachment {attachment.filename}: {len(text)} chars extracted")
        return attachments
