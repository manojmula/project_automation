from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

import typer
from loguru import logger
from rich.console import Console
from rich.panel import Panel

app = typer.Typer(
    name="bugagent",
    help="Autonomous bug fixing agent for Angular banking applications.",
    no_args_is_help=True,
)
console = Console()


def _configure_logging(verbose: bool = False) -> None:
    import sys
    logger.remove()
    level = "DEBUG" if verbose else "INFO"
    logger.add(sys.stderr, level=level, format="{time:HH:mm:ss} | {level:<8} | {message}")
    logger.add(
        "logs/audit/{time:YYYY-MM-DD}.jsonl",
        level="DEBUG",
        serialize=True,
        rotation="1 day",
        retention="30 days",
    )


# ── setup ──────────────────────────────────────────────────────────────────────

@app.command()
def setup(
    repo_url: Optional[str] = typer.Option(None, "--repo-url", "-r", help="Git repository URL (SSH or HTTPS)"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """First-time setup: clone repo, validate credentials, index codebase."""
    _configure_logging(verbose)
    from src.config import get_settings
    from src.git.repo_manager import RepoManager
    from src.indexer.ast_indexer import ASTIndexer

    settings = get_settings()

    if repo_url:
        # Write to .env
        env_path = Path(".env")
        if env_path.exists():
            content = env_path.read_text()
            if "GIT_REPO_URL=" in content:
                lines = [
                    f"GIT_REPO_URL={repo_url}" if line.startswith("GIT_REPO_URL=") else line
                    for line in content.splitlines()
                ]
                env_path.write_text("\n".join(lines) + "\n")
            else:
                env_path.write_text(content + f"\nGIT_REPO_URL={repo_url}\n")
        else:
            env_path.write_text(f"GIT_REPO_URL={repo_url}\n")
        console.print(f"[green]Git URL saved to .env[/green]")

    repo_mgr = RepoManager()

    with console.status("Validating remote connection…"):
        try:
            repo_mgr.validate_remote()
            console.print("[green]✓ Remote reachable[/green]")
        except Exception as e:
            console.print(f"[red]✗ Remote validation failed: {e}[/red]")
            raise typer.Exit(1)

    with console.status("Cloning / pulling repository…"):
        repo_mgr.clone_or_update()
        console.print(f"[green]✓ Repo ready at {settings.clone_path}[/green]")

    console.print("[dim]Indexing codebase (this may take a few minutes)…[/dim]")

    async def _index() -> int:
        indexer = ASTIndexer()
        return await indexer.index_repo(settings.clone_path)

    count = asyncio.run(_index())
    console.print(f"[green]✓ Indexed {count} symbols[/green]")
    console.print(Panel("[bold green]Setup complete![/bold green]\nNext: fill in Bugzilla credentials in .env, then run [cyan]bugagent ingest[/cyan]"))


# ── ingest ─────────────────────────────────────────────────────────────────────

@app.command()
def ingest(
    sprint: Optional[str] = typer.Option(None, "--sprint", "-s"),
    release: Optional[str] = typer.Option(None, "--release", "-r"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Fetch assigned bugs from Bugzilla and store locally."""
    _configure_logging(verbose)
    from src.bugzilla.client import BugzillaClient
    from src.processors.attachment_processor import AttachmentProcessor
    from src.storage.bug_store import BugStore
    from src.config import get_settings

    settings = get_settings()

    async def _ingest() -> int:
        client = BugzillaClient()
        store = BugStore()
        processor = AttachmentProcessor()

        with console.status("Fetching bugs from Bugzilla…"):
            bugs = await client.get_assigned_bugs(sprint=sprint, release=release)

        console.print(f"Found [cyan]{len(bugs)}[/cyan] bug(s)")

        for bug in bugs:
            with console.status(f"Fetching details for BUG-{bug.id}…"):
                bug = await client.get_bug_detail(bug.id)

            attach_dir = Path("data") / "bugs" / bug.id / "attachments"
            for attachment in bug.attachments:
                try:
                    local = await client.download_attachment(attachment, attach_dir)
                    attachment.local_path = local
                except Exception as e:
                    logger.warning(f"Could not download attachment {attachment.filename}: {e}")

            processor.process_all(bug.attachments)
            store.save_bug(bug)
            console.print(f"  [green]✓ BUG-{bug.id}[/green] {bug.title[:60]}")

        return len(bugs)

    count = asyncio.run(_ingest())
    console.print(f"\n[bold green]Ingested {count} bug(s). Run [cyan]bugagent status[/cyan] to see them.[/bold green]")


# ── analyze ────────────────────────────────────────────────────────────────────

@app.command()
def analyze(
    bug_id: str = typer.Argument(..., help="Bug ID to analyze"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run Phases 1-3 (requirements → RCA → impact) — no code changes."""
    _configure_logging(verbose)
    from src.agents.impact_agent import ImpactAgent
    from src.agents.rca_agent import RCAAgent
    from src.agents.requirement_agent import RequirementAgent
    from src.config import get_settings
    from src.models.bug import PipelineStatus
    from src.storage.bug_store import BugStore

    async def _analyze() -> None:
        store = BugStore()
        bug = store.get_bug(bug_id)
        if not bug:
            console.print(f"[red]BUG-{bug_id} not found. Run `ingest` first.[/red]")
            raise typer.Exit(1)

        settings = get_settings()

        with console.status("Phase 1: Requirement Analysis…"):
            req_agent = RequirementAgent()
            bug, clarification = await req_agent.analyze(bug)
            store.save_bug(bug)

        if clarification and clarification.needs_clarification:
            console.print("[yellow]Clarification needed:[/yellow]")
            for q in clarification.questions:
                console.print(f"  • {q}")
            return

        with console.status("Phase 2: Root Cause Analysis…"):
            rca_agent = RCAAgent(settings.clone_path)
            rca = await rca_agent.analyze(bug)
            store.save_analysis(bug_id, "rca", rca)

        console.print(f"[green]RCA complete[/green]: confidence={rca.confidence_score}%, location={rca.root_cause_location}")

        with console.status("Phase 3: Impact Analysis…"):
            impact_agent = ImpactAgent(settings.clone_path)
            impact = await impact_agent.analyze(rca)
            store.save_analysis(bug_id, "impact", impact)

        console.print(f"[green]Impact[/green]: {len(impact.affected_screens)} screens, regression={impact.regression_probability.value}")
        store.update_stage(bug_id, PipelineStatus.IMPACT_DONE)

    asyncio.run(_analyze())


# ── fix ────────────────────────────────────────────────────────────────────────

@app.command()
def fix(
    bug_id: str = typer.Argument(..., help="Bug ID to fix"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run Phases 4-5 (fix design + code fix). Creates branch from dev."""
    _configure_logging(verbose)

    async def _fix() -> None:
        from src.agents.code_fix_agent import CodeFixAgent
        from src.agents.fix_design_agent import FixDesignAgent
        from src.config import get_settings
        from src.git.repo_manager import RepoManager
        from src.models.bug import FixDesignReport, ImpactReport, PipelineStatus, RootCauseReport
        from src.storage.bug_store import BugStore

        store = BugStore()
        settings = get_settings()
        bug = store.get_bug(bug_id)
        if not bug:
            console.print(f"[red]BUG-{bug_id} not found.[/red]")
            raise typer.Exit(1)

        rca_json = store.get_analysis(bug_id, "rca")
        impact_json = store.get_analysis(bug_id, "impact")
        if not rca_json or not impact_json:
            console.print(f"[red]RCA/Impact analysis not found. Run `analyze {bug_id}` first.[/red]")
            raise typer.Exit(1)

        rca = RootCauseReport.model_validate_json(rca_json)
        impact = ImpactReport.model_validate_json(impact_json)

        with console.status("Phase 4: Designing fix…"):
            design_agent = FixDesignAgent()
            design = await design_agent.design(rca, impact)
            store.save_analysis(bug_id, "fix_design", design)

        console.print(f"[green]Fix designed[/green]: Solution {design.selected_solution_label} — {design.selected.name}")

        repo_mgr = RepoManager()
        branch = repo_mgr.create_bug_branch(bug_id, bug.title)
        worktree = repo_mgr.add_worktree(bug_id, branch)
        bug.branch_name = branch
        bug.worktree_path = str(worktree)
        store.save_bug(bug)
        console.print(f"[green]Branch:[/green] {branch}")

        with console.status("Phase 5: Generating code fix…"):
            fix_agent = CodeFixAgent(settings.clone_path, worktree)
            fix_result = await fix_agent.fix(rca, design)

        store.update_stage(bug_id, PipelineStatus.FIX_CODED)
        console.print(f"[green]Fix applied:[/green] {len(fix_result.changed_files)} file(s) changed")
        for fc in fix_result.changed_files:
            console.print(f"  • {fc.file_path}")

    asyncio.run(_fix())


# ── validate ───────────────────────────────────────────────────────────────────

@app.command()
def validate(
    bug_id: str = typer.Argument(..., help="Bug ID to validate"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run Phases 6-12 (all tests, security, performance, verification loop)."""
    _configure_logging(verbose)
    from src.orchestrator.bug_queue import BugQueue

    async def _validate() -> None:
        queue = BugQueue()
        await queue.run_single(bug_id)

    asyncio.run(_validate())


# ── run ────────────────────────────────────────────────────────────────────────

@app.command()
def run(
    bug_id: Optional[str] = typer.Argument(None, help="Single bug ID, or omit for --all/--sprint"),
    all_bugs: bool = typer.Option(False, "--all", help="Process all queued bugs"),
    sprint: Optional[str] = typer.Option(None, "--sprint", help="Process all bugs in sprint"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Full autonomous pipeline: analyze → fix → validate → report."""
    _configure_logging(verbose)
    from src.orchestrator.bug_queue import BugQueue

    async def _run() -> None:
        queue = BugQueue()
        if bug_id:
            await queue.run_single(bug_id)
        elif all_bugs or sprint:
            await queue.run_all(sprint=sprint)
        else:
            console.print("[red]Provide a bug ID, --all, or --sprint.[/red]")
            raise typer.Exit(1)

    asyncio.run(_run())


# ── status ─────────────────────────────────────────────────────────────────────

@app.command()
def status() -> None:
    """Show pipeline status of all bugs."""
    from src.orchestrator.bug_queue import BugQueue
    BugQueue().print_status()


# ── push ───────────────────────────────────────────────────────────────────────

@app.command()
def push(
    bug_id: str = typer.Argument(..., help="Bug ID to push"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
) -> None:
    """Push the fix branch to remote after human review."""
    from src.git.repo_manager import RepoManager
    from src.storage.bug_store import BugStore

    store = BugStore()
    bug = store.get_bug(bug_id)
    if not bug or not bug.branch_name:
        console.print(f"[red]BUG-{bug_id} has no branch. Run `fix {bug_id}` first.[/red]")
        raise typer.Exit(1)

    console.print(f"[yellow]About to push branch: [bold]{bug.branch_name}[/bold] to remote.[/yellow]")
    if not yes:
        confirmed = typer.confirm("Have you reviewed the report and patch?")
        if not confirmed:
            console.print("[dim]Push cancelled.[/dim]")
            raise typer.Exit(0)

    repo_mgr = RepoManager()
    repo_mgr.push_branch(bug.branch_name, confirmed=True)

    from src.models.bug import PipelineStatus
    store.update_stage(bug_id, PipelineStatus.PUSHED)
    console.print(f"[green]Branch pushed.[/green] Open a PR from [cyan]{bug.branch_name}[/cyan] → dev")


# ── abort ──────────────────────────────────────────────────────────────────────

@app.command()
def abort(
    bug_id: str = typer.Argument(..., help="Bug ID to abort"),
    yes: bool = typer.Option(False, "--yes", "-y"),
) -> None:
    """Discard worktree and local branch for a bug."""
    from src.git.repo_manager import RepoManager
    from src.models.bug import PipelineStatus
    from src.storage.bug_store import BugStore

    store = BugStore()
    bug = store.get_bug(bug_id)
    if not bug:
        console.print(f"[red]BUG-{bug_id} not found.[/red]")
        raise typer.Exit(1)

    if not yes:
        confirmed = typer.confirm(f"Abort BUG-{bug_id} and delete branch {bug.branch_name}?")
        if not confirmed:
            raise typer.Exit(0)

    repo_mgr = RepoManager()
    if bug.branch_name:
        repo_mgr.reset_to_base(bug_id, bug.branch_name)
    store.update_stage(bug_id, PipelineStatus.ABORTED)
    console.print(f"[yellow]BUG-{bug_id} aborted and branch deleted.[/yellow]")


# ── index ──────────────────────────────────────────────────────────────────────

@app.command()
def index(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    """Re-index the Angular codebase after pulling latest dev."""
    _configure_logging(verbose)
    from src.config import get_settings
    from src.git.repo_manager import RepoManager
    from src.indexer.ast_indexer import ASTIndexer

    async def _index() -> None:
        settings = get_settings()
        repo_mgr = RepoManager()

        with console.status("Pulling latest dev…"):
            repo_mgr.clone_or_update()

        with console.status("Indexing codebase…"):
            indexer = ASTIndexer()
            count = await indexer.index_repo(settings.clone_path)

        console.print(f"[green]Indexed {count} symbols[/green]")

    asyncio.run(_index())


if __name__ == "__main__":
    app()
