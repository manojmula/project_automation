from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from loguru import logger

from src.llm.gateway import LLMGateway
from src.vector_store.client import COLLECTION_CODEBASE_INDEX, VectorStoreClient


class CodeSearch:
    """
    Provides three search strategies:
      1. Semantic (embedding-based) — find code by description
      2. Symbol (exact AST lookup) — find class/function by name
      3. Pattern (glob + grep) — find files matching a shell pattern
    """

    def __init__(self, repo_path: Path) -> None:
        self._repo = repo_path
        self._store = VectorStoreClient()
        self._llm = LLMGateway()

    async def by_description(self, query: str, top_k: int = 10) -> list[dict[str, Any]]:
        """Embedding-based semantic search across all indexed symbols."""
        vector = await self._llm.embed(query)
        results = await self._store.search(COLLECTION_CODEBASE_INDEX, vector, top_k=top_k)
        logger.debug(f"Semantic search '{query[:60]}' → {len(results)} results")
        return results

    async def by_symbol(self, name: str) -> list[dict[str, Any]]:
        """Exact match on symbol_name field in the index."""
        results = await self._store.search(
            COLLECTION_CODEBASE_INDEX,
            query_vector=[0.0] * 1024,  # dummy — we use filter
            top_k=20,
            filter_payload={"symbol_name": name},
        )
        # Also do a grep fallback for unindexed symbols
        grep_results = self._grep_symbol(name)
        logger.debug(f"Symbol search '{name}' → {len(results)} indexed + {len(grep_results)} grep matches")
        return results + grep_results

    def by_glob(self, pattern: str) -> list[Path]:
        """Filesystem glob search from repo root."""
        matches = list(self._repo.glob(pattern))
        matches = [m for m in matches if "node_modules" not in str(m)]
        logger.debug(f"Glob '{pattern}' → {len(matches)} files")
        return matches

    def _grep_symbol(self, name: str) -> list[dict[str, Any]]:
        """grep for class/function name across .ts files."""
        result = subprocess.run(
            ["grep", "-rn", "--include=*.ts", f"class {name}\\|function {name}\\|const {name}", str(self._repo)],
            capture_output=True,
            text=True,
        )
        matches = []
        for line in result.stdout.splitlines():
            if "node_modules" in line:
                continue
            parts = line.split(":", 2)
            if len(parts) >= 2:
                matches.append({
                    "file_path": parts[0].replace(str(self._repo) + "/", ""),
                    "line_start": int(parts[1]) if parts[1].isdigit() else 0,
                    "symbol_name": name,
                    "symbol_type": "grep",
                    "score": 1.0,
                })
        return matches

    def read_file_range(self, file_path: str, line_start: int, line_end: int) -> str:
        """Read specific lines from a file in the repo."""
        full_path = self._repo / file_path
        if not full_path.exists():
            return ""
        lines = full_path.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(0, line_start - 1)
        end = min(len(lines), line_end)
        return "\n".join(lines[start:end])

    def read_full_file(self, file_path: str) -> str:
        full_path = self._repo / file_path
        if not full_path.exists():
            return ""
        return full_path.read_text(encoding="utf-8", errors="replace")
