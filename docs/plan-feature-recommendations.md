# Plan: feature recommendations with how, why and where

Status: approved 23 Dec 2026 ("Build it now"). Step 1 is built (ADR-053) and waits for review.
Step 2 is not started.

## What Parth asked

Sentinel should analyse the software, recommend new features or updates to existing ones, and
write a document that explains how, why and where each one is needed.

## How it looks

```
web> what features should we add or improve? compare with <a competitor>
     Looking it up online: <competitor>, billing and visitor features
     I know 9 modules here. 3 are not explored yet, so I can't judge those.

     REC-01  Improve  Bills: filter by flat and month
             Why: finding one bill takes 6 steps, and 2 of your roles do it daily
     REC-02  New      Visitors: pre-approve a guest
             Why: <competitor> offers it. I did not see it in the pages I explored
     REC-03  Improve  Complaints: show who is handling it
             Why: you told me residents keep asking the office

     Tell me which to keep, change or drop.
web> drop 3. for 2, only the resident owner should do it
web> write the document
     Saved: web-recommendations.docx
```

## What each recommendation says

| Part | Content |
|---|---|
| What | New feature, or an update to an existing one |
| Why | The problem it solves, with its evidence |
| Where | The module or page, and the roles that use it |
| How | What the user would see and do, step by step. No code or technical design |
| How to test it | A few checks, including negative ones, for when it is built |
| Priority | High, medium or low for the user, with the reason |
| Effort | Left for the developers. Sentinel cannot see the code |

## Where the evidence comes from

1. **The app**: the site guide, workflows, page rules, role access table and bugs.
2. **The web**: what similar products offer, with links.
3. **The talk**: what Parth says users or seniors complain about.

## Rules

1. Every recommendation needs at least one piece of evidence that can be opened or traced. An
   idea without any is not shown.
2. **A recommendation is never a bug.** It has its own REC number and list, and never appears in
   the bug list or bug counts. If something is broken, it goes to the bug list instead.
3. **"I did not see it" is not "it does not exist".** Sentinel says how much of the app it
   explored, and marks such ideas "check that it is really missing".
4. Facts about another product need a link and the date they were looked up. Sentinel describes the
   user need, and does not copy the other product's texts or design.
5. The app's name, address and data never go into a web search.
6. A dropped idea does not come back unless he asks.
7. It runs only when asked (ADR-045). It reads what is already known and clicks nothing. When
   too little is explored, it says so and offers to explore first.

## Ways to build it

- **A. Ideas in the chat first, then the document (recommended).** He keeps only what makes sense,
  so his seniors get a short, strong list.
- **B. Write the document straight away.** Faster, but weak ideas land in front of seniors.
- **C. Collect ideas all the time during tests.** Rich, but noisy, and it works against ADR-045.

## Build order (stop for review after each)

1. **Recommendations + document**: analyse, compare, keep or drop, Word file. Uses the notes,
   checks and Word style of the test plan (ADR-052).
2. **One feature in detail**, only if step 1 proves useful: a requirement document for one chosen
   REC, with user story, rules and acceptance criteria, plus draft test cases.

## Limits

- The ideas are only as good as what was explored. Real user numbers (how often a page is used)
  are not available to Sentinel.
- Comparing with other products needs the Groq web search, which has not been tried with a real key
  yet. Without it, ideas come from the app and the talk only, and the document says so.
