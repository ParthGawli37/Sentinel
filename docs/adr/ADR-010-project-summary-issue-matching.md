# ADR-010: Project summary and matching issues across runs

- Status: Accepted
- Date: 2026-12-15
- Source: day 5 of the week-one plan (approved by Parth); needed for 24/7 runs

**Decision.** `sentinel summary` builds one report per project from stored task, step, finding and evidence records. A finding from one run is treated as the same issue as an earlier one when both are on the same page (the URL of the first screenshot the agent cited, else where the browser was) and their titles are at least 60% similar (`difflib` ratio on lower-cased words), or when titles are at least 85% similar on any page. Each issue is shown as:

- **new**: seen only in the latest run;
- **open**: seen in the latest run and an earlier one;
- **not seen**: seen before but not in the latest run.

Rejected findings are left out. The issue keeps the highest severity it was given and is shown as verified if any of its findings was verified.

**Why.** The model words a title a little differently each run, so exact matching would show every issue as new. A model-based matcher would make report numbers depend on a model call, which rule 6 forbids. A deterministic heuristic keeps the summary reproducible from data.

**Consequences.**

- Two similar bugs on one page can be merged; the per-run reports still list every finding separately.
- "Not seen" is reported as such, never as "fixed", because a run may not have covered that area.
- A stable finding fingerprint (for example a hash of page, element and error text) can replace the heuristic later without changing the report.
