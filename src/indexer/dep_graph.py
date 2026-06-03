from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import networkx as nx
from loguru import logger


class DependencyGraph:
    """
    Builds a directed dependency graph of the Angular project:
      Nodes  — Angular modules, components, services, routes
      Edges  — import relationships, NgRx store connections, route registrations
    """

    def __init__(self) -> None:
        self._graph: nx.DiGraph = nx.DiGraph()

    def build(self, repo_path: Path) -> nx.DiGraph:
        logger.info(f"Building dependency graph for {repo_path}")
        ts_files = [
            f for f in repo_path.rglob("*.ts")
            if "node_modules" not in str(f) and ".angular" not in str(f)
        ]
        for ts_file in ts_files:
            self._process_file(ts_file, repo_path)

        logger.info(
            f"Dependency graph built: {self._graph.number_of_nodes()} nodes, "
            f"{self._graph.number_of_edges()} edges"
        )
        return self._graph

    def _process_file(self, file_path: Path, repo_root: Path) -> None:
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return

        node_id = str(file_path.relative_to(repo_root))
        node_label = file_path.stem

        # Determine node type
        node_type = "file"
        if "@Component(" in source:
            node_type = "component"
        elif "@NgModule(" in source:
            node_type = "module"
        elif "@Injectable(" in source:
            node_type = "service"
        elif "@Pipe(" in source:
            node_type = "pipe"
        elif "@Directive(" in source:
            node_type = "directive"
        elif "createReducer(" in source:
            node_type = "reducer"
        elif "createEffect(" in source:
            node_type = "effect"
        elif "createSelector(" in source or "createFeatureSelector(" in source:
            node_type = "selector"

        self._graph.add_node(node_id, label=node_label, type=node_type)

        # Parse imports
        for match in re.finditer(r"from\s+['\"]([^'\"]+)['\"]", source):
            imported = match.group(1)
            if imported.startswith("."):
                resolved = self._resolve_relative(file_path, imported, repo_root)
                if resolved:
                    if resolved not in self._graph:
                        self._graph.add_node(resolved, label=Path(resolved).stem, type="file")
                    self._graph.add_edge(node_id, resolved)

        # NgRx store connections (Store<State> or select())
        if "Store<" in source or ".select(" in source or "dispatch(" in source:
            for ngrx_node in [n for n, d in self._graph.nodes(data=True) if d.get("type") in ("reducer", "selector")]:
                self._graph.add_edge(node_id, ngrx_node)

    def _resolve_relative(self, from_file: Path, import_path: str, repo_root: Path) -> Optional[str]:
        base = from_file.parent
        candidates = [
            base / (import_path + ".ts"),
            base / (import_path + "/index.ts"),
            base / import_path,
        ]
        for candidate in candidates:
            try:
                rel = candidate.resolve().relative_to(repo_root.resolve())
                return str(rel)
            except (ValueError, OSError):
                continue
        return None

    def get_affected_nodes(self, seed_nodes: list[str], max_depth: int = 3) -> dict[str, str]:
        """
        BFS from seed_nodes in both directions.
        Returns {node_id: "direct"|"transitive"} for all reachable nodes.
        """
        result: dict[str, str] = {}
        visited: set[str] = set()
        queue = [(n, 0) for n in seed_nodes if n in self._graph]

        while queue:
            node, depth = queue.pop(0)
            if node in visited:
                continue
            visited.add(node)
            classification = "direct" if depth == 1 else "transitive"
            if node not in [s for s in seed_nodes]:
                result[node] = classification

            if depth < max_depth:
                # Who depends on this node
                for predecessor in self._graph.predecessors(node):
                    queue.append((predecessor, depth + 1))
                # What this node depends on
                for successor in self._graph.successors(node):
                    queue.append((successor, depth + 1))

        return result

    def get_node_type(self, node_id: str) -> str:
        return self._graph.nodes.get(node_id, {}).get("type", "unknown")

    def to_json(self) -> str:
        data = nx.node_link_data(self._graph)
        return json.dumps(data, indent=2)

    def to_dot(self) -> str:
        return "\n".join(nx.generate_network_text(self._graph))

    @property
    def graph(self) -> nx.DiGraph:
        return self._graph
