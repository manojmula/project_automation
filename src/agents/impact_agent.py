from __future__ import annotations

from pathlib import Path

from loguru import logger
from pydantic import BaseModel

from src.indexer.dep_graph import DependencyGraph
from src.llm.gateway import LLMGateway, Message
from src.models.bug import ImpactLevel, ImpactReport, RootCauseReport


class _ImpactOutput(BaseModel):
    affected_screens: list[str]
    affected_ngrx_slices: list[str]
    affected_api_endpoints: list[str]
    mobile_impact: bool
    capacitor_plugin_impact: bool
    auth_impact: bool
    accessibility_impact: bool
    localization_impact: bool
    regression_probability: ImpactLevel


class ImpactAgent:
    """
    Phase 3 — Impact Analysis.

    Uses the dependency graph to find all transitively affected nodes,
    then asks the LLM to classify the impact on screens, APIs, mobile, etc.
    """

    def __init__(self, repo_path: Path) -> None:
        self._llm = LLMGateway()
        self._dep_graph = DependencyGraph()
        self._repo_path = repo_path
        self._graph_built = False

    def _ensure_graph(self) -> None:
        if not self._graph_built:
            self._dep_graph.build(self._repo_path)
            self._graph_built = True

    async def analyze(self, rca: RootCauseReport) -> ImpactReport:
        logger.info(f"Impact analysis started for BUG-{rca.bug_id}")
        self._ensure_graph()

        # Get affected nodes from dependency graph
        seed_files = []
        if rca.root_cause_location:
            # Extract file path from "path/to/file.ts:42" format
            seed_files = [rca.root_cause_location.split(":")[0]]
        seed_files.extend(rca.affected_modules)

        affected = self._dep_graph.get_affected_nodes(seed_files, max_depth=3)
        direct_nodes = [n for n, t in affected.items() if t == "direct"]
        transitive_nodes = [n for n, t in affected.items() if t == "transitive"]

        node_summary = "\n".join(
            f"- [{v}] {k} (type: {self._dep_graph.get_node_type(k)})"
            for k, v in list(affected.items())[:30]
        )

        messages = [
            Message(
                role="system",
                content=(
                    "You are a Senior Angular Banking Architect performing impact analysis. "
                    "Based on the root cause and affected nodes, determine the blast radius of this bug fix. "
                    "Be conservative — if a module MIGHT be affected, include it."
                ),
            ),
            Message(
                role="user",
                content=(
                    f"Bug ID: {rca.bug_id}\n"
                    f"Root Cause: {rca.root_cause}\n"
                    f"Root Cause Location: {rca.root_cause_location}\n"
                    f"Affected Modules: {', '.join(rca.affected_modules)}\n\n"
                    f"Dependency Graph — Affected Nodes:\n{node_summary or '(no graph data)'}\n\n"
                    "Identify: affected screens, NgRx slices, API endpoints, "
                    "and whether mobile/auth/accessibility/localization is impacted. "
                    "Set regression_probability to critical/high/medium/low."
                ),
            ),
        ]

        output: _ImpactOutput = await self._llm.chat_json(messages, _ImpactOutput)

        report = ImpactReport(
            bug_id=rca.bug_id,
            affected_screens=output.affected_screens,
            affected_ngrx_slices=output.affected_ngrx_slices,
            affected_api_endpoints=output.affected_api_endpoints,
            mobile_impact=output.mobile_impact,
            capacitor_plugin_impact=output.capacitor_plugin_impact,
            auth_impact=output.auth_impact,
            accessibility_impact=output.accessibility_impact,
            localization_impact=output.localization_impact,
            regression_probability=output.regression_probability,
            direct_affected_nodes=direct_nodes,
            transitive_affected_nodes=transitive_nodes,
        )

        logger.info(
            f"Impact analysis complete for BUG-{rca.bug_id}: "
            f"{len(output.affected_screens)} screens, "
            f"regression={output.regression_probability.value}"
        )
        return report
