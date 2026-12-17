# ADR-014: One yes per QA run, scenarios first, Word export

- Status: Accepted
- Date: 2026-12-15
- Source: Parth's feedback after a SauceDemo run in the guided chat ("constant y/n has to stop"; "plan the scenarios, list the cases, offer Excel or Word, then one permission to run")

**Decision.**

- **One yes per run.** Work the person has already chosen gets the Execute grant (clicking and typing) for that run on local and staging targets, so steps are not approved one by one. This covers designing cases, running approved cases, and a task the person picked or confirmed in the chat. `QAService.run_grants` adds it. Production targets never get it: they stay look-only (rule 8). Other permissions (write, modify, delete) are still asked.
- **The terminal prompt offers y / n / a.** "a" allows every later request of the same permission on the same site until the program ends.
- **QA in the chat goes scenarios, then cases, then the choice.** `/qa AREA` plans scenarios and writes cases only (each case has a `scenario`). The reply lists them by scenario with options: run all (★), save as Excel, save as Word, show steps. `/runall` approves the new drafts and runs them; picking it is the single permission.
- **Word export** (`python-docx`, listed for DOCX in blueprint section 12): `sentinel` writes a test case specification grouped by scenario (`reports/test-cases.docx`).
- **Failure causes are shown** after a run: what the tester saw for each case that did not pass, and what the replay re-check concluded (real bug, likely flaky, or page changed).

**Consequences.**

- Fewer interruptions, the same evidence and audit: every step is still recorded with its policy decision.
- `sentinel run` from the command line is unchanged: it still asks per step unless `--allow execute` is given.
- Older project databases get the new `scenario` column automatically on open.
