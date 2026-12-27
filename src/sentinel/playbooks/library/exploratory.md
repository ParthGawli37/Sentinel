---
title: Exploratory testing
when: exploratory, explore bugs, ad hoc testing, adhoc testing, monkey testing, find bugs, find defects, hunt bugs, look for bugs, break this, break the, try to break, bug hunting, test charter
---
1. Set one goal: "Explore AREA, to find RISK" (wrong data, lost data, wrong access, dead ends). Stay in that area.
2. Do the main job once, as a real user. Note what normal looks like: message, list, count, total.
3. Then change one thing at a time and compare with normal. Go through these:
   - Data: empty, only spaces, very long, special characters, 0, negative, duplicate.
   - Order: skip a step, go back, refresh in the middle, press Save twice, open it in two tabs.
   - State: edit, cancel, delete, then look for it again. Try an item that is already closed or paid.
   - Lists: search with no result, clear the search, sort, filter, last page, then open an item and come back.
   - Truth: does the saved value show the same in the list, the details, the total and after a refresh?
   - Words: does each message say what went wrong and what to do?
4. When something looks odd, stop and repeat it. Then find the smallest steps that still show it.
5. Bugs come in groups: after one bug, try the same mistake on the next field and the next page.
6. After each try, ask: what would a user lose here? That sets the severity.
7. Do not save, send, pay or delete anything unless the task allows it. Use test data only.
End with: what was tried, what was found, what was not reached.
