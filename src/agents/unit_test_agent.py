from __future__ import annotations

from pathlib import Path

from loguru import logger
from pydantic import BaseModel

from src.agents.code_fix_agent import CodeFixResult, FileChange
from src.llm.gateway import LLMGateway, Message


class GeneratedTest(BaseModel):
    spec_file_path: str
    content: str
    test_cases: list[str]


class UnitTestGenerationResult(BaseModel):
    bug_id: str
    generated_specs: list[GeneratedTest]


class _LLMTestOutput(BaseModel):
    spec_file_path: str
    content: str
    test_cases: list[str]


class UnitTestAgent:
    """
    Phase 6 — Unit Test Generator.

    For each changed file, generates a corresponding Jest/Jasmine spec file
    targeting 100% branch coverage on the changed code.
    """

    SYSTEM_PROMPT = (
        "You are a Senior Angular Testing Engineer generating exhaustive Jest/Jasmine unit tests. "
        "Rules:\n"
        "- Target 100% branch coverage on the changed file\n"
        "- Test: happy paths, error paths, null/undefined inputs, boundary values, "
        "race conditions (fakeAsync/tick), timeout cases, security edge cases\n"
        "- Mock external dependencies (HttpClient, Router, Store) using TestBed\n"
        "- Use proper Angular testing utilities: TestBed, ComponentFixture, HttpClientTestingModule\n"
        "- No 'any' types in test code\n"
        "- Each test must have a descriptive name following: 'should <do something> when <condition>'\n"
        "- Return the COMPLETE spec file content."
    )

    def __init__(self, worktree_path: Path) -> None:
        self._llm = LLMGateway()
        self._worktree = worktree_path

    async def generate(self, fix_result: CodeFixResult) -> UnitTestGenerationResult:
        logger.info(f"Unit test generation started for BUG-{fix_result.bug_id}")
        specs: list[GeneratedTest] = []

        for changed_file in fix_result.changed_files:
            if changed_file.file_path.endswith(".spec.ts"):
                continue   # skip already-spec files

            spec = await self._generate_spec(changed_file)
            if spec:
                # Write spec to worktree
                spec_path = self._worktree / spec.spec_file_path
                spec_path.parent.mkdir(parents=True, exist_ok=True)
                spec_path.write_text(spec.content, encoding="utf-8")
                specs.append(spec)
                logger.info(f"Generated spec: {spec.spec_file_path} ({len(spec.test_cases)} test cases)")

        result = UnitTestGenerationResult(bug_id=fix_result.bug_id, generated_specs=specs)
        logger.info(f"Unit test generation complete: {len(specs)} spec files for BUG-{fix_result.bug_id}")
        return result

    async def _generate_spec(self, changed_file: FileChange) -> GeneratedTest | None:
        spec_path = changed_file.file_path.replace(".ts", ".spec.ts")
        if spec_path == changed_file.file_path:
            return None

        messages = [
            Message(role="system", content=self.SYSTEM_PROMPT),
            Message(
                role="user",
                content=(
                    f"Generate exhaustive unit tests for this changed Angular TypeScript file.\n\n"
                    f"File: {changed_file.file_path}\n"
                    f"Change Description: {changed_file.change_description}\n\n"
                    f"New File Content:\n{changed_file.new_content}\n\n"
                    f"Spec file should be saved at: {spec_path}\n"
                    "Return the complete spec file content."
                ),
            ),
        ]

        output: _LLMTestOutput = await self._llm.chat_json(
            messages,
            _LLMTestOutput,
        )

        return GeneratedTest(
            spec_file_path=output.spec_file_path or spec_path,
            content=output.content,
            test_cases=output.test_cases,
        )
