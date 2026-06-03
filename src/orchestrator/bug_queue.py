from __future__ import annotations

import asyncio
from pathlib import Path

from loguru import logger
from rich.console import Console
from rich.table import Table

from src.agents.code_fix_agent import CodeFixAgent
from src.agents.e2e_test_agent import E2ETestAgent
from src.agents.fix_design_agent import FixDesignAgent
from src.agents.impact_agent import ImpactAgent
from src.agents.rca_agent import RCAAgent
from src.agents.requirement_agent import RequirementAgent
from src.agents.unit_test_agent import UnitTestAgent
from src.bugzilla.client import BugzillaClient
from src.config import get_settings
from src.git.repo_manager import RepoManager
from src.models.bug import BugReport, PipelineStatus
from src.orchestrator.verification_loop import VerificationLoop
from src.processors.attachment_processor import AttachmentProcessor
from src.reporters.report_generator import ReportGenerator
from src.storage.bug_store import BugStore

console = Console()


class BugQueue:
    """
    Processes bugs sequentially from the local store.
    One bug is fully validated before the next starts.
    """

    def __init__(self) -> None:
        self._store = BugStore()
        self._settings = get_settings()
        self._repo_mgr = RepoManager()
        self._repo_path = self._settings.clone_path
        self._attachment_processor = AttachmentProcessor()

    async def run_all(self, sprint: str | None = None) -> None:
        bugs = self._store.list_queued()
        if sprint:
            bugs = [b for b in bugs if b.sprint == sprint]

        if not bugs:
            console.print("[yellow]No queued bugs found. Run `ingest` first.[/yellow]")
            return

        console.print(f"[green]Processing {len(bugs)} bug(s)…[/green]")
        for bug in bugs:
            await self.run_single(bug.id)

    async def run_single(self, bug_id: str) -> bool:
        bug = self._store.get_bug(bug_id)
        if not bug:
            console.print(f"[red]BUG-{bug_id} not found in local store. Run `ingest` first.[/red]")
            return False

        console.rule(f"[bold blue]BUG-{bug_id}: {bug.title[:60]}")
        logger.info(f"Starting pipeline for BUG-{bug_id}")

        try:
            # ── Phase 1: Requirements ──────────────────────────────────────────
            self._update_stage(bug, PipelineStatus.ANALYZING, "Phase 1: Requirements")
            req_agent = RequirementAgent()
            bug, clarification = await req_agent.analyze(bug)
            self._store.save_bug(bug)

            if clarification and clarification.needs_clarification:
                self._update_stage(bug, PipelineStatus.NEEDS_CLARIFICATION)
                console.print("[yellow]STOP: Clarification required before proceeding.[/yellow]")
                for q in clarification.questions:
                    console.print(f"  • {q}")
                return False

            self._store.save_analysis(bug_id, "requirements", bug)

            # ── Phase 2: RCA ──────────────────────────────────────────────────
            self._update_stage(bug, PipelineStatus.ANALYZING, "Phase 2: Root Cause Analysis")
            rca_agent = RCAAgent(self._repo_path)
            rca = await rca_agent.analyze(bug)
            self._store.save_analysis(bug_id, "rca", rca)

            if rca.confidence_score < self._settings.min_rca_confidence:
                console.print(
                    f"[yellow]RCA confidence {rca.confidence_score}% below threshold "
                    f"({self._settings.min_rca_confidence}%). Proceeding with caution.[/yellow]"
                )

            self._update_stage(bug, PipelineStatus.RCA_DONE)

            # ── Phase 3: Impact ───────────────────────────────────────────────
            self._update_stage(bug, PipelineStatus.ANALYZING, "Phase 3: Impact Analysis")
            impact_agent = ImpactAgent(self._repo_path)
            impact = await impact_agent.analyze(rca)
            self._store.save_analysis(bug_id, "impact", impact)
            self._update_stage(bug, PipelineStatus.IMPACT_DONE)

            # ── Phase 4: Fix Design ───────────────────────────────────────────
            self._update_stage(bug, PipelineStatus.ANALYZING, "Phase 4: Fix Design")
            design_agent = FixDesignAgent()
            design = await design_agent.design(rca, impact)
            self._store.save_analysis(bug_id, "fix_design", design)
            self._update_stage(bug, PipelineStatus.FIX_DESIGNED)

            # ── Git: create branch + worktree ─────────────────────────────────
            branch_name = self._repo_mgr.create_bug_branch(bug_id, bug.title)
            worktree_path = self._repo_mgr.add_worktree(bug_id, branch_name)
            bug.branch_name = branch_name
            bug.worktree_path = str(worktree_path)
            self._store.save_bug(bug)
            console.print(f"[green]Branch created: {branch_name}[/green]")

            # ── Phase 5: Code Fix ─────────────────────────────────────────────
            self._update_stage(bug, PipelineStatus.FIX_CODED, "Phase 5: Code Fix")
            fix_agent = CodeFixAgent(self._repo_path, worktree_path)
            fix_result = await fix_agent.fix(rca, design)

            # ── Phase 6: Unit Tests ───────────────────────────────────────────
            self._update_stage(bug, PipelineStatus.VALIDATING, "Phase 6: Unit Tests")
            ut_agent = UnitTestAgent(worktree_path)
            await ut_agent.generate(fix_result)

            # ── Phase 7: E2E Tests ────────────────────────────────────────────
            self._update_stage(bug, PipelineStatus.VALIDATING, "Phase 7: E2E Tests")
            e2e_agent = E2ETestAgent(worktree_path, self._settings.angular_port)
            await e2e_agent.generate(bug, impact)

            # ── Phase 12: Verification Loop ───────────────────────────────────
            self._update_stage(bug, PipelineStatus.VALIDATING, "Phase 12: Verification Loop")
            loop = VerificationLoop(worktree_path, self._repo_path, bug, rca, design, impact)
            loop_result = await loop.run(fix_result)

            if not loop_result.success:
                self._update_stage(bug, PipelineStatus.NEEDS_HUMAN)
                console.print(f"[red]BUG-{bug_id}: Verification failed — needs human review[/red]")
                console.print(f"  Reason: {loop_result.failure_reason}")
                return False

            # ── Patch generation ──────────────────────────────────────────────
            output_dir = Path("output") / f"BUG-{bug_id}"
            self._repo_mgr.generate_patch(bug_id, branch_name, output_dir)

            # ── Deliverables ──────────────────────────────────────────────────
            self._update_stage(bug, PipelineStatus.REPORT_READY, "Generating Reports")
            reporter = ReportGenerator()
            reporter.generate(
                bug=bug,
                rca=rca,
                impact=impact,
                design=design,
                fix_result=loop_result.fix_result,
                output_dir=output_dir,
            )

            self._update_stage(bug, PipelineStatus.REPORT_READY)
            console.print(f"[bold green]✓ BUG-{bug_id} COMPLETE — reports in {output_dir}[/bold green]")
            console.print(f"  Branch: [cyan]{branch_name}[/cyan]")
            console.print(f"  Review output, then run: [cyan]bugagent push {bug_id}[/cyan]")
            return True

        except Exception as e:
            logger.exception(f"Pipeline error for BUG-{bug_id}: {e}")
            self._update_stage(bug, PipelineStatus.NEEDS_HUMAN)
            console.print(f"[red]BUG-{bug_id}: Unexpected error — {e}[/red]")
            return False

    def _update_stage(self, bug: BugReport, stage: PipelineStatus, label: str = "") -> None:
        bug.pipeline_stage = stage.value
        self._store.save_bug(bug)
        if label:
            console.print(f"  [dim]→ {label}[/dim]")

    def print_status(self) -> None:
        bugs = self._store.list_bugs()
        table = Table(title="Bug Pipeline Status", show_lines=True)
        table.add_column("Bug ID", style="cyan")
        table.add_column("Title")
        table.add_column("Priority")
        table.add_column("Stage")
        table.add_column("Branch")

        for bug in bugs:
            stage_color = {
                "REPORT_READY": "green",
                "NEEDS_HUMAN": "red",
                "NEEDS_CLARIFICATION": "yellow",
                "VALIDATING": "blue",
            }.get(bug.pipeline_stage, "white")

            table.add_row(
                bug.id,
                bug.title[:50],
                bug.priority.value if bug.priority else "-",
                f"[{stage_color}]{bug.pipeline_stage}[/{stage_color}]",
                bug.branch_name or "-",
            )

        console.print(table)
