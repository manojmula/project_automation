# Implementation Plan: Angular Banking Autonomous Bug Fixing Agent

---

## Overview

This document provides a step-by-step implementation plan to build the autonomous bug fixing agent described in PROJECT.md. The agent is fully local, GPU-accelerated, and covers the complete lifecycle from bug ingestion to validated pull request.

### How Many Bugs Does It Fix Per Run?

**One bug at a time — but with a queue.**

- The agent runs the full 12-phase pipeline per bug (RCA → fix → test → validate → report).
- When given multiple bugs, it processes them **sequentially** — one fully validated and branched before the next starts.
- This is by design: parallel fixes on the same codebase cause merge conflicts and make impact analysis unreliable.
- You can queue any number of bugs; the agent works through them unattended, one at a time.

### Git Workflow

For every bug, the agent:

1. Clones (or pulls latest from) the target repo using the configured Git URL
2. Checks out the `dev` branch and pulls latest: `git checkout dev && git pull`
3. Creates a new branch named: `bugfix/BUG-{id}-{short-slug-of-title}`
   - Example: `bugfix/BUG-4821-login-screen-crash-on-biometric`
   - Slug rules: lowercase, hyphens only, max 50 chars, derived from bug title
4. All code changes, patches, and test files are written to this branch only
5. The branch is **never merged or pushed** without explicit human confirmation

You will provide the Git repository URL in the config. The agent clones it locally and never pushes without your approval.

---

## Stage 0 – Infrastructure & Environment Setup

### 0.1 Hardware & OS Baseline
- [ ] Confirm RTX 5090 is recognized: `nvidia-smi`
- [ ] Install CUDA Toolkit 12.x and cuDNN
- [ ] Verify VRAM headroom for 480B distributed inference (`nvidia-smi --query-gpu=memory.free`)
- [ ] Install WSL2 (Ubuntu 22.04) if on Windows; configure GPU passthrough via `wsl --update`
- [ ] Set `ulimit -n 65536` and configure swap ≥ 64 GB for large model paging

### 0.2 Container & Runtime
- [ ] Install Docker Desktop with GPU support (`--gpus all` flag verified)
- [ ] Install `docker-compose` v2
- [ ] Install `nvidia-container-toolkit` and restart Docker daemon
- [ ] Create project root directory: `workflow-automation/`
- [ ] Initialize git repo: `git init`
- [ ] Create `.gitignore` (exclude model weights, `.env`, vector DBs, APK builds)

### 0.3 Python Environment
- [ ] Install Python 3.11 via `pyenv`
- [ ] Create virtualenv: `python -m venv .venv`
- [ ] Install core packages: `pip install langchain langgraph ollama openai anthropic httpx python-dotenv pydantic rich typer`
- [ ] Install dev tools: `pip install pytest pytest-asyncio black ruff mypy`

### 0.4 Node.js / Angular Toolchain
- [ ] Install Node.js 20 LTS via `nvm`
- [ ] Install Angular CLI: `npm install -g @angular/cli`
- [ ] Install Playwright: `npm install -g playwright && playwright install`
- [ ] Install Maestro CLI: `curl -Ls "https://get.maestro.mobile.dev" | bash`
- [ ] Install Appium: `npm install -g appium`
- [ ] Install Android SDK / ADB (via Android Studio CLI tools)

---

## Stage 0.5 – Git Repository Setup

### 0.5.1 Repository Configuration
- [ ] Add `GIT_REPO_URL` to `.env` — the remote URL provided by the user (SSH or HTTPS)
- [ ] Add `GIT_BASE_BRANCH` to `.env` — default: `dev`
- [ ] Add `GIT_LOCAL_CLONE_PATH` to `.env` — where the agent clones/keeps the repo locally (e.g. `~/repos/banking-app`)
- [ ] Add `GIT_REMOTE_NAME` to `.env` — default: `origin`

### 0.5.2 Repo Manager Module
- [ ] Create `src/git/repo_manager.py`
- [ ] Implement `clone_or_update(repo_url, local_path)`:
  - If not cloned yet: `git clone <repo_url> <local_path>`
  - If already cloned: `git fetch origin && git checkout dev && git pull origin dev`
- [ ] Implement `create_bug_branch(bug_id, bug_title) -> str`:
  - Slugify title: lowercase, strip special chars, replace spaces with hyphens, truncate to 50 chars
  - Branch name format: `bugfix/BUG-{bug_id}-{slug}`
  - Example: `bugfix/BUG-4821-login-screen-crash-on-biometric`
  - Run: `git checkout dev && git pull origin dev && git checkout -b <branch-name>`
  - Return the branch name
- [ ] Implement `get_current_branch() -> str`
- [ ] Implement `has_uncommitted_changes() -> bool`
- [ ] Implement `reset_to_dev()` — safe abort: checkout dev, delete bug branch if no PR exists
- [ ] Implement `generate_patch(branch_name) -> Path` — `git diff dev...{branch} > output/BUG-{id}/fix.patch`
- [ ] Implement `push_branch(branch_name)` — **only callable after human confirmation flag is set**

### 0.5.3 Branch Naming Rules
- [ ] Create `src/git/branch_namer.py`
- [ ] Input: `bug_id: str`, `bug_title: str`
- [ ] Steps:
  1. Lowercase the title
  2. Remove characters that are not alphanumeric or spaces
  3. Replace spaces with hyphens
  4. Collapse multiple hyphens into one
  5. Strip leading/trailing hyphens
  6. Truncate slug to 50 characters (break at word boundary)
  7. Return: `bugfix/BUG-{bug_id}-{slug}`
- [ ] Handle edge cases: empty title, non-ASCII titles (transliterate), duplicate branch names (append `-v2`)
- [ ] Write `tests/test_branch_namer.py` covering: normal title, special chars, non-ASCII, very long title, duplicate

### 0.5.4 Worktree Strategy
- [ ] Use `git worktree add` to create an isolated working copy per bug:
  - `git worktree add ../banking-app-BUG-{id} bugfix/BUG-{id}-{slug}`
- [ ] All file reads, test runs, and builds happen inside the worktree path
- [ ] Main clone remains on `dev` and is never modified by the agent
- [ ] Clean up worktree after successful branch push or on abort: `git worktree remove`
- [ ] Write `tests/test_repo_manager.py` with a temporary local git repo as fixture

### 0.5.5 Git Credential Handling
- [ ] Support SSH key auth (preferred): agent uses the system SSH agent
- [ ] Support HTTPS with token: store token in `.env` as `GIT_TOKEN`, never log it
- [ ] Validate connectivity on startup: `git ls-remote <repo_url>` must succeed before any bug processing
- [ ] If credential fails: halt immediately with clear error message, do not retry silently

---

## Stage 1 – Local AI Stack

### 1.1 Ollama Setup
- [ ] Install Ollama: `curl -fsSL https://ollama.com/install.sh | sh`
- [ ] Pull primary model: `ollama pull qwen2.5-coder:72b` (use as proxy until 480B is available)
- [ ] Pull fallback models:
  - [ ] `ollama pull deepseek-coder-v2`
  - [ ] `ollama pull codestral`
  - [ ] `ollama pull llama3.3`
- [ ] Verify GPU acceleration: `ollama run qwen2.5-coder:72b "hello"` and confirm GPU usage in `nvidia-smi`
- [ ] Configure Ollama environment: set `OLLAMA_NUM_GPU=99`, `OLLAMA_KEEP_ALIVE=24h`

### 1.2 Distributed Inference for 480B (Optional / Advanced)
- [ ] Evaluate `llama.cpp` server with `--n-gpu-layers -1` for full GPU offload
- [ ] Evaluate `exllama2` or `vLLM` for throughput
- [ ] If multiple GPUs: configure tensor parallelism (`--tensor-parallel-size`)
- [ ] Benchmark: tokens/sec for typical 4096-token prompt; target ≥ 20 tok/s

### 1.3 Embedding Model
- [ ] Pull BGE-M3 via Ollama: `ollama pull bge-m3`
- [ ] Test embedding endpoint: `POST /api/embeddings` returns 1024-dim vector

### 1.4 Vector Database
- [ ] Choose: **Qdrant** (Docker) or **ChromaDB** (embedded)
- [ ] Start Qdrant: `docker run -p 6333:6333 qdrant/qdrant`
- [ ] Create collections: `bug_knowledge`, `codebase_index`, `test_results`
- [ ] Write Python wrapper: `src/vector_store/client.py` with `upsert`, `search`, `delete` methods

### 1.5 LLM Gateway
- [ ] Create `src/llm/gateway.py` — unified interface wrapping Ollama API
- [ ] Implement model fallback chain: try primary → fallback → error
- [ ] Add streaming support for long outputs
- [ ] Add token counting and context window guard (abort if >90% context used)
- [ ] Write unit tests: `tests/test_llm_gateway.py`

---

## Stage 2 – Bugzilla Integration

### 2.1 Bugzilla API Client
- [ ] Create `src/bugzilla/client.py`
- [ ] Implement authentication (API key + username/password)
- [ ] Implement `get_assigned_bugs(user, project, sprint=None, release=None)` — filters: OPEN, REOPENED, HIGH priority, security, regression
- [ ] Implement `get_bug_detail(bug_id)` — full metadata, comments, attachments
- [ ] Implement `download_attachment(attachment_id, output_dir)` — screenshots, videos, logs
- [ ] Add retry logic with exponential backoff
- [ ] Write integration tests against a mock Bugzilla server (use `responses` library)

### 2.2 Bug Data Model
- [ ] Create `src/models/bug.py` using Pydantic v2:
  ```
  BugReport:
    id, title, description, comments, attachments,
    priority, severity, status, reporter, assignee,
    created_at, updated_at, sprint, release,
    browser, os, api_version, reproduction_steps,
    business_impact, regulatory_impact, security_impact
  ```
- [ ] Create `src/models/attachment.py`: `AttachmentType` enum (screenshot, video, log, network_trace)

### 2.3 Local Bug Storage
- [ ] Create `src/storage/bug_store.py` — SQLite-backed store via `sqlite3` or `SQLModel`
- [ ] Schema: `bugs`, `attachments`, `analysis_results`, `fix_attempts`, `test_runs`
- [ ] Implement `save_bug`, `get_bug`, `list_bugs`, `update_bug_status`
- [ ] Store attachments under `data/bugs/{bug_id}/attachments/`

### 2.4 Bug Ingestion CLI
- [ ] Create `cli/ingest.py` using `typer`
- [ ] Command: `python -m cli.ingest --bugzilla-url ... --username ... --project ... --sprint ...`
- [ ] Output: summary table of ingested bugs with priority/severity
- [ ] Write `tests/test_bug_ingestion.py`

---

## Stage 3 – Codebase Indexing

### 3.1 AST-Based Code Indexer
- [ ] Create `src/indexer/ast_indexer.py`
- [ ] Use `tree-sitter` with TypeScript grammar for Angular/TS parsing
- [ ] Index: components, services, guards, interceptors, pipes, directives, reducers, effects, selectors
- [ ] Extract: file path, symbol name, symbol type, line range, dependencies (imports)
- [ ] Store index in Qdrant collection `codebase_index` with embeddings

### 3.2 Dependency Graph Builder
- [ ] Create `src/indexer/dep_graph.py`
- [ ] Parse `tsconfig.json` and `angular.json` for module/path mappings
- [ ] Build directed graph using `networkx`:
  - Nodes: Angular modules, components, services
  - Edges: import relationships, NgRx store connections, route registrations
- [ ] Export graph as JSON and DOT format for visualization
- [ ] Write `tests/test_dep_graph.py`

### 3.3 Semantic Code Search
- [ ] Create `src/search/code_search.py`
- [ ] Implement `search_by_description(query, top_k=10)` — embedding-based
- [ ] Implement `search_by_symbol(name)` — exact AST lookup
- [ ] Implement `search_by_file_pattern(glob)` — filesystem glob
- [ ] Write `tests/test_code_search.py`

---

## Stage 4 – Phase 1: Requirement Understanding Agent

### 4.1 Bug Analyzer Agent
- [ ] Create `src/agents/requirement_agent.py`
- [ ] Input: `BugReport` model
- [ ] Analyze: title, description, comments, attachments using LLM
- [ ] Extract structured output:
  - `expected_behavior`
  - `actual_behavior`
  - `reproduction_steps` (numbered list)
  - `business_impact` (Low/Medium/High/Critical)
  - `severity` (1–5)
  - `regulatory_impact` (bool + description)
  - `security_impact` (bool + OWASP category)

### 4.2 Missing Information Detector
- [ ] Create `src/agents/clarification_agent.py`
- [ ] Define required fields checklist per bug type (UI, API, security, performance)
- [ ] If any required field is missing or ambiguous: generate precise questions
- [ ] Output: `ClarificationRequest` model with questions list
- [ ] **Never** proceed to Phase 2 while `ClarificationRequest` is non-empty

### 4.3 Attachment Processor
- [ ] Create `src/processors/attachment_processor.py`
- [ ] Screenshots: use vision capability (LLaVA or Qwen-VL via Ollama) to extract UI state description
- [ ] Log files: parse with regex for stack traces, HTTP errors, Angular error codes
- [ ] Network traces (HAR): parse request/response pairs, flag 4xx/5xx, contract mismatches
- [ ] Write `tests/test_attachment_processor.py`

---

## Stage 5 – Phase 2: Root Cause Analysis Agent

### 5.1 RCA Orchestrator
- [ ] Create `src/agents/rca_agent.py`
- [ ] Input: analyzed `BugReport` + codebase index
- [ ] Run sub-analyzers in sequence; collect findings

### 5.2 Frontend Analyzer
- [ ] Create `src/analyzers/frontend_analyzer.py`
- [ ] Analyze: components, services, guards, interceptors, pipes, directives
- [ ] Analyze: NgRx store (reducers, effects, selectors)
- [ ] Analyze: RxJS chains for subscription leaks, unhandled errors
- [ ] Analyze: routing, lazy loading, dynamic forms
- [ ] Produce: `FrontendFindings` with file+line references

### 5.3 Backend Integration Analyzer
- [ ] Create `src/analyzers/api_analyzer.py`
- [ ] Parse API request/response from attachments or reproduction script
- [ ] Compare DTOs against TypeScript interface definitions
- [ ] Detect: missing fields, type mismatches, null vs undefined, date format issues
- [ ] Produce: `ApiFindings`

### 5.4 Performance Analyzer
- [ ] Create `src/analyzers/performance_analyzer.py`
- [ ] Detect: `ChangeDetectionStrategy.Default` where `OnPush` is needed
- [ ] Detect: subscriptions without `takeUntil` / `async` pipe
- [ ] Detect: nested subscriptions (`.subscribe()` inside `.subscribe()`)
- [ ] Detect: large `ngOnChanges` without memoization
- [ ] Produce: `PerformanceFindings`

### 5.5 Security Analyzer
- [ ] Create `src/analyzers/security_analyzer.py`
- [ ] Detect: `[innerHTML]` without `DomSanitizer`
- [ ] Detect: `bypassSecurityTrust*` usage
- [ ] Detect: hardcoded tokens or secrets in source
- [ ] Detect: missing route guards on sensitive routes
- [ ] Produce: `SecurityFindings`

### 5.6 RCA Report Generator
- [ ] Aggregate all findings into `RootCauseReport`:
  - Problem Summary
  - Reproduction Steps
  - Root Cause (specific file + line)
  - Affected Modules
  - Risk Level (Low/Medium/High/Critical)
  - Confidence Score (0–100%)
- [ ] Persist report to local storage
- [ ] Write `tests/test_rca_agent.py`

---

## Stage 6 – Phase 3: Impact Analysis Agent

### 6.1 Impact Analyzer
- [ ] Create `src/agents/impact_agent.py`
- [ ] Input: `RootCauseReport` + dependency graph
- [ ] Traverse dependency graph from affected nodes (BFS/DFS)
- [ ] Classify each affected node: Direct / Transitive / Potential

### 6.2 Impact Report Generator
- [ ] Generate `ImpactReport`:
  - Affected Screens (route → component mapping)
  - Affected NgRx Store slices
  - Affected API endpoints
  - Mobile / Capacitor plugin impact
  - Auth/AuthZ impact flag
  - Accessibility impact flag
  - Localization impact flag
  - Regression Probability (Low/Medium/High)
- [ ] Write `tests/test_impact_agent.py`

---

## Stage 7 – Phase 4: Fix Design Agent

### 7.1 Solution Generator
- [ ] Create `src/agents/fix_design_agent.py`
- [ ] Generate exactly 3 solutions:
  - **Solution A**: Lowest risk (minimal change surface)
  - **Solution B**: Best architecture (SOLID, clean, testable)
  - **Solution C**: Quick patch (hotfix, flag for future refactor)

### 7.2 Solution Scorer
- [ ] Score each solution on 5 axes (1–10):
  - Complexity
  - Risk
  - Maintainability
  - Performance impact
  - Security impact
- [ ] Compute weighted total score
- [ ] Select best solution with justification
- [ ] Require LLM to output structured JSON for scores (validated by Pydantic)
- [ ] Write `tests/test_fix_design_agent.py`

---

## Stage 8 – Phase 5: Code Fix Agent

### 8.1 Code Generator
- [ ] Create `src/agents/code_fix_agent.py`
- [ ] Input: `SelectedSolution` + relevant source files (retrieved via code search)
- [ ] Enforce constraints via system prompt:
  - No `any` types
  - No code duplication
  - Reactive programming patterns
  - Angular best practices
  - SOLID principles

### 8.2 Diff Generator
- [ ] Generate unified diff for each changed file
- [ ] Validate diff applies cleanly to current branch: `git apply --check`
- [ ] Store: changed file list, diff, rollback patch

### 8.3 Git Patch Generator
- [ ] Create `src/git/patch_generator.py`
- [ ] Generate: `git patch` file per bug fix
- [ ] Apply patch to a temporary git worktree (never to main working tree)
- [ ] Generate code review summary (what changed, why, what was avoided)
- [ ] Write `tests/test_code_fix_agent.py`

---

## Stage 9 – Phase 6: Unit Test Generator

### 9.1 Test Generator Agent
- [ ] Create `src/agents/unit_test_agent.py`
- [ ] For each changed file, generate Jest/Jasmine spec file
- [ ] Cover:
  - Happy paths
  - Error paths
  - Edge cases (null, undefined, empty arrays, boundary values)
  - Race conditions (fakeAsync + tick)
  - Timeout cases
  - Security cases (XSS input, injection attempts)
- [ ] Target: 100% branch coverage for changed code

### 9.2 Test Runner
- [ ] Create `src/runners/unit_test_runner.py`
- [ ] Run: `ng test --watch=false --code-coverage` in worktree
- [ ] Parse coverage report (LCOV format)
- [ ] Fail if coverage < 100% on changed files
- [ ] Capture failing test names + error messages
- [ ] Write `tests/test_unit_test_runner.py`

---

## Stage 10 – Phase 7: E2E Test Generator

### 10.1 Playwright Test Generator
- [ ] Create `src/agents/e2e_test_agent.py`
- [ ] Generate Playwright TypeScript test file per bug scenario
- [ ] Cover standard banking flows:
  - Login / Logout
  - Dashboard
  - Fund transfer
  - Approvals
  - Statements
  - User management
  - Error states

### 10.2 E2E Runner
- [ ] Create `src/runners/e2e_runner.py`
- [ ] Start Angular dev server in worktree: `ng serve --port 4201`
- [ ] Run: `playwright test --reporter=json`
- [ ] Parse results: passed, failed, flaky
- [ ] Capture screenshots on failure
- [ ] Write `tests/test_e2e_runner.py`

---

## Stage 11 – Phase 8: Visual Regression Testing

### 11.1 Visual Test Setup
- [ ] Create `src/runners/visual_runner.py`
- [ ] Use Playwright's `toHaveScreenshot()` for baseline comparison
- [ ] Capture baseline on clean branch before applying patch
- [ ] Capture post-fix screenshots after applying patch
- [ ] Compare at 3 viewport sizes: 1920×1080, 768×1024, 375×812

### 11.2 Diff Analysis
- [ ] Integrate `pixelmatch` or Playwright built-in visual diff
- [ ] Flag: layout shift > 2px, overflow artifacts, missing controls, font rendering diff
- [ ] Generate HTML report with side-by-side comparison
- [ ] Write `tests/test_visual_runner.py`

---

## Stage 12 – Phase 9: Mobile APK Validation

### 12.1 APK Build
- [ ] Create `src/runners/apk_builder.py`
- [ ] Run: `npx cap sync android` then `./gradlew assembleDebug`
- [ ] Validate build succeeds; capture build logs
- [ ] Output APK path for test runners

### 12.2 Maestro Tests
- [ ] Create `src/runners/maestro_runner.py`
- [ ] Generate Maestro YAML flows for:
  - Login / Logout
  - Navigation / Deep links
  - Authentication flows (biometrics stub)
- [ ] Run: `maestro test flows/` against emulator or connected device
- [ ] Parse results: passed / failed / crashed

### 12.3 Appium Tests
- [ ] Create `src/runners/appium_runner.py`
- [ ] Generate Appium Python scripts for functional flows
- [ ] Target Android API levels: 31 (12), 33 (13), 34 (14), 35 (15)
- [ ] Run on local AVD emulators (created via `avdmanager`)
- [ ] Write `tests/test_mobile_runners.py`

---

## Stage 13 – Phase 10: Security Validation

### 13.1 Static Analysis
- [ ] Create `src/runners/security_runner.py`
- [ ] Run Semgrep: `semgrep --config=auto --json src/`
- [ ] Run ESLint security plugin: `eslint --ext .ts src/ --plugin security`
- [ ] Run `npm audit --json` for dependency CVEs
- [ ] Run `trufflehog filesystem .` for secret detection

### 13.2 OWASP Validation
- [ ] Check findings against OWASP Top 10 for Angular:
  - A01 Broken Access Control (route guards)
  - A03 Injection (template injection, XSS)
  - A07 Auth failures (token storage, session)
- [ ] Block promotion if any High/Critical findings exist
- [ ] Write `tests/test_security_runner.py`

---

## Stage 14 – Phase 11: Performance Validation

### 14.1 Bundle Analysis
- [ ] Create `src/runners/performance_runner.py`
- [ ] Build before fix: `ng build --stats-json` → save `stats-before.json`
- [ ] Build after fix: `ng build --stats-json` → save `stats-after.json`
- [ ] Compare total bundle size delta
- [ ] Block if delta > +2%

### 14.2 Runtime Metrics
- [ ] Use Playwright to measure:
  - First Contentful Paint (FCP)
  - Time to Interactive (TTI)
  - Largest Contentful Paint (LCP)
- [ ] Compare before vs after
- [ ] Block if any metric degrades > 5%
- [ ] Write `tests/test_performance_runner.py`

---

## Stage 15 – Phase 12: Autonomous Verification Loop

### 15.1 Orchestrator
- [ ] Create `src/orchestrator/verification_loop.py`
- [ ] Implement loop (max 20 iterations):
  1. Apply patch to worktree (branch: `bugfix/BUG-{id}-{slug}`)
  2. Run build (`ng build`)
  3. Run unit tests
  4. Run E2E tests
  5. Run visual tests
  6. Run security scan
  7. Run performance check
  8. If any step fails → analyze failure → fix → re-patch → increment counter
  9. If counter == 20 → halt, escalate to human, leave branch in current state
  10. If all pass → proceed to deliverables

### 15.3 Bug Queue Manager
- [ ] Create `src/orchestrator/bug_queue.py`
- [ ] Implement `enqueue(bug_ids: list[str])` — add bugs to local SQLite queue
- [ ] Implement `next_bug() -> BugReport | None` — FIFO, skip bugs already in-progress
- [ ] Implement `run_queue()` — loop: pick next → run full pipeline → mark done → pick next
- [ ] One bug processed at a time; do not start next until current branch is validated
- [ ] On failure after 20 loops: mark bug as `NEEDS_HUMAN`, skip to next bug in queue
- [ ] Print live status table using `rich` as each bug progresses through phases

### 15.2 Failure Analyzer
- [ ] Create `src/agents/failure_analyzer.py`
- [ ] Input: failure output from any runner
- [ ] Output: root cause of test failure + suggested fix
- [ ] Distinguish: fix-induced failures vs pre-existing failures
- [ ] Write `tests/test_verification_loop.py`

---

## Stage 16 – Deliverables Generator

### 16.1 Report Generator
- [ ] Create `src/reporters/report_generator.py`
- [ ] Generate Markdown reports for each section:
  - [ ] Executive Summary
  - [ ] Root Cause Analysis
  - [ ] Impact Analysis
  - [ ] Proposed Solution (all 3 options + selected)
  - [ ] Code Changes (diff + file list)
  - [ ] Unit Test Report (coverage table)
  - [ ] E2E Report (scenario results)
  - [ ] Visual Test Report (diff images embedded)
  - [ ] Mobile Validation Report
  - [ ] Security Report (findings table)
  - [ ] Performance Report (before/after table)
  - [ ] Final Recommendation
  - [ ] Git Commit Message
  - [ ] Pull Request Description

### 16.2 Output Structure
- [ ] Output per bug to: `output/BUG-{id}/`
- [ ] Include: `report.md`, `patch.diff`, `test-results/`, `screenshots/`

---

## Stage 17 – CLI & Orchestration

### 17.1 Main CLI
- [ ] Create `cli/main.py` with `typer` app
- [ ] Commands:
  - `setup --repo-url <url>` — clone repo, validate credentials, index codebase (first-time setup)
  - `ingest` — fetch bugs from Bugzilla and store locally
  - `analyze <bug-id>` — run Phases 1–3 (requirement → RCA → impact), no code changes
  - `fix <bug-id>` — run Phases 4–5 (design + code fix), creates `bugfix/BUG-{id}-{slug}` branch from `dev`
  - `validate <bug-id>` — run Phases 6–12 (all test + security + perf runners)
  - `report <bug-id>` — generate all deliverable reports
  - `run <bug-id>` — full autonomous pipeline: analyze → fix → validate → report
  - `run --all` — queue all open ingested bugs and process one at a time
  - `run --sprint <name>` — queue all bugs for a sprint
  - `status` — list all bugs with their pipeline stage and branch name
  - `push <bug-id>` — push branch to remote **after human reviews and confirms**
  - `abort <bug-id>` — discard worktree and delete local branch for a bug
  - `index` — re-index codebase after pulling latest `dev`

### 17.2 Configuration
- [ ] Create `config/settings.yaml`:
  - Bugzilla credentials (loaded from `.env`)
  - LLM model names and endpoints
  - Vector DB connection
  - Angular project path
  - Test thresholds (bundle delta, performance delta)
  - Git settings: repo URL, base branch, local clone path
- [ ] Create `.env.example` with all required variables:
  ```
  # Bugzilla
  BUGZILLA_URL=https://bugs.yourcompany.internal
  BUGZILLA_USERNAME=
  BUGZILLA_PASSWORD=
  BUGZILLA_PROJECT=
  BUGZILLA_ASSIGNED_USER=

  # Git Repository
  GIT_REPO_URL=                    # SSH or HTTPS URL — you provide this
  GIT_BASE_BRANCH=dev
  GIT_LOCAL_CLONE_PATH=~/repos/banking-app
  GIT_REMOTE_NAME=origin
  GIT_TOKEN=                       # only needed for HTTPS auth

  # LLM
  OLLAMA_BASE_URL=http://localhost:11434
  PRIMARY_MODEL=qwen2.5-coder:72b
  EMBEDDING_MODEL=bge-m3

  # Vector DB
  QDRANT_URL=http://localhost:6333

  # Thresholds
  MAX_BUNDLE_DELTA_PERCENT=2
  MAX_PERF_DEGRADATION_PERCENT=5
  MAX_VERIFICATION_LOOPS=20
  ```
- [ ] Validate config on startup with Pydantic `BaseSettings`
- [ ] On first run: prompt user for `GIT_REPO_URL` if not set and save to `.env`

### 17.3 Logging & Audit Trail
- [ ] Use `loguru` for structured logging
- [ ] Log every agent decision with input/output to `logs/audit/{bug-id}.jsonl`
- [ ] Log every file modification attempt
- [ ] Never modify files outside the designated worktree

---

## Stage 18 – Safety & Guardrails

- [ ] Implement hard block: agent cannot `git commit` or `git push` without human confirmation
- [ ] Implement file write guard: only allow writes inside designated worktree path
- [ ] Implement secret scanner: block if generated code contains patterns matching secret regex
- [ ] Implement dry-run mode: simulate all steps without writing files
- [ ] Add `--confirm` flag requirement for any destructive operation
- [ ] Write `tests/test_safety_guards.py`

---

## Stage 19 – Testing the Agent Itself

- [ ] Create `tests/fixtures/sample_bugs/` — 5 representative bug fixtures (UI, API, security, performance, regression)
- [ ] Create mock Angular project under `tests/fixtures/angular_app/`
- [ ] Write integration test: full pipeline run on each fixture bug
- [ ] Assert: report generated, patch applies cleanly, no safety guard bypassed
- [ ] Set up pytest with `--cov` and enforce overall coverage ≥ 80%
- [ ] Create `Makefile` with targets: `test`, `lint`, `typecheck`, `format`

---

## Stage 20 – Documentation

- [ ] Create `README.md` with: architecture diagram, prerequisites, quickstart, CLI reference
- [ ] Create `docs/architecture.md`: agent pipeline diagram (ASCII or Mermaid)
- [ ] Create `docs/local-ai-setup.md`: GPU setup, model pull, benchmark guide
- [ ] Create `docs/bugzilla-setup.md`: API key creation, permissions required
- [ ] Create `docs/angular-integration.md`: how to point agent at a real Angular repo

---

## Project Directory Layout

```
workflow-automation/
├── cli/
│   ├── main.py
│   └── ingest.py
├── config/
│   └── settings.yaml
├── src/
│   ├── agents/
│   │   ├── requirement_agent.py
│   │   ├── clarification_agent.py
│   │   ├── rca_agent.py
│   │   ├── impact_agent.py
│   │   ├── fix_design_agent.py
│   │   ├── code_fix_agent.py
│   │   ├── unit_test_agent.py
│   │   ├── e2e_test_agent.py
│   │   └── failure_analyzer.py
│   ├── analyzers/
│   │   ├── frontend_analyzer.py
│   │   ├── api_analyzer.py
│   │   ├── performance_analyzer.py
│   │   └── security_analyzer.py
│   ├── bugzilla/
│   │   └── client.py
│   ├── git/
│   │   └── patch_generator.py
│   ├── indexer/
│   │   ├── ast_indexer.py
│   │   └── dep_graph.py
│   ├── llm/
│   │   └── gateway.py
│   ├── models/
│   │   ├── bug.py
│   │   └── attachment.py
│   ├── orchestrator/
│   │   └── verification_loop.py
│   ├── processors/
│   │   └── attachment_processor.py
│   ├── reporters/
│   │   └── report_generator.py
│   ├── runners/
│   │   ├── unit_test_runner.py
│   │   ├── e2e_runner.py
│   │   ├── visual_runner.py
│   │   ├── apk_builder.py
│   │   ├── maestro_runner.py
│   │   ├── appium_runner.py
│   │   ├── security_runner.py
│   │   └── performance_runner.py
│   ├── search/
│   │   └── code_search.py
│   ├── storage/
│   │   └── bug_store.py
│   └── vector_store/
│       └── client.py
├── tests/
│   ├── fixtures/
│   │   ├── sample_bugs/
│   │   └── angular_app/
│   └── test_*.py
├── output/         # generated per-bug reports (git-ignored)
├── data/           # local bug data and attachments (git-ignored)
├── logs/           # audit trail (git-ignored)
├── .env.example
├── Makefile
├── PROJECT.md
├── IMPLEMENTATION_PLAN.md
└── pyproject.toml
```

---

## Implementation Order (Recommended)

| Priority | Stage | Why |
|----------|-------|-----|
| 1 | Stage 0 — Infrastructure | Everything depends on this |
| 2 | Stage 0.5 — Git Repo Setup | Must exist before any code work; `dev` branch is the base for all fixes |
| 3 | Stage 1 — Local AI Stack | Core intelligence layer |
| 4 | Stage 2 — Bugzilla Client | Bug ingestion is the entry point |
| 5 | Stage 3 — Codebase Indexer | Index the cloned repo; needed by all analysis agents |
| 6 | Stage 4 — Requirement Agent | Phase 1 gate |
| 7 | Stage 5 — RCA Agent | Core diagnostic capability |
| 8 | Stage 6 — Impact Agent | Needed before any code change |
| 9 | Stage 8 — Code Fix Agent | First code generation; writes to `bugfix/BUG-{id}-{slug}` branch |
| 10 | Stage 9 — Unit Test Generator | Validates fix in worktree |
| 11 | Stage 7 — Fix Design Agent | Can be refined in parallel |
| 12 | Stage 13 — Security Validation | Early security gate |
| 13 | Stage 10 — E2E Generator | Broader validation |
| 14 | Stage 11 — Visual Testing | Polish |
| 15 | Stage 12 — Mobile Validation | Hardware-dependent |
| 16 | Stage 14 — Performance | Requires build baseline from `dev` |
| 17 | Stage 15 — Verification Loop + Queue | Ties everything together; add batch queue here |
| 18 | Stage 16 — Deliverables | Final output |
| 19 | Stage 17 — CLI | User interface including `setup --repo-url` |
| 20 | Stage 18 — Safety Guards | Must be done before pointing at real repo |
| 21 | Stage 19–20 — Tests + Docs | Ongoing throughout |

---

## Definition of Done

A bug is considered fully resolved when all of the following are true:

**Analysis**
- [ ] Requirement understanding complete with no open clarification questions
- [ ] Root cause identified with confidence score ≥ 80%
- [ ] Impact analysis complete with regression probability assessed

**Git Branch**
- [ ] `dev` branch pulled to latest before branch creation
- [ ] Branch created with name `bugfix/BUG-{id}-{slug}` from `dev`
- [ ] All changes isolated to this branch; `dev` is untouched
- [ ] `git worktree` used so main clone stays clean

**Code Quality**
- [ ] Fix implemented following Angular best practices (no `any`, no duplication)
- [ ] Git patch generated: `output/BUG-{id}/fix.patch`

**Validation**
- [ ] Unit test coverage ≥ 100% on changed files
- [ ] All E2E scenarios pass
- [ ] No visual regressions detected
- [ ] APK builds and all mobile flows pass
- [ ] Zero High/Critical security findings
- [ ] Bundle size delta ≤ +2%
- [ ] No performance degradation > 5%

**Deliverables**
- [ ] Full deliverable report generated under `output/BUG-{id}/`
- [ ] PR description generated (ready to paste)
- [ ] Git commit message generated

**Human Gate**
- [ ] Human has reviewed the report and patch
- [ ] `python -m cli.main push <bug-id>` run only after explicit human approval
- [ ] Branch pushed to remote; PR raised by human or via confirmed CLI command
