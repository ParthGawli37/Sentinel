---
title: Questions to ask about a requirement
when: requirement, user story, acceptance criteria, acceptance criterion, new feature test, ticket says, spec, specification, questions ask developer, what ask, before testing
gives: words
think: hard
---
The cheapest bug is the one found before it is built. Read the text and look for holes:
1. Who: which roles can do this, and which must not?
2. Rule: what are the exact limits, required fields and formats? Words like "fast", "valid", "proper" or "etc." need a number or a list.
3. Wrong path: what happens on wrong input, no data, no connection, a double click? Which message?
4. State: can it be edited, cancelled or deleted afterwards? By whom, until when?
5. Old data: what happens to records that exist already?
6. Neighbours: which lists, totals, reports, exports, messages and the phone app must change too?
7. Clash: does it go against another rule, or what the app does today?
8. Done: how will we see that it works? Can it be tested, with which data and login?
For each hole: write the question, and what you would assume if nobody answers. Ask only what changes the tests.
Shape of the answer: "Clear:" one or two lines. "Ask:" numbered questions, most important first, at most 7, each with your guess. "First tests:" three to five lines you can write already.
Only use what the text says. Never add a rule of your own as if it were in the requirement.
