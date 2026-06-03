from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import httpx
from loguru import logger

from src.config import get_settings
from src.models.attachment import Attachment, AttachmentType
from src.models.bug import BugComment, BugReport, BugStatus, Priority, Severity


_STATUS_MAP: dict[str, BugStatus] = {
    "NEW": BugStatus.NEW,
    "ASSIGNED": BugStatus.ASSIGNED,
    "REOPENED": BugStatus.REOPENED,
    "IN_PROGRESS": BugStatus.IN_PROGRESS,
    "RESOLVED": BugStatus.RESOLVED,
    "VERIFIED": BugStatus.VERIFIED,
    "CLOSED": BugStatus.CLOSED,
}

_PRIORITY_MAP: dict[str, Priority] = {
    "P1": Priority.P1, "Highest": Priority.P1,
    "P2": Priority.P2, "High": Priority.P2,
    "P3": Priority.P3, "Normal": Priority.P3,
    "P4": Priority.P4, "Low": Priority.P4,
    "P5": Priority.P5, "Lowest": Priority.P5,
}

_SEVERITY_MAP: dict[str, Severity] = {
    "critical": Severity.CRITICAL, "blocker": Severity.CRITICAL,
    "high": Severity.HIGH, "major": Severity.HIGH,
    "medium": Severity.MEDIUM, "normal": Severity.MEDIUM,
    "low": Severity.LOW, "minor": Severity.LOW,
    "trivial": Severity.TRIVIAL, "enhancement": Severity.TRIVIAL,
}


class BugzillaClient:
    """
    Async Bugzilla REST API v2 client.

    Handles auth, bug retrieval, filtering, and attachment download.
    All network calls use exponential back-off retry.
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._base = self._settings.bugzilla_url.rstrip("/") + "/rest"
        self._headers = self._build_auth_headers()

    def _build_auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._settings.bugzilla_api_key:
            headers["X-BUGZILLA-API-KEY"] = self._settings.bugzilla_api_key
        return headers

    def _build_client(self) -> httpx.AsyncClient:
        auth = None
        if not self._settings.bugzilla_api_key and self._settings.bugzilla_username:
            auth = (self._settings.bugzilla_username, self._settings.bugzilla_password)
        return httpx.AsyncClient(
            headers=self._headers,
            auth=auth,
            timeout=30,
            verify=False,   # internal CA — disable SSL verification for private instances
        )

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self._base}{path}"
        for attempt in range(1, 4):
            async with self._build_client() as client:
                try:
                    resp = await client.get(url, params=params)
                    resp.raise_for_status()
                    return resp.json()
                except httpx.HTTPStatusError as e:
                    logger.warning(f"HTTP {e.response.status_code} from {url} (attempt {attempt})")
                    if attempt == 3:
                        raise
                except httpx.RequestError as e:
                    logger.warning(f"Network error ({e}) on attempt {attempt}")
                    if attempt == 3:
                        raise
            await asyncio.sleep(2 ** attempt)

    # ── Bug retrieval ─────────────────────────────────────────────────────────

    async def get_assigned_bugs(
        self,
        sprint: Optional[str] = None,
        release: Optional[str] = None,
    ) -> list[BugReport]:
        params: dict[str, Any] = {
            "product": self._settings.bugzilla_project,
            "assigned_to": self._settings.bugzilla_assigned_user,
            "status": ["NEW", "ASSIGNED", "REOPENED", "IN_PROGRESS"],
            "include_fields": [
                "id", "summary", "description", "status", "priority", "severity",
                "creator", "assigned_to", "component", "version", "target_milestone",
                "creation_time", "last_change_time", "keywords", "whiteboard",
                "cf_sprint", "cf_release",
            ],
        }
        if sprint:
            params["cf_sprint"] = sprint
        if release:
            params["cf_release"] = release

        data = await self._get("/bug", params)
        bugs = data.get("bugs", [])
        logger.info(f"Retrieved {len(bugs)} bugs from Bugzilla")

        results = []
        for raw in bugs:
            try:
                results.append(self._parse_bug(raw))
            except Exception as e:
                logger.warning(f"Failed to parse bug {raw.get('id')}: {e}")
        return results

    async def get_bug_detail(self, bug_id: str) -> BugReport:
        """Fetch a single bug with comments and attachments."""
        bug_data = await self._get(f"/bug/{bug_id}")
        raw = bug_data["bugs"][0]
        bug = self._parse_bug(raw)

        comments_data = await self._get(f"/bug/{bug_id}/comment")
        raw_comments = comments_data.get("bugs", {}).get(str(bug_id), {}).get("comments", [])
        bug.comments = [self._parse_comment(c) for c in raw_comments]

        attachments_data = await self._get(f"/bug/{bug_id}/attachment")
        raw_attachments = attachments_data.get("bugs", {}).get(str(bug_id), [])
        bug.attachments = [self._parse_attachment(a, bug_id) for a in raw_attachments]

        return bug

    async def download_attachment(self, attachment: Attachment, output_dir: Path) -> Path:
        """Download attachment bytes to output_dir and return the local path."""
        output_dir.mkdir(parents=True, exist_ok=True)
        local_path = output_dir / attachment.filename

        async with self._build_client() as client:
            resp = await client.get(f"{self._base}/attachment/{attachment.id}")
            resp.raise_for_status()
            data = resp.json()
            import base64
            raw_bytes = base64.b64decode(data["attachments"][attachment.id]["data"])

        local_path.write_bytes(raw_bytes)
        logger.info(f"Downloaded attachment {attachment.filename} → {local_path}")
        return local_path

    # ── Parsers ───────────────────────────────────────────────────────────────

    def _parse_bug(self, raw: dict[str, Any]) -> BugReport:
        return BugReport(
            id=str(raw["id"]),
            title=raw.get("summary", ""),
            description=raw.get("description", "") or "",
            status=_STATUS_MAP.get(raw.get("status", ""), BugStatus.NEW),
            priority=_PRIORITY_MAP.get(raw.get("priority", "P3"), Priority.P3),
            severity=_SEVERITY_MAP.get(raw.get("severity", "medium").lower(), Severity.MEDIUM),
            reporter=raw.get("creator", ""),
            assignee=raw.get("assigned_to", ""),
            project=self._settings.bugzilla_project,
            component=raw.get("component", ""),
            version=raw.get("version", ""),
            target_version=raw.get("target_milestone", ""),
            sprint=raw.get("cf_sprint"),
            release=raw.get("cf_release"),
            created_at=datetime.fromisoformat(raw["creation_time"].replace("Z", "+00:00")),
            updated_at=datetime.fromisoformat(raw["last_change_time"].replace("Z", "+00:00")),
            tags=raw.get("keywords", []),
        )

    def _parse_comment(self, raw: dict[str, Any]) -> BugComment:
        return BugComment(
            id=str(raw["id"]),
            author=raw.get("creator", ""),
            text=raw.get("text", ""),
            created_at=datetime.fromisoformat(raw["creation_time"].replace("Z", "+00:00")),
            is_private=raw.get("is_private", False),
        )

    def _parse_attachment(self, raw: dict[str, Any], bug_id: str) -> Attachment:
        filename = raw.get("file_name", "attachment")
        content_type = raw.get("content_type", "application/octet-stream")
        return Attachment(
            id=str(raw["id"]),
            bug_id=str(bug_id),
            filename=filename,
            content_type=content_type,
            size_bytes=raw.get("size", 0),
            attachment_type=Attachment.infer_type(filename, content_type),
            description=raw.get("description", ""),
        )
