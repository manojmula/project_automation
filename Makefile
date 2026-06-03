.PHONY: install install-dev test lint typecheck format clean setup-local-ai

install:
	pip install -e .

install-dev:
	pip install -e ".[dev]"

test:
	pytest

test-fast:
	pytest -x --no-cov

lint:
	ruff check src/ cli/ tests/

format:
	black src/ cli/ tests/

typecheck:
	mypy src/ cli/

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; \
	find . -name "*.pyc" -delete; \
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage dist build

# ── Local AI stack helpers ────────────────────────────────────────────────────
pull-models:
	ollama pull qwen2.5-coder:72b
	ollama pull deepseek-coder-v2
	ollama pull codestral
	ollama pull llama3.3
	ollama pull bge-m3

start-qdrant:
	docker run -d --name qdrant -p 6333:6333 qdrant/qdrant

stop-qdrant:
	docker stop qdrant && docker rm qdrant

# ── First-time setup ─────────────────────────────────────────────────────────
bootstrap: install-dev
	cp -n .env.example .env || true
	@echo "Edit .env and fill in GIT_REPO_URL and Bugzilla credentials, then run:"
	@echo "  python -m cli.main setup"
