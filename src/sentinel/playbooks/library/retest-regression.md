---
title: Retest and regression picks
when: retest, re-test, regression, after fix, after the fix, fix verification, verify fix, bug is fixed, what else test, impact analysis, side effect, sanity
---
Retest = is this bug really gone? Regression = did the fix break something else? Do them in that order.
Retest:
1. Repeat the exact steps, data and role of the report. Same build or newer? Ask if it is not known.
2. Then one step around it: a similar value, another record, another role. Many fixes cure only the example in the report.
3. Check the good path still works, and that data saved while the bug was there is right now.
4. Still there? Say so, with what you saw. Gone, but something new is wrong? Close the old one and report a new one.
Regression picks, nearest first:
1. The page that was changed: its main path and its limits.
2. Pages that use the same data, form, total or status: list, details, report, export, the next person's page.
3. Other roles on that same page.
4. Cases that failed or found a bug here before, and flaky ones.
5. The few jobs that must never break: login, create, save, pay, and the main list.
How many: small fix, 5 to 10 cases. Shared part changed (login, menu, totals, permissions), all high priority cases. Before a release, all high plus the medium cases of changed areas.
Leave out cases with no link to the change, and say you left them out.
Use the saved case codes (TC-..) from the records when they fit. Never invent a code. Where there is no case, say what to write.
Shape of the answer: "Retest:" list, "Then check:" list with a reason each, "Can skip:" one line.
