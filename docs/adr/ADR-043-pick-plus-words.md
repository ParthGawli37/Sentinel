# ADR-043: A number plus the person's own words is one instruction

Status: Accepted (22 Dec 2026). Parth: "if there are options and I select 1 it reads that,
but I want it to read the option and the instruction with it". Replaces the "pick, then a
separate message" line of ADR-041.

## Decision

- "1, but only as Tenant", "2 with an empty amount" and "1 and 3, as Admin" are read as one
  request, on every option list. The model gets the option in full (its label, command,
  and the steps of the test case or the finding behind it) with the added words, and
  returns one action. The usual yes shows that action before anything runs.
- If the model only repeats the option's command, the addition would be lost. Sentinel then
  runs a task made from the option's steps and the added words instead.
- What comes after "then" is a second step: "2 and then export it to Excel" does the option,
  then exports. It does not start if the first step failed or the person said no.
- Options that open or set something up (a site, a login, the browser window) come first,
  and the words after them are handled once it is open.
- "2 users cannot log in" and "1. open the site 2. log in" are still ordinary messages: a
  number needs a comma, colon, dash or a joining word (but, as, with, and, then...) after it.
