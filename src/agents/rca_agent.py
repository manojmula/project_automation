from __future__ import annotations

from pathlib import Path

from loguru import logger
from pydantic import BaseModel

from src.llm.gateway import LLMGateway, Message
from src.models.bug import BugReport, ImpactLevel, RootCauseReport
from src.search.code_search import CodeSearch


class _RCAOutput(BaseModel):
    problem_summary: str
    root_cause: str
    root_cause_location: str
    affected_modules: list[str]
    risk_level: ImpactLevel
    confidence_score: int
    frontend_findings: list[str]
    api_findings: list[str]
    performance_findings: list[str]
    security_findings: list[str]
    relevant_files: list[str]


class RCAAgent:
    """
    Phase 2 — Root Cause Analysis.

    Searches the codebase for code related to the bug, feeds relevant
    source to the LLM, and produces a structured RootCauseReport.
    """

    def __init__(self, repo_path: Path) -> None:
        self._llm = LLMGateway()
        self._search = CodeSearch(repo_path)

    async def analyze(self, bug: BugReport) -> RootCauseReport:
        logger.info(f"RCA started for BUG-{bug.id}: {bug.title}")

        # Gather relevant code snippets via semantic search
        query = f"{bug.title} {bug.actual_behavior or ''} {bug.description[:300]}"
        code_results = await self._search.by_description(query, top_k=8)

        code_context = ""
        for result in code_results:
            snippet = self._search.read_file_range(
                result.get("file_path", ""),
                result.get("line_start", 1),
                result.get("line_end", 50),
            )
            if snippet:
                code_context += (
                    f"\n--- {result['file_path']} (lines {result.get('line_start')}-{result.get('line_end')}) ---\n"
                    f"{snippet}\n"
                )

        reproduction_steps = "\n".join(
            f"{i+1}. {step}" for i, step in enumerate(bug.reproduction_steps)
        )

        messages = [
            Message(
                role="system",
                content=(
                    "You are a Senior Principal Angular Architect and Banking Domain Expert performing deep root cause analysis. "
                    "Your analysis must be specific — cite exact file paths and line numbers. "
                    "confidence_score must be 0-100 and reflect how certain you are of the root cause given available evidence. "
                    "If code context is insufficient, still provide best analysis with lower confidence."
                ),
            ),
            Message(
                role="user",
                content=(
                    f"Bug ID: {bug.id}\n"
                    f"Title: {bug.title}\n"
                    f"Expected: {bug.expected_behavior}\n"
                    f"Actual: {bug.actual_behavior}\n"
                    f"Reproduction Steps:\n{reproduction_steps}\n"
                    f"Browser: {bug.browser}, Mobile OS: {bug.mobile_os}, API version: {bug.api_version}\n"
                    f"Intermittent: {bug.is_intermittent}\n\n"
                    f"Relevant Code Snippets:\n{code_context or '(No indexed code found — analyze based on bug description)'}\n\n"
                    "Perform deep root cause analysis. Include frontend, API, performance, and security findings."
                ),
            ),
        ]

        output: _RCAOutput = await self._llm.chat_json(messages, _RCAOutput)

        report = RootCauseReport(
            bug_id=bug.id,
            problem_summary=output.problem_summary,
            reproduction_steps=bug.reproduction_steps,
            root_cause=output.root_cause,
            root_cause_location=output.root_cause_location,
            affected_modules=output.affected_modules,
            risk_level=output.risk_level,
            confidence_score=output.confidence_score,
            frontend_findings=output.frontend_findings,
            api_findings=output.api_findings,
            performance_findings=output.performance_findings,
            security_findings=output.security_findings,
        )

        logger.info(
            f"RCA complete for BUG-{bug.id}: confidence={report.confidence_score}%, "
            f"risk={report.risk_level.value}, location={report.root_cause_location}"
        )
        return report
