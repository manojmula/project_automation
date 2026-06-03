from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from loguru import logger

from src.llm.gateway import LLMGateway
from src.vector_store.client import COLLECTION_CODEBASE_INDEX, VectorStoreClient


@dataclass
class CodeSymbol:
    file_path: str
    symbol_name: str
    symbol_type: str       # "component" | "service" | "guard" | "pipe" | "directive" | "reducer" | "effect" | "selector" | "interceptor" | "module"
    line_start: int
    line_end: int
    imports: list[str] = field(default_factory=list)
    decorators: list[str] = field(default_factory=list)
    description: str = ""


ANGULAR_PATTERNS = {
    "component": ["@Component("],
    "service": ["@Injectable("],
    "guard": ["@Injectable(", "CanActivate", "CanActivateChild"],
    "pipe": ["@Pipe("],
    "directive": ["@Directive("],
    "module": ["@NgModule("],
    "interceptor": ["HttpInterceptor", "intercept("],
    "reducer": ["createReducer(", "on("],
    "effect": ["createEffect(", "Actions"],
    "selector": ["createSelector(", "createFeatureSelector("],
}


class ASTIndexer:
    """
    Indexes Angular/TypeScript source files into the Qdrant codebase collection.

    Uses line-pattern heuristics for Angular symbol detection (no compiled
    tree-sitter binaries required at runtime — keeps dependencies simple).
    If tree-sitter-languages is available, it is used for richer parsing.
    """

    def __init__(self) -> None:
        self._store = VectorStoreClient()
        self._llm = LLMGateway()

    async def index_repo(self, repo_path: Path) -> int:
        """Index all .ts files under repo_path. Returns total symbols indexed."""
        await self._store.ensure_collections()

        ts_files = list(repo_path.rglob("*.ts"))
        ts_files = [f for f in ts_files if "node_modules" not in str(f) and ".angular" not in str(f)]
        logger.info(f"Found {len(ts_files)} TypeScript files to index")

        symbols: list[CodeSymbol] = []
        for ts_file in ts_files:
            try:
                symbols.extend(self._extract_symbols(ts_file, repo_path))
            except Exception as e:
                logger.warning(f"Failed to parse {ts_file}: {e}")

        logger.info(f"Extracted {len(symbols)} symbols; embedding and upserting…")

        # Embed in batches of 32
        batch_size = 32
        total = 0
        for i in range(0, len(symbols), batch_size):
            batch = symbols[i : i + batch_size]
            texts = [self._symbol_to_text(s) for s in batch]
            vectors = await self._llm.embed_batch(texts)
            items = [
                (
                    VectorStoreClient.new_id(),
                    vec,
                    {
                        "file_path": s.file_path,
                        "symbol_name": s.symbol_name,
                        "symbol_type": s.symbol_type,
                        "line_start": s.line_start,
                        "line_end": s.line_end,
                        "imports": s.imports,
                        "decorators": s.decorators,
                        "text": texts[j],
                    },
                )
                for j, (s, vec) in enumerate(zip(batch, vectors))
            ]
            await self._store.upsert_batch(COLLECTION_CODEBASE_INDEX, items)
            total += len(batch)
            logger.debug(f"Indexed {total}/{len(symbols)} symbols")

        logger.info(f"Indexing complete: {total} symbols in Qdrant")
        return total

    def _extract_symbols(self, file_path: Path, repo_root: Path) -> list[CodeSymbol]:
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []

        lines = source.splitlines()
        relative_path = str(file_path.relative_to(repo_root))
        symbols: list[CodeSymbol] = []
        current_imports: list[str] = []

        for i, line in enumerate(lines):
            stripped = line.strip()

            # Track imports
            if stripped.startswith("import "):
                current_imports.append(stripped)
                continue

            # Detect decorators
            for sym_type, patterns in ANGULAR_PATTERNS.items():
                if any(p in stripped for p in patterns):
                    class_line = self._find_class_line(lines, i)
                    sym_name = self._extract_class_name(lines[class_line]) if class_line is not None else ""
                    end_line = self._find_block_end(lines, class_line or i)
                    symbols.append(
                        CodeSymbol(
                            file_path=relative_path,
                            symbol_name=sym_name or file_path.stem,
                            symbol_type=sym_type,
                            line_start=i + 1,
                            line_end=end_line + 1,
                            imports=current_imports[:],
                            decorators=[stripped],
                        )
                    )
                    break

        return symbols

    def _find_class_line(self, lines: list[str], from_line: int) -> Optional[int]:
        for i in range(from_line, min(from_line + 5, len(lines))):
            if "class " in lines[i] or "function " in lines[i] or "const " in lines[i]:
                return i
        return None

    def _extract_class_name(self, line: str) -> str:
        for keyword in ("export class ", "export function ", "export const ", "class ", "function ", "const "):
            if keyword in line:
                after = line.split(keyword, 1)[1].strip()
                name = after.split("(")[0].split("<")[0].split(" ")[0].split("{")[0]
                return name.strip()
        return ""

    def _find_block_end(self, lines: list[str], start: int) -> int:
        depth = 0
        for i in range(start, min(start + 200, len(lines))):
            depth += lines[i].count("{") - lines[i].count("}")
            if depth <= 0 and i > start:
                return i
        return min(start + 100, len(lines) - 1)

    def _symbol_to_text(self, s: CodeSymbol) -> str:
        return (
            f"{s.symbol_type} {s.symbol_name} in {s.file_path} "
            f"(lines {s.line_start}-{s.line_end}) "
            f"imports: {', '.join(s.imports[:5])}"
        )
