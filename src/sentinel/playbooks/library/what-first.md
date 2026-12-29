---
title: What to test first
when: what test first, test first, where start testing, what test today, change list, changes today, list of changes, release notes, new build, plan my day, plan my testing, prioritise testing, prioritize testing, what changed
gives: words
think: hard
---
1. Split the list into single changes. Say each one in plain words. If a line is unclear, keep it and mark it "ask the developer".
2. For each change ask three things:
   - Harm: what happens to users if it is broken? Money, lost data, login, privacy = high.
   - Chance: is it new, big, rushed, touching many pages, or in an area that already has bugs? = high.
   - Spread: which other pages use the same data, form or login? Those are the neighbours.
3. Order: high harm and high chance first, then high harm, then high chance, then the rest. Looks and wording go last.
4. First of all comes a 5 minute smoke check: login, the main page, and one main action. If it fails, stop and report. The build is not ready.
5. For each of the top changes give: the main check, one wrong-input check, and one neighbour to retest.
6. Use the records: open bugs, failing cases and saved test cases (TC codes) for these areas. Never invent a code.
7. Say what you would leave out today, and the risk of that.
Shape of the answer: "Smoke first:" one line. Then a numbered list, most important first, at most 7, each: the change, why it is there, what to check. Then "Can wait:" and "Ask the developer:". If no list was given, ask for it.
