# ADR-044: A bug list a person can read, and "verify them" that checks every bug

Status: Accepted (22 Dec 2026). From Parth's third chat log: "you should register id in a way
I can understand", "plain yet small code", "verify them are they bug".

## Decision

- **Codes.** Every bug has a short code, BUG-01, that is never used again for another bug. It
  is what the chat, reports, Excel and the CLI show and accept ("bug 1" works too). The
  fd_ ID stays inside the records. Old projects get codes in the order the bugs were found.
- **The same bug is one bug.** A new record on the same page whose title says nothing new is
  another sighting of the first one ("seen 3 times"). The rule is deterministic and careful:
  one word swapped for another ("Email field" / "Phone field") is a different bug. Runs also
  see the known bugs and can give `same_as`, and a person can say "BUG-03 is the same as
  BUG-01". No record is deleted. A status or severity belongs to the bug, not to one record.
- **Severity has a rule.** Critical: nobody can use a main part, or data is lost or wrong.
  High: a main job is blocked with no way round. Medium: wrong, but there is a way round. Low:
  only looks or wording. The model rates with it; the words correct it where there is no
  doubt (a typo is Low, a crash or a 5xx is never Low). "BUG-02 is low" is the last word.
- **"Verify them" is one yes.** Every open bug is checked in turn, and one that fails never
  stops the rest. The recorded steps are repeated first, without the model, and compared only
  with what the steps cited by that bug showed. If that settles nothing, Sentinel opens the
  page and looks. As rule 5 demands, a look never confirms a bug: it says "still there" and
  asks for the person's word. The status stays what it was. A live site, or one whose kind is
  not known yet, is only looked at.
- **"Fix the bugs"** gets a plain answer: Sentinel tests and never changes the app's code. It
  ranks the bugs and offers to check them or write them up.
- **"From now on ..."** is kept on this PC for every later chat, with what it pointed at ("use
  this pattern"). "What did we agree?" shows it, "forget what we agreed" clears it.

## Limits

- Two titles in quite different words stay two bugs until the model or a person joins them,
  and a wrong join cannot be undone in the chat yet (the records are still there).
