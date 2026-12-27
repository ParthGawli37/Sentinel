---
title: Test design (boundaries, groups, states)
when: boundary, boundaries, boundary value, equivalence, partition, decision table, state transition, pairwise, test design, test technique, test ideas, test scenarios, edge case, corner case, negative test, negative case, what values, which values, combinations
---
Pick the method that fits the rule:
- Groups (equivalence): values the app treats the same form one group. Test one from each valid group and one from each wrong group. Only one wrong value per test, so you know which one was refused.
- Boundaries: for a range, test just below, on, and just above each end. For 18 to 60: 17, 18, 19 and 59, 60, 61. For text length and for number of items do the same: 0, 1, maximum, maximum + 1.
- Decision table: when two or more conditions decide the result, write one line per combination with its result. Drop lines that cannot happen.
- States: when an item has a status (draft, sent, approved, paid), list the allowed moves. Test each allowed move once, then try moves that must be refused, such as editing an approved one.
- Pairs: many settings together (browser, role, type)? Cover every pair of values once, not every combination.
- Error guess: empty, spaces around, duplicate, old date, double click, lost connection, expired session.
Rules:
1. The limit must come from the page, the records or the person. If nobody told you the limit, ask or say "limit not known". Never invent one.
2. Every value needs its expected result: accepted, or refused with which message.
3. Stop when a new test would only repeat a group already covered.
Shape of the answer: the method in one line, then a list "value: expected result".
