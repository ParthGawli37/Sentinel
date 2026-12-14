# ADR-009: Per-app knowledge stored in project profiles ("learning" an app)

- Status: Accepted
- Date: 2026-12-14
- Source: owner's request that Sentinel work on any application and improve on it over time

**Decision.** Sentinel does not train or fine-tune models. It "learns" an application by storing what it discovers in that app's project workspace, and reusing it on later runs:

- an app map: screens or pages, how to reach them, and their main elements;
- locators and steps that worked, and ones that failed;
- known issues and previous findings;
- notes the user adds.

This knowledge is plain, versioned data (YAML or SQLite rows) in the project workspace, outside the repository. It is shown to the model as context for the planner and actor roles, and the user can read, edit or reset it.

**Why.** It makes Sentinel reusable for any app (TickBoxes web and APK are just two profiles) and measurably better on repeat runs, without the cost and risk of training models.

**Consequences.**

- Learned knowledge is evidence-backed: each entry records the run and evidence IDs it came from.
- Knowledge never overrides policy; a learned step still goes through `tools.invoke()`.
