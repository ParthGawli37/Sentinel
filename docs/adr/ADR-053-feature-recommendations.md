# ADR-053: Feature recommendations, with evidence

Status: Accepted (23 Dec 2026). Parth: "analysis the software recommend new features or update
existing once, it should be able to document it explains how, why, and where it needs". He
picked "Build it now" (docs/plan-feature-recommendations.md). Builds on ADR-052.

## Decision

- **Only when asked** (ADR-045). It reads what is already known and never opens the app. An app
  that was not explored is not judged; Sentinel offers to explore it.
- **Evidence first.** The model gets numbered evidence: workflows, who can open what, open bugs,
  the person's own messages, and at most two web lookups. Each idea names what it rests on. Code
  drops an idea with no known evidence, and a reason with a number or name that is not in it.
- **Not bugs.** Ideas have their own list and REC numbers. An idea that rests only on a bug is
  dropped: it belongs in the bug list.
- **Never "it is missing".** A new feature carries "I did not see it in what I explored; check that
  it is really missing". A claim that something is absent is dropped, unless the person said it.
- **He decides.** Ideas are kept, changed or dropped in the chat. A dropped idea is not recommended
  again. His words for a change become part of the evidence.
- **The document** has what, why, where (module and roles), how for the user, how to test it,
  priority and evidence with links. Effort is left to the developers. Each version is a new file.
- **Privacy.** The web question names the other product and the areas, never the app or its address.
- `test-plan.docx` and `recommendations.docx` in the templates folder can be restyled. A table
  whose every row belongs to one item is repeated as a whole.
- **Said in many ways** (24 Dec, after his first try): "ideas for new features", "how can we improve the
  site?" and misspelled requests ("recomend new featurs") give the list too.

## Limits

- Not tried with real models or real web search: the build sandbox has no keys.
- "How" and "how to test it" are proposals of the model. Only made-up numbers are filtered there.
- How often users do something is not known to Sentinel, so priority is an opinion with a reason.
- An idea dropped in other words can still slip through the comparison of titles.
