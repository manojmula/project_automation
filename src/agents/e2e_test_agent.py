from __future__ import annotations

from pathlib import Path

from loguru import logger
from pydantic import BaseModel

from src.llm.gateway import LLMGateway, Message
from src.models.bug import BugReport, ImpactReport


class E2ETest(BaseModel):
    file_path: str
    content: str
    scenarios: list[str]


class E2ETestGenerationResult(BaseModel):
    bug_id: str
    generated_tests: list[E2ETest]


class _LLME2EOutput(BaseModel):
    file_path: str
    content: str
    scenarios: list[str]


class E2ETestAgent:
    """
    Phase 7 — E2E Test Generator.

    Generates Playwright TypeScript tests covering the affected screens
    and standard banking flows.
    """

    SYSTEM_PROMPT = (
        "You are a Senior E2E Test Engineer generating Playwright TypeScript tests for a banking application. "
        "Rules:\n"
        "- Use @playwright/test with TypeScript\n"
        "- Cover positive flows, negative flows, and boundary conditions\n"
        "- Use page object pattern (POM)\n"
        "- Add data-testid selectors (do NOT use CSS classes or XPath)\n"
        "- Include: login prerequisite, the specific bug flow, logout\n"
        "- Handle async operations with proper awaits\n"
        "- Add meaningful assertions — not just 'page loaded'\n"
        "Return COMPLETE test file content."
    )

    def __init__(self, worktree_path: Path, app_port: int = 4201) -> None:
        self._llm = LLMGateway()
        self._worktree = worktree_path
        self._app_port = app_port

    async def generate(self, bug: BugReport, impact: ImpactReport) -> E2ETestGenerationResult:
        logger.info(f"E2E test generation started for BUG-{bug.id}")
        tests: list[E2ETest] = []

        # One test file per affected screen
        screens_to_test = impact.affected_screens[:5]   # cap at 5 to avoid explosion
        if not screens_to_test:
            screens_to_test = ["the affected banking flow"]

        for screen in screens_to_test:
            test = await self._generate_test(bug, screen)
            if test:
                test_path = self._worktree / test.file_path
                test_path.parent.mkdir(parents=True, exist_ok=True)
                test_path.write_text(test.content, encoding="utf-8")
                tests.append(test)
                logger.info(f"Generated E2E test: {test.file_path} ({len(test.scenarios)} scenarios)")

        result = E2ETestGenerationResult(bug_id=bug.id, generated_tests=tests)
        logger.info(f"E2E generation complete: {len(tests)} test files for BUG-{bug.id}")
        return result

    async def _generate_test(self, bug: BugReport, screen: str) -> E2ETest | None:
        slug = screen.lower().replace(" ", "-").replace("/", "-")[:40]
        file_path = f"e2e/bug-{bug.id}-{slug}.spec.ts"

        reproduction = "\n".join(f"{i+1}. {s}" for i, s in enumerate(bug.reproduction_steps))

        messages = [
            Message(role="system", content=self.SYSTEM_PROMPT),
            Message(
                role="user",
                content=(
                    f"Generate Playwright E2E tests for this banking bug fix.\n\n"
                    f"Bug ID: {bug.id}\n"
                    f"Title: {bug.title}\n"
                    f"Screen Under Test: {screen}\n"
                    f"App URL: http://localhost:{self._app_port}\n\n"
                    f"Expected Behavior: {bug.expected_behavior}\n"
                    f"Actual (Buggy) Behavior: {bug.actual_behavior}\n"
                    f"Reproduction Steps:\n{reproduction}\n\n"
                    "Write tests that verify the fix works and regressions are caught. "
                    f"Save as: {file_path}"
                ),
            ),
        ]

        output: _LLME2EOutput = await self._llm.chat_json(messages, _LLME2EOutput)
        return E2ETest(
            file_path=output.file_path or file_path,
            content=output.content,
            scenarios=output.scenarios,
        )
