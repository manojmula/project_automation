from __future__ import annotations

from pydantic import BaseModel

from src.llm.gateway import LLMGateway, Message


class FailureAnalysis(BaseModel):
    failure_source: str          # "build" | "unit_test" | "e2e" | "security" | "performance" | "visual"
    is_pre_existing: bool        # True if failure existed before the fix
    root_cause: str
    suggested_fix: str
    affected_files: list[str]
    confidence: int              # 0-100


class FailureAnalyzer:
    """
    Analyzes test/build failures in the verification loop
    and suggests targeted fixes without re-running full RCA.
    """

    def __init__(self) -> None:
        self._llm = LLMGateway()

    async def analyze(
        self,
        failure_output: str,
        failure_source: str,
        changed_files: list[str],
    ) -> FailureAnalysis:
        messages = [
            Message(
                role="system",
                content=(
                    "You are a Senior Angular/TypeScript Debug Engineer. "
                    "Analyze this test/build failure output and determine:\n"
                    "1. Is this failure caused by the new fix (is_pre_existing=false) "
                    "or was it present before (is_pre_existing=true)?\n"
                    "2. What exactly caused the failure?\n"
                    "3. What specific code change would fix it?\n"
                    "Be precise — cite file names and line numbers when visible in the output."
                ),
            ),
            Message(
                role="user",
                content=(
                    f"Failure Source: {failure_source}\n"
                    f"Recently Changed Files: {', '.join(changed_files)}\n\n"
                    f"Failure Output:\n{failure_output[:4000]}\n\n"
                    "Analyze this failure and provide a fix suggestion."
                ),
            ),
        ]

        return await self._llm.chat_json(messages, FailureAnalysis)
