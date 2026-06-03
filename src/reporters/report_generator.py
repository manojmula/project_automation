from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from src.agents.code_fix_agent import CodeFixResult
from src.models.bug import BugReport, FixDesignReport, ImpactReport, RootCauseReport


class ReportGenerator:
    """
    Generates all deliverable Markdown reports per bug fix.
    Output structure: output/BUG-{id}/report.md (and section files).
    """

    def generate(
        self,
        bug: BugReport,
        rca: RootCauseReport,
        impact: ImpactReport,
        design: FixDesignReport,
        fix_result: Optional[CodeFixResult],
        output_dir: Path,
    ) -> Path:
        output_dir.mkdir(parents=True, exist_ok=True)
        report = self._build_report(bug, rca, impact, design, fix_result)
        report_path = output_dir / "report.md"
        report_path.write_text(report, encoding="utf-8")

        # Write commit message separately
        if fix_result:
            (output_dir / "commit_message.txt").write_text(fix_result.commit_message, encoding="utf-8")

        return report_path

    def _build_report(
        self,
        bug: BugReport,
        rca: RootCauseReport,
        impact: ImpactReport,
        design: FixDesignReport,
        fix_result: Optional[CodeFixResult],
    ) -> str:
        now = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
        selected = design.selected
        sections = [
            self._executive_summary(bug, rca, impact, now),
            self._rca_section(rca),
            self._impact_section(impact),
            self._fix_design_section(design),
            self._code_changes_section(fix_result),
            self._security_section(rca),
            self._final_recommendation(bug, rca, impact, design),
            self._pr_description(bug, rca, impact, design, fix_result),
        ]
        return "\n\n---\n\n".join(sections)

    def _executive_summary(self, bug: BugReport, rca: RootCauseReport, impact: ImpactReport, timestamp: str) -> str:
        return f"""# Executive Summary — BUG-{bug.id}

**Generated:** {timestamp}
**Bug Title:** {bug.title}
**Priority:** {bug.priority.value if bug.priority else 'N/A'}  |  **Severity:** {bug.severity.value if bug.severity else 'N/A'}
**Branch:** `{bug.branch_name or 'not yet created'}`

## Problem
{rca.problem_summary}

## Business Impact
- Business: **{bug.business_impact.value if bug.business_impact else 'N/A'}**
- Regulatory: {'⚠️ YES — ' + bug.regulatory_impact_detail if bug.regulatory_impact else '✅ None'}
- Security: {'⚠️ YES — ' + bug.security_impact_detail if bug.security_impact else '✅ None'}
- Regression Probability: **{impact.regression_probability.value.upper()}**

## Root Cause (Summary)
{rca.root_cause}

*Confidence: {rca.confidence_score}% | Risk: {rca.risk_level.value.upper()}*"""

    def _rca_section(self, rca: RootCauseReport) -> str:
        frontend = "\n".join(f"- {f}" for f in rca.frontend_findings) or "None"
        api = "\n".join(f"- {f}" for f in rca.api_findings) or "None"
        perf = "\n".join(f"- {f}" for f in rca.performance_findings) or "None"
        sec = "\n".join(f"- {f}" for f in rca.security_findings) or "None"
        steps = "\n".join(f"{i+1}. {s}" for i, s in enumerate(rca.reproduction_steps))
        modules = "\n".join(f"- `{m}`" for m in rca.affected_modules)

        return f"""# Root Cause Analysis

**Root Cause:** {rca.root_cause}
**Location:** `{rca.root_cause_location}`
**Risk Level:** {rca.risk_level.value.upper()}
**Confidence:** {rca.confidence_score}%

## Reproduction Steps
{steps}

## Affected Modules
{modules}

## Findings

### Frontend
{frontend}

### API / Backend Integration
{api}

### Performance
{perf}

### Security
{sec}"""

    def _impact_section(self, impact: ImpactReport) -> str:
        screens = "\n".join(f"- {s}" for s in impact.affected_screens) or "- None identified"
        ngrx = "\n".join(f"- `{s}`" for s in impact.affected_ngrx_slices) or "- None"
        apis = "\n".join(f"- `{e}`" for e in impact.affected_api_endpoints) or "- None"

        return f"""# Impact Analysis

## Affected Screens
{screens}

## Affected NgRx Slices
{ngrx}

## Affected API Endpoints
{apis}

## Risk Flags
| Area | Impacted |
|------|----------|
| Mobile / Capacitor | {'⚠️ Yes' if impact.mobile_impact else '✅ No'} |
| Capacitor Plugins | {'⚠️ Yes' if impact.capacitor_plugin_impact else '✅ No'} |
| Authentication | {'⚠️ Yes' if impact.auth_impact else '✅ No'} |
| Accessibility | {'⚠️ Yes' if impact.accessibility_impact else '✅ No'} |
| Localization | {'⚠️ Yes' if impact.localization_impact else '✅ No'} |

**Regression Probability: {impact.regression_probability.value.upper()}**

## Dependency Graph Impact
- Direct: {len(impact.direct_affected_nodes)} nodes
- Transitive: {len(impact.transitive_affected_nodes)} nodes"""

    def _fix_design_section(self, design: FixDesignReport) -> str:
        solution_sections = []
        for s in design.solutions:
            pros = "\n".join(f"  - {p}" for p in s.pros)
            cons = "\n".join(f"  - {c}" for c in s.cons)
            solution_sections.append(
                f"""### Solution {s.label} — {s.name}
{s.description}

**Changes:** {s.changes_summary}

**Pros:**
{pros}

**Cons:**
{cons}

**Scores:** Complexity={s.score.complexity}/10 | Risk={s.score.risk}/10 | Maintainability={s.score.maintainability}/10 | Performance={s.score.performance}/10 | Security={s.score.security}/10
**Weighted Total: {s.score.weighted_total:.2f}/10**"""
            )

        selected = design.selected
        return f"""# Proposed Solutions

{''.join('\n\n'.join(solution_sections))}

## Selected Solution: {selected.label} — {selected.name}
**Rationale:** {design.selection_rationale}"""

    def _code_changes_section(self, fix_result: Optional[CodeFixResult]) -> str:
        if not fix_result:
            return "# Code Changes\n\nNot yet generated."

        files = "\n".join(f"- `{fc.file_path}` — {fc.change_description}" for fc in fix_result.changed_files)
        return f"""# Code Changes

## Changed Files ({len(fix_result.changed_files)})
{files}

## Code Review Notes
{fix_result.review_notes}

## Suggested Commit Message
```
{fix_result.commit_message}
```"""

    def _security_section(self, rca: RootCauseReport) -> str:
        findings = "\n".join(f"- {f}" for f in rca.security_findings) or "- No security findings"
        return f"""# Security Report

## Findings from RCA
{findings}

*Full static analysis results are in `output/BUG-{rca.bug_id}/security-results/`*"""

    def _final_recommendation(
        self,
        bug: BugReport,
        rca: RootCauseReport,
        impact: ImpactReport,
        design: FixDesignReport,
    ) -> str:
        selected = design.selected
        return f"""# Final Recommendation

**Fix BUG-{bug.id}** using **Solution {selected.label} — {selected.name}**.

Rationale: {design.selection_rationale}

## Verification Checklist
- [ ] Unit test coverage ≥ 100% on changed files
- [ ] All E2E scenarios pass
- [ ] No visual regressions
- [ ] APK builds successfully
- [ ] Zero High/Critical security findings
- [ ] Bundle delta ≤ +2%
- [ ] Performance degradation ≤ 5%

## Merge Instructions
1. Review `output/BUG-{bug.id}/fix.patch`
2. Review this report
3. If satisfied: `bugagent push {bug.id}`
4. Open a PR from `{bug.branch_name or 'bugfix/BUG-' + bug.id + '-...'}` → `{bug.project or 'dev'}`"""

    def _pr_description(
        self,
        bug: BugReport,
        rca: RootCauseReport,
        impact: ImpactReport,
        design: FixDesignReport,
        fix_result: Optional[CodeFixResult],
    ) -> str:
        screens = ", ".join(impact.affected_screens[:3]) or "N/A"
        files = "\n".join(f"- `{fc.file_path}`" for fc in (fix_result.changed_files if fix_result else []))
        selected = design.selected

        return f"""# Pull Request Description

## Summary
Fixes **BUG-{bug.id}: {bug.title}**

- **Root Cause:** {rca.root_cause[:200]}
- **Solution:** {selected.name} — {selected.changes_summary}
- **Affected Screens:** {screens}

## Changed Files
{files or '- See patch file'}

## Test Plan
- [ ] Unit tests pass with ≥ 100% coverage on changed files
- [ ] E2E tests pass on affected screens
- [ ] No visual regressions at desktop/tablet/mobile viewports
- [ ] Android APK builds and mobile flows pass
- [ ] Semgrep security scan: zero High/Critical findings
- [ ] Bundle size delta ≤ +2%

## Risk
Regression Probability: **{impact.regression_probability.value.upper()}**
{'⚠️ Auth impacted — test login/logout flows.' if impact.auth_impact else ''}
{'⚠️ Mobile impacted — test APK on Android 12–15.' if impact.mobile_impact else ''}

🤖 Generated by Banking Bug Agent"""
