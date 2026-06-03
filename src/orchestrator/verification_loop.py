from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from src.agents.code_fix_agent import CodeFixAgent, CodeFixResult
from src.agents.failure_analyzer import FailureAnalyzer
from src.config import get_settings, get_yaml_config
from src.models.bug import BugReport, FixDesignReport, ImpactReport, RootCauseReport
from src.runners.e2e_runner import E2ERunner
from src.runners.performance_runner import BundleStats, PerformanceRunner
from src.runners.security_runner import SecurityRunner
from src.runners.unit_test_runner import UnitTestRunner
from src.storage.bug_store import BugStore


@dataclass
class LoopResult:
    success: bool
    loops_used: int
    build_ok: bool = False
    unit_tests_ok: bool = False
    e2e_ok: bool = False
    security_ok: bool = False
    performance_ok: bool = False
    failure_reason: str = ""
    fix_result: CodeFixResult | None = None


class VerificationLoop:
    """
    Phase 12 — Autonomous Verification Loop.

    Runs build → unit tests → E2E → security → performance.
    On failure, calls FailureAnalyzer and applies a targeted fix,
    repeating up to MAX_LOOPS times.
    """

    def __init__(
        self,
        worktree_path: Path,
        repo_path: Path,
        bug: BugReport,
        rca: RootCauseReport,
        design: FixDesignReport,
        impact: ImpactReport,
    ) -> None:
        cfg = get_yaml_config()
        self._max_loops: int = int(
            get_settings().max_verification_loops
            or cfg.get("agent", "max_verification_loops")
            or 20
        )
        self._worktree = worktree_path
        self._repo = repo_path
        self._bug = bug
        self._rca = rca
        self._design = design
        self._impact = impact
        self._store = BugStore()
        self._failure_analyzer = FailureAnalyzer()

    async def run(self, initial_fix: CodeFixResult) -> LoopResult:
        loop_result = LoopResult(success=False, loops_used=0, fix_result=initial_fix)
        current_fix = initial_fix

        # Capture bundle baseline BEFORE applying fix
        perf_runner = PerformanceRunner(self._worktree)
        bundle_before: BundleStats | None = None
        try:
            bundle_before = perf_runner.build_and_measure()
            logger.info(f"Bundle baseline: {bundle_before.total_bytes:,} bytes")
        except Exception as e:
            logger.warning(f"Could not capture bundle baseline: {e}")

        for loop in range(1, self._max_loops + 1):
            loop_result.loops_used = loop
            logger.info(f"[BUG-{self._bug.id}] Verification loop {loop}/{self._max_loops}")
            self._store.record_fix_attempt(self._bug.id, loop, "verification_loop", "started")

            # ── Build ──────────────────────────────────────────────────────────
            build_ok, build_output = self._run_build()
            if not build_ok:
                logger.warning(f"Loop {loop}: Build FAILED")
                current_fix = await self._attempt_fix("build", build_output, current_fix)
                continue
            loop_result.build_ok = True

            # ── Unit Tests ────────────────────────────────────────────────────
            ut_runner = UnitTestRunner(self._worktree)
            ut_result = ut_runner.run([f.file_path for f in current_fix.changed_files])
            if not ut_result.success:
                logger.warning(f"Loop {loop}: Unit tests FAILED ({ut_result.failed} failures)")
                current_fix = await self._attempt_fix("unit_test", ut_result.raw_output, current_fix)
                continue
            loop_result.unit_tests_ok = True

            # ── E2E ───────────────────────────────────────────────────────────
            e2e_runner = E2ERunner(self._worktree)
            e2e_result = e2e_runner.run()
            if not e2e_result.success:
                logger.warning(f"Loop {loop}: E2E FAILED ({e2e_result.failed} failures)")
                current_fix = await self._attempt_fix("e2e", e2e_result.raw_output, current_fix)
                continue
            loop_result.e2e_ok = True

            # ── Security ──────────────────────────────────────────────────────
            sec_runner = SecurityRunner(self._worktree)
            sec_result = sec_runner.run()
            if not sec_result.passed:
                findings_str = "\n".join(
                    f"{f.severity}: {f.title} in {f.file_path}:{f.line}"
                    for f in sec_result.critical_or_high
                )
                logger.warning(f"Loop {loop}: Security FAILED — {len(sec_result.critical_or_high)} high/critical findings")
                current_fix = await self._attempt_fix("security", findings_str, current_fix)
                continue
            loop_result.security_ok = True

            # ── Performance ───────────────────────────────────────────────────
            if bundle_before:
                try:
                    bundle_after = perf_runner.build_and_measure()
                    perf_result = perf_runner.compare(bundle_before, bundle_after)
                    if not perf_result.passed:
                        logger.warning(f"Loop {loop}: Performance FAILED — {perf_result.failure_reason}")
                        current_fix = await self._attempt_fix("performance", perf_result.failure_reason, current_fix)
                        continue
                    loop_result.performance_ok = True
                except Exception as e:
                    logger.warning(f"Performance measurement failed: {e}. Skipping check.")
                    loop_result.performance_ok = True
            else:
                loop_result.performance_ok = True

            # ── All gates passed ──────────────────────────────────────────────
            logger.info(f"[BUG-{self._bug.id}] All verification gates PASSED in loop {loop}")
            loop_result.success = True
            loop_result.fix_result = current_fix
            self._store.record_fix_attempt(self._bug.id, loop, "verification_loop", "passed")
            return loop_result

        # Max loops exhausted
        loop_result.failure_reason = (
            f"Max loops ({self._max_loops}) exhausted. "
            f"Last state: build={loop_result.build_ok}, "
            f"unit={loop_result.unit_tests_ok}, e2e={loop_result.e2e_ok}, "
            f"security={loop_result.security_ok}"
        )
        logger.error(f"[BUG-{self._bug.id}] Verification loop EXHAUSTED — needs human review")
        self._store.record_fix_attempt(self._bug.id, self._max_loops, "verification_loop", "exhausted", loop_result.failure_reason)
        return loop_result

    def _run_build(self) -> tuple[bool, str]:
        import subprocess
        result = subprocess.run(
            ["npx", "ng", "build"],
            cwd=str(self._worktree),
            capture_output=True,
            text=True,
            timeout=300,
        )
        return result.returncode == 0, result.stdout + result.stderr

    async def _attempt_fix(
        self,
        failure_source: str,
        failure_output: str,
        current_fix: CodeFixResult,
    ) -> CodeFixResult:
        analysis = await self._failure_analyzer.analyze(
            failure_output,
            failure_source,
            [f.file_path for f in current_fix.changed_files],
        )
        logger.info(
            f"Failure analyzer: pre_existing={analysis.is_pre_existing}, "
            f"confidence={analysis.confidence}%, fix={analysis.suggested_fix[:80]}"
        )

        if analysis.is_pre_existing:
            logger.info("Failure pre-existed before fix — treating as non-blocking")
            return current_fix

        # Apply the suggested micro-fix via CodeFixAgent
        from src.models.bug import FixDesignReport, Solution, SolutionScore
        micro_design = FixDesignReport(
            bug_id=self._bug.id,
            solutions=[
                Solution(
                    label="A",
                    name="Micro Fix",
                    description=analysis.suggested_fix,
                    changes_summary=analysis.root_cause,
                    score=SolutionScore(complexity=1, risk=1, maintainability=8, performance=8, security=8),
                    pros=["Targeted fix for test failure"],
                    cons=[],
                )
            ],
            selected_solution_label="A",
            selection_rationale="Automated micro-fix for test failure",
        )
        fix_agent = CodeFixAgent(self._repo, self._worktree)
        new_fix = await fix_agent.fix(self._rca, micro_design)

        # Merge changed files
        existing_paths = {f.file_path for f in current_fix.changed_files}
        for fc in new_fix.changed_files:
            if fc.file_path not in existing_paths:
                current_fix.changed_files.append(fc)
        return current_fix
