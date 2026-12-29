---
title: Reviewing code
when: review code, code review, check my code, check this code, review my script, review pull request, review pr, review this diff, improve my code, is this code good
gives: words
think: hard
---
1. First: what is it meant to do? Does it do that? Everything else comes after.
2. Then look for, in this order:
   - Wrong result: a condition the wrong way round, one too many or too few, empty or missing values, wrong unit or date.
   - Harm: passwords in code, text from a user put straight into SQL or a page, data shown without a permission check, something deleted without a way back.
   - Failure: what if the call fails, is slow, or runs twice?
   - Tests: is there one that would fail without this change?
   - Hard to read: a name that lies, the same thing written twice, code nobody uses.
3. For each point give: the place, what goes wrong with a real example value, and the fix. No example that breaks it? Then it is a question, not a bug.
4. Check before you write it down: does something else already take care of it?
5. Do not list matters of taste. A tool can check spaces and quotes.
6. For test code also: can the check fail? Fixed sleeps? Does it need another test to run first?
7. Say what is good only when it is worth keeping on purpose.
Shape of the answer: "Fine to use" or "Fix first", then at most five points, worst first. Then "Not looked at:" what you could not see. No findings? Say so plainly; do not make some up.
