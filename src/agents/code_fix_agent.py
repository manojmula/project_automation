from __future__ import annotations

from pathlib import Path

from loguru import logger
from pydantic import BaseModel

from src.llm.gateway import LLMGateway, Message
from src.models.bug import FixDesignReport, RootCauseReport
from src.search.code_search import CodeSearch


class FileChange(BaseModel):
    file_path: str
    original_content: str
    new_content: str
    change_description: str


class CodeFixResult(BaseModel):
    bug_id: str
    changed_files: list[FileChange]
    commit_message: str
    review_notes: str


class _LLMFixOutput(BaseModel):
    changed_files: list[_LLMFileChange]
    commit_message: str
    review_notes: str


class _LLMFileChange(BaseModel):
    file_path: str
    new_content: str
    change_description: str


class CodeFixAgent:
    """
    Phase 5 — Code Fix.

    Reads the relevant source files, asks the LLM to produce the fixed versions,
    and writes them into the git worktree. Never touches the main clone.
    """

    SYSTEM_PROMPT = (
        "You are a Senior Angular TypeScript Engineer fixing a bug in a banking application. "
        "Rules:\n"
        "- No 'any' types — use proper TypeScript types\n"
        "- No code duplication — extract shared logic\n"
        "- Use reactive programming (RxJS operators, async pipe)\n"
        "- Follow SOLID principles\n"
        "- Use ChangeDetectionStrategy.OnPush where applicable\n"
        "- Unsubscribe with takeUntil or async pipe — no subscription leaks\n"
        "- No security vulnerabilities (no bypassSecurityTrust*, no innerHTML without sanitization)\n"
        "- Write production-ready code only\n"
        "Provide the COMPLETE new file content for each changed file — not just the diff."
    )

    def __init__(self, repo_path: Path, worktree_path: Path) -> None:
        self._llm = LLMGateway()
        self._search = CodeSearch(repo_path)
        self._worktree = worktree_path

    async def fix(self, rca: RootCauseReport, design: FixDesignReport) -> CodeFixResult:
        logger.info(f"Code fix started for BUG-{rca.bug_id} using Solution {design.selected_solution_label}")

        selected = design.selected
        relevant_files = self._collect_relevant_files(rca)

        file_context = ""
        for file_path in relevant_files:
            content = self._search.read_full_file(file_path)
            if content:
                file_context += f"\n=== {file_path} ===\n{content}\n"

        messages = [
            Message(role="system", content=self.SYSTEM_PROMPT),
            Message(
                role="user",
                content=(
                    f"Bug ID: {rca.bug_id}\n"
                    f"Root Cause: {rca.root_cause}\n"
                    f"Root Cause Location: {rca.root_cause_location}\n\n"
                    f"Selected Fix Strategy: Solution {selected.label} — {selected.name}\n"
                    f"Description: {selected.description}\n"
                    f"Changes Summary: {selected.changes_summary}\n\n"
                    f"Current Source Files:\n{file_context or '(no files found — infer from bug description)'}\n\n"
                    "Produce the fixed file contents. "
                    "Return changed_files with the COMPLETE new_content for each file. "
                    "Also provide a conventional commit message and code review notes."
                ),
            ),
        ]

        output: _LLMFixOutput = await self._llm.chat_json(messages, _LLMFixOutput)

        # Write files to worktree
        changed: list[FileChange] = []
        for fc in output.changed_files:
            worktree_file = self._worktree / fc.file_path
            worktree_file.parent.mkdir(parents=True, exist_ok=True)

            original = ""
            if worktree_file.exists():
                original = worktree_file.read_text(encoding="utf-8")

            worktree_file.write_text(fc.new_content, encoding="utf-8")
            logger.info(f"Written fix: {fc.file_path}")

            changed.append(FileChange(
                file_path=fc.file_path,
                original_content=original,
                new_content=fc.new_content,
                change_description=fc.change_description,
            ))

        result = CodeFixResult(
            bug_id=rca.bug_id,
            changed_files=changed,
            commit_message=output.commit_message,
            review_notes=output.review_notes,
        )

        logger.info(f"Code fix complete: {len(changed)} files changed for BUG-{rca.bug_id}")
        return result

    def _collect_relevant_files(self, rca: RootCauseReport) -> list[str]:
        files = []
        if rca.root_cause_location:
            file_part = rca.root_cause_location.split(":")[0]
            if file_part:
                files.append(file_part)
        for module in rca.affected_modules:
            if module.endswith(".ts") or "/" in module:
                files.append(module)
        return list(dict.fromkeys(files))   # dedupe, preserve order
