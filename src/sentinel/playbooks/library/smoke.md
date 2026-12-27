---
title: Smoke check of a new build
when: smoke, build ok, build is ok, build ready, build stable, is it working, quick check, health check, go live check, after deployment
---
Smoke testing answers one question: is this build worth testing? 10 to 15 minutes, wide and shallow.
1. The site or app opens, with no error page and no blank page.
2. Login works with a good password. Logout works.
3. Each main menu page opens and shows its data, not an endless spinner.
4. One main job works from start to end, only if test data may be saved here.
5. Search or open one record: the details match the list.
6. Look at failed calls (5xx) and console errors on the way.
Decide:
- Any of 1, 2 or 4 fails: the build is not ready. Stop, report it now, do not go on testing.
- Only small things fail: go on, and list them.
Smoke is not sanity: sanity is a deeper look at only the part that changed. It is not regression: that looks for old things that broke.
Do not test wrong values or limits in a smoke check.
Shape of the answer: "Ready to test" or "Not ready", the reason in one line, then what was checked, one line each.
