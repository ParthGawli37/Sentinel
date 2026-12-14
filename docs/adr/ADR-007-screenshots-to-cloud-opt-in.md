# ADR-007: Screenshots go to cloud models only when a project opts in

- Status: Accepted
- Date: 2026-12-14
- Source: docs/blueprint.md, sections 4.6 and 10; "Decisions needed before Phase 0" item 6

**Decision.** By default, screenshots and other images are not sent to hosted model providers. A project profile enables it with `allow_cloud_images: true`. Text sent to models is redacted as described in blueprint section 4.6.

**Why.** Staging screens of real applications (TickBoxes included) can show company or personal data.

**Consequences.**

- Without the opt-in, the agent works from DOM, accessibility tree and text observations, which is also cheaper and more reliable.
- The `vision` role is disabled for a project that has not opted in.
