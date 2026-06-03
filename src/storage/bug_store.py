from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from loguru import logger

from src.config import get_settings
from src.models.bug import BugReport, PipelineStatus


def _db_path() -> Path:
    p = Path(get_settings().__class__.__dict__.get("db_path", "data/bugagent.db"))
    # Resolve from yaml config
    from src.config import get_yaml_config
    db_path_str = get_yaml_config().get("storage", "db_path") or "data/bugagent.db"
    p = Path(db_path_str)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


class BugStore:
    """SQLite-backed store for bug pipeline state."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self._db = db_path or _db_path()
        self._db.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS bugs (
                    id              TEXT PRIMARY KEY,
                    title           TEXT NOT NULL,
                    priority        TEXT,
                    severity        TEXT,
                    status          TEXT,
                    pipeline_stage  TEXT DEFAULT 'INGESTED',
                    branch_name     TEXT,
                    worktree_path   TEXT,
                    created_at      TEXT,
                    updated_at      TEXT,
                    raw_json        TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS attachments (
                    id          TEXT PRIMARY KEY,
                    bug_id      TEXT NOT NULL REFERENCES bugs(id),
                    filename    TEXT,
                    local_path  TEXT,
                    type        TEXT,
                    raw_json    TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS analysis_results (
                    bug_id      TEXT NOT NULL,
                    phase       TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at  TEXT NOT NULL,
                    PRIMARY KEY (bug_id, phase)
                );

                CREATE TABLE IF NOT EXISTS fix_attempts (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    bug_id      TEXT NOT NULL,
                    attempt     INTEGER NOT NULL,
                    phase       TEXT NOT NULL,
                    outcome     TEXT,
                    detail      TEXT,
                    created_at  TEXT NOT NULL
                );
            """)

    # ── Bugs ──────────────────────────────────────────────────────────────────

    def save_bug(self, bug: BugReport) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO bugs
                   (id, title, priority, severity, status, pipeline_stage,
                    branch_name, worktree_path, created_at, updated_at, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    bug.id,
                    bug.title,
                    bug.priority.value if bug.priority else None,
                    bug.severity.value if bug.severity else None,
                    bug.status.value if bug.status else None,
                    bug.pipeline_stage,
                    bug.branch_name,
                    bug.worktree_path,
                    bug.created_at.isoformat(),
                    bug.updated_at.isoformat(),
                    bug.model_dump_json(),
                ),
            )
        logger.debug(f"Saved BUG-{bug.id} (stage={bug.pipeline_stage})")

    def get_bug(self, bug_id: str) -> Optional[BugReport]:
        with self._connect() as conn:
            row = conn.execute("SELECT raw_json FROM bugs WHERE id=?", (bug_id,)).fetchone()
        if not row:
            return None
        return BugReport.model_validate_json(row["raw_json"])

    def update_stage(self, bug_id: str, stage: PipelineStatus, **extra_fields: str) -> None:
        bug = self.get_bug(bug_id)
        if not bug:
            raise KeyError(f"BUG-{bug_id} not found in store")
        bug.pipeline_stage = stage.value
        for k, v in extra_fields.items():
            setattr(bug, k, v)
        self.save_bug(bug)

    def list_bugs(
        self,
        stage: Optional[str] = None,
        priority: Optional[str] = None,
    ) -> list[BugReport]:
        where, params = [], []
        if stage:
            where.append("pipeline_stage = ?")
            params.append(stage)
        if priority:
            where.append("priority = ?")
            params.append(priority)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT raw_json FROM bugs {clause} ORDER BY created_at DESC",
                params,
            ).fetchall()
        return [BugReport.model_validate_json(r["raw_json"]) for r in rows]

    def list_queued(self) -> list[BugReport]:
        """Bugs that have been ingested but not yet started."""
        return self.list_bugs(stage=PipelineStatus.INGESTED.value)

    # ── Analysis results ──────────────────────────────────────────────────────

    def save_analysis(self, bug_id: str, phase: str, result: object) -> None:
        data = result.model_dump_json() if hasattr(result, "model_dump_json") else json.dumps(result)
        with self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO analysis_results (bug_id, phase, result_json, created_at)
                   VALUES (?,?,?,?)""",
                (bug_id, phase, data, datetime.utcnow().isoformat()),
            )

    def get_analysis(self, bug_id: str, phase: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM analysis_results WHERE bug_id=? AND phase=?",
                (bug_id, phase),
            ).fetchone()
        return row["result_json"] if row else None

    # ── Fix attempts ──────────────────────────────────────────────────────────

    def record_fix_attempt(
        self, bug_id: str, attempt: int, phase: str, outcome: str, detail: str = ""
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO fix_attempts (bug_id, attempt, phase, outcome, detail, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (bug_id, attempt, phase, outcome, detail, datetime.utcnow().isoformat()),
            )

    def count_fix_attempts(self, bug_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) as cnt FROM fix_attempts WHERE bug_id=?", (bug_id,)
            ).fetchone()
        return row["cnt"]
