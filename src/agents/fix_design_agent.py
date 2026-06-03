from __future__ import annotations

from loguru import logger
from pydantic import BaseModel

from src.llm.gateway import LLMGateway, Message
from src.models.bug import FixDesignReport, ImpactReport, RootCauseReport, Solution, SolutionScore


class _SolutionsOutput(BaseModel):
    solution_a: _SolutionRaw
    solution_b: _SolutionRaw
    solution_c: _SolutionRaw
    selected: str
    selection_rationale: str


class _SolutionRaw(BaseModel):
    name: str
    description: str
    changes_summary: str
    pros: list[str]
    cons: list[str]
    complexity: int
    risk: int
    maintainability: int
    performance: int
    security: int


class FixDesignAgent:
    """
    Phase 4 — Fix Design.

    Generates three solutions (lowest risk / best architecture / quick patch),
    scores each, and selects the best with justification.
    """

    def __init__(self) -> None:
        self._llm = LLMGateway()

    async def design(self, rca: RootCauseReport, impact: ImpactReport) -> FixDesignReport:
        logger.info(f"Fix design started for BUG-{rca.bug_id}")

        messages = [
            Message(
                role="system",
                content=(
                    "You are a Senior Angular Architect designing fix solutions for a banking application bug. "
                    "Generate exactly THREE solutions:\n"
                    "  Solution A — Lowest Risk: minimal change, safe, no refactoring\n"
                    "  Solution B — Best Architecture: clean, SOLID, testable, handles root cause properly\n"
                    "  Solution C — Quick Patch: fastest fix, may leave technical debt (flag it)\n\n"
                    "Score each on complexity (1=simple,10=complex), risk (1=safe,10=risky), "
                    "maintainability (1=poor,10=excellent), performance (1=slow,10=fast), security (1=unsafe,10=secure).\n"
                    "selected must be 'A', 'B', or 'C'."
                ),
            ),
            Message(
                role="user",
                content=(
                    f"Bug ID: {rca.bug_id}\n"
                    f"Root Cause: {rca.root_cause}\n"
                    f"Location: {rca.root_cause_location}\n"
                    f"Risk Level: {rca.risk_level.value}\n"
                    f"Affected Screens: {', '.join(impact.affected_screens)}\n"
                    f"Auth Impact: {impact.auth_impact}, Mobile Impact: {impact.mobile_impact}\n"
                    f"Regression Probability: {impact.regression_probability.value}\n\n"
                    "Design three solutions and select the best one."
                ),
            ),
        ]

        output: _SolutionsOutput = await self._llm.chat_json(messages, _SolutionsOutput)

        def build_solution(label: str, raw: _SolutionRaw) -> Solution:
            return Solution(
                label=label,
                name=raw.name,
                description=raw.description,
                changes_summary=raw.changes_summary,
                score=SolutionScore(
                    complexity=raw.complexity,
                    risk=raw.risk,
                    maintainability=raw.maintainability,
                    performance=raw.performance,
                    security=raw.security,
                ),
                pros=raw.pros,
                cons=raw.cons,
            )

        solutions = [
            build_solution("A", output.solution_a),
            build_solution("B", output.solution_b),
            build_solution("C", output.solution_c),
        ]

        report = FixDesignReport(
            bug_id=rca.bug_id,
            solutions=solutions,
            selected_solution_label=output.selected.upper(),
            selection_rationale=output.selection_rationale,
        )

        selected = report.selected
        logger.info(
            f"Fix design complete for BUG-{rca.bug_id}: "
            f"selected Solution {selected.label} ({selected.name}), "
            f"score={selected.score.weighted_total:.2f}"
        )
        return report
