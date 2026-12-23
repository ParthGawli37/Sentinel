# Plan: QA documents written from conversation

Status: approved 23 Dec 2026 ("Build it, test plan first"). Step 1 is built (ADR-049) and waits for
review. Steps 2 and 3 are not started.

## What Parth asked

Talk about the work in normal language, and have Sentinel use that talk, plus its own
research, to write professional documents.

## How it looks

```
web> release is on friday, only bills and visitors changed. seniors care most about payments
     Then Bills gets tested first and hardest. Is the mobile app in this release too?
     Noted: release Friday · in scope: Bills, Visitors · top risk: payments
web> no, only web
     Noted: mobile app is out of scope
web> write the test plan
     Two things a senior will ask that I don't know:
     1. Who approves this plan?   2. What must pass before release?
web> Meera approves. no open high bugs
     Saved: web-test-plan.docx. 1 item is marked "To be confirmed": test environment.
```

- He just talks. There is no form to fill in and no document mode.
- "Noted" is one short line. "Forget that" or "no, it's Monday" corrects it.
- A document is written only when he asks for one (ADR-045).
- Sentinel asks at most three questions, once. "Just write it" skips them.
- "Change the scope to ..." later updates the document as a new version.

## Where each part of a document comes from

| Source | Used for |
|---|---|
| The talk | Scope, dates, people, risks, decisions, what must pass |
| Sentinel's records | Every number, test case, result and bug; pages and roles it learned |
| Web research | How such a document is normally built, and testing methods. Listed under References |

## Rules that make it safe to show a senior

1. **Nothing is invented.** What nobody said and no record shows is written as "To be confirmed".
2. **Numbers come only from the records**, never from the talk or the model.
3. If the talk and the records disagree ("all of Bills passed", but 2 cases failed), Sentinel
   says so before writing.
4. Research never states a fact about the app under test.
5. Each note keeps the message it came from, so "where did this come from?" has an answer.
6. Passwords and keys never enter the notes. Sentinel never sends a document to anyone.

## Which documents

Sentinel already writes test cases, run results, bug reports, the site guide and the role
access table. Missing, in the order proposed:

1. **Test plan**: scope, risks, approach, who, when, and what must be true to start and finish.
2. **Release report (go / no-go)**: what was tested, what was not, open bugs, and a
   recommendation with reasons. A person signs it; Sentinel only recommends.
3. **Traceability table**: each requirement, its test cases, results and bugs, with gaps shown.
   Requirements come from the talk or a pasted message.

The first two are standard documents in ISO/IEC/IEEE 29119-3:2021 (test plan, test completion
report). Sentinel follows that kind of structure, shortened for a small team. It does not claim
to comply with the standard.

## Ways to build it

- **A. Keep notes while talking, then write from the notes (recommended).** Works across days
  and chats, and he can see and correct what was understood.
- **B. Read the whole chat again when a document is asked for.** Less to build, but slow on long
  chats, uses more tokens, and mistakes show only in the finished document. Today the model
  sees just the last 20 messages.
- **C. Ask a fixed list of questions.** Reliable, but it is a form, not a conversation.

## Build order (stop for review after each)

1. **Notes + test plan.** Notes from the talk, "what have you noted?", corrections, the
   questions, and the test plan in Word, using a template the team can restyle (as in ADR-017).
2. **Release report** with the go / no-go recommendation.
3. **Requirements + traceability table** in Excel.

## Changes to earlier decisions (need the same OK)

- CLAUDE.md rule 6 says reports never come from model prose. It stays for results and numbers.
  In these documents the model may word a paragraph, but only from notes and records.
- ADR-042 says research never goes into a report. Here it may shape the structure and method.

A new ADR records both.

## Limits

- Web search runs on Groq and has not been tried with a real key yet. The document structures
  are built in, so documents still work without it.
- Noting depends on the chat model, so it can miss or misread something. That is why "Noted" is
  shown. It has to be checked on Parth's PC with his models.

Sources: [ISO/IEC/IEEE 29119-3:2021](https://standards.iteh.ai/catalog/standards/iso/b4f42a41-dd8f-446c-9674-238ba5dc90f1/iso-iec-ieee-29119-3-2021),
[ISTQB/ASTQB on test planning](https://astqb.org/5-1-test-planning/)
