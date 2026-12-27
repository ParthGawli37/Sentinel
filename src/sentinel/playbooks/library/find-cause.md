---
title: Narrowing a bug down
when: root cause, narrow down, cannot reproduce, can't reproduce, not reproducible, reproduce, intermittent, sometimes fails, random failure, flaky, why does it fail, works for me
---
Goal: the smallest steps that always show it, and which side it is on. Change only one thing at a time.
1. Repeat it with the exact same steps and data. Count: 3 of 3, or 1 of 5?
2. Then change one thing: another record, another role, another browser or a private window, another day or time, slower or faster steps.
3. Cut: leave out steps one by one until it stops happening. What is left is the report.
4. Which side? The call failed: server. The call was right but the page is wrong: page. Only one record: data. Only one role: permissions. Only the first time or after a while: session or cache. Only when quick: timing.
5. When did it start? Find the last version or day it worked, and what changed since.
Happens only sometimes? Look for: a double click, a slow answer, two people on one record, an expired session, midnight or month end, the order of tests, data left by another test.
For a failing automated test, first decide: a real bug, a changed page (locator), test data, or waiting too short. Do not just run it again until it is green.
Still cannot repeat it? Report it with what is known: time, user, record, screenshot, how often. Say "seen once". Do not close it silently.
Separate what you saw from what you think. Say "likely" for a cause nobody has proven.
