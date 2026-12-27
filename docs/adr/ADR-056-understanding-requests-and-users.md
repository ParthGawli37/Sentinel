# ADR-056: An order gets work, and the app's users have a voice

Status: Proposed (25 Dec 2026). Parth: "sentinel is not grasping, as a QA, what I am asking",
after "learn every thing about this site how it works and how people use this" was answered
from old records. Then: "not just as a QA but as a user, since they are the final people we
want to please".

## Why it went wrong

One fast, small model alone chose between talking and working. Its prompt says that most
replies are talk, and the records held enough to talk about the site. Nothing checked the
choice. Two more faults were behind it: "explore" with no area was refused, and learning
pages that were learned before did nothing.

## Decision

- **Learn everything** is recognised by code (`services/understand.py`), misspelled too. It
  still needs one yes, which says how many pages.
- **Any other order** ("do smoke testing", "test the login page") goes to the fast model as
  before. When that model only talks, the powerful model gets one short question: what work is
  meant? "Talk" is a valid answer. The first answer is not shown until that is settled.
  A question or a remark costs nothing extra.
- **Tester's words** (smoke, sanity, regression, retest, negative...) are listed once, with
  the job each one means, and both models get that list.
- **Learning goes and looks.** Pages that were all learned before are read again. Then the
  site is opened as each saved role, look-only. The result says what people do on each page
  and which parts were not learned.
- **Who uses the app** is a new kind of note (`users`). It is kept in the person's words when
  they say it ("we have two customers..."), shown as "Noted", and given to every run and
  reply. The agent also looks at each page as those people. Such facts live in the project,
  never in this repo (rule 9).

- **How, when and why, for each role.** Parth: "check them by every role, how to use it, when
  to use it". A module's record has one line per role (`usage`), and says whose work comes
  next (`handoffs`), so a bill can be followed to its payment and on to the next person. What
  one role saw is kept when another role visits the same page.
- **Notes about the app** can be given as a file: drop a `.md` or `.txt` into the window. It is
  kept as `about-the-app.md` in the project's own folder (first 9,000 characters used) and goes
  into every answer and run as information, never as orders.
- **A page the role may not open** is skipped with that reason, not learned as a feature.
- **The request survives the "what kind of site?" question** (27 Dec). "yes", "no" or a question
  back does not replace it; only a new order does. In an order, "test" is the work: "test the
  login page" never marks a site as a test site. The OK box takes "yes", "ok" and "no" in
  words; anything unclear is asked again.

## Limits

- The wording of real models is not tested here (no keys): only the routing is.
- An order costs one more model call when the fast model only talks.
- The notes about users come from the person or a run. Sentinel does not guess them.
