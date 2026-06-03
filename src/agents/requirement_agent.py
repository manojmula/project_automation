from __future__ import annotations

from pydantic import BaseModel

from src.llm.gateway import LLMGateway, Message
from src.models.bug import BugReport, ClarificationRequest, ImpactLevel


class RequirementAnalysis(BaseModel):
    expected_behavior: str
    actual_behavior: str
    reproduction_steps: list[str]
    business_impact: ImpactLevel
    regulatory_impact: bool
    regulatory_impact_detail: str
    security_impact: bool
    security_impact_detail: str
    browser: str
    mobile_os: str
    api_version: str
    is_intermittent: bool
    missing_fields: list[str]
    clarification_questions: list[str]


class RequirementAgent:
    """
    Phase 1 — Requirement Understanding.

    Analyzes the bug report and extracts structured requirement information.
    If critical information is missing, produces a ClarificationRequest
    and the pipeline MUST stop until answers are provided.
    """

    def __init__(self) -> None:
        self._llm = LLMGateway()

    async def analyze(self, bug: BugReport) -> tuple[BugReport, ClarificationRequest | None]:
        comments_text = "\n".join(
            f"[{c.author}]: {c.text}" for c in bug.comments
        )
        attachments_text = "\n".join(
            f"- {a.filename} ({a.attachment_type.value}): {a.extracted_text or 'not yet processed'}"
            for a in bug.attachments
        )

        messages = [
            Message(
                role="system",
                content=(
                    "You are a Senior Banking QA Architect analyzing a bug report for an Angular banking application. "
                    "Extract ALL structured fields from the bug. "
                    "If a field is genuinely unknown, set it to empty string and add it to missing_fields. "
                    "For clarification_questions, ask ONLY about information that is critical to reproduce or fix the bug. "
                    "Be precise. Do not assume. Do not invent data."
                ),
            ),
            Message(
                role="user",
                content=(
                    f"Bug ID: {bug.id}\n"
                    f"Title: {bug.title}\n"
                    f"Description:\n{bug.description}\n\n"
                    f"Comments:\n{comments_text or '(none)'}\n\n"
                    f"Attachments:\n{attachments_text or '(none)'}\n\n"
                    f"Tags: {', '.join(bug.tags)}\n"
                    f"Priority: {bug.priority.value}, Severity: {bug.severity.value}\n\n"
                    "Analyze this bug and return a structured JSON response."
                ),
            ),
        ]

        analysis: RequirementAnalysis = await self._llm.chat_json(messages, RequirementAnalysis)

        # Apply extracted fields back to the bug model
        bug.expected_behavior = analysis.expected_behavior
        bug.actual_behavior = analysis.actual_behavior
        bug.reproduction_steps = analysis.reproduction_steps
        bug.business_impact = analysis.business_impact
        bug.regulatory_impact = analysis.regulatory_impact
        bug.regulatory_impact_detail = analysis.regulatory_impact_detail
        bug.security_impact = analysis.security_impact
        bug.security_impact_detail = analysis.security_impact_detail
        bug.browser = analysis.browser or None
        bug.mobile_os = analysis.mobile_os or None
        bug.api_version = analysis.api_version or None
        bug.is_intermittent = analysis.is_intermittent

        clarification = None
        if analysis.clarification_questions:
            clarification = ClarificationRequest(
                bug_id=bug.id,
                questions=analysis.clarification_questions,
                missing_fields=analysis.missing_fields,
            )

        return bug, clarification
