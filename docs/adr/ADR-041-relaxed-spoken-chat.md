# ADR-041: A relaxed chat: logins are used, answers sound spoken, picks only for a choice

Status: Accepted (22 Dec 2026), from Parth's first text-chat test ("not good enough") and
his follow-ups: "make it more casual about login id and password" and "if I am sharing it,
it is work related so it should act that way". Replaces the password warning of ADR-015
and the "broken always shows" rule of ADR-038 for conversations.

## Decision

- Talking about passwords is only talk. "Testing with the right password is enough" or
  "login fails with the wrong password abc123" goes to the model like any sentence.
- A login typed in the chat is a work test account and is used. It is saved to the OS
  keyring, for the role named in the sentence, one short line says so, and the task goes
  on. With no user name, Sentinel uses the one login already saved, or asks "Which user
  name goes with it?" and then goes on with the task. There is no warning or refusal.
- The protection stays, unseen (rule 8). `services/typed_login.py` swaps the password for
  `[hidden password, use browser_login]` before the text reaches the model, the history,
  the logs or a report. The terminal redraws the line with * and forgets it. A saved
  password that turns up inside any sentence is swapped the same way.
- Two ways for the chat model to reply. To talk, it writes plain sentences; to act, it
  writes the JSON object as before. Plain sentences are streamed too.
- No tables, headings or bold in the chat. `core/plain.speakable` turns a table row into
  "0: rejected", also while it is being written, so the text reads well aloud.
- The voice, the "never invent a limit for this app" rule and two example exchanges are
  the last thing in the prompt, after the records, where models follow them best.
- No option list after every reply (Parth: "no need to always keep sending options").
  Picks appear only when the person has a real choice to make, or when a few short
  answers help them say what they want. The model asks one question and adds a
  `PICK: a | b | c` line. Sentinel adds nothing of its own, drops picks it has offered
  lately, and shows none when fewer than two are left. The same holds after a run: the
  next step is one sentence, with options only for a real choice. The start screen still
  offers first steps, and setup questions still list their answers.

- From the second test: a number typed with more words picks the option and uses the words
  (now ADR-043). The chat model runs at temperature 0.7, the agent stays at 0.2.
- Update, 24 Dec (Parth: "there is always options", "it is ok for selecting site, the issue is
  for others"): opening a project and finishing a job no longer end in a numbered list. They
  ask about one next step with its reason ("Shall I check BUG-01 again? ... Say "yes", or tell
  me what you want."), and "yes" does it. The same step is not offered twice in a row, also not
  on the next start. A list stays only where a pick is needed: the site at the start, the kind
  of a new site or app, how to run a pasted test or an imported file, and a question of the
  model with a few answers.

## Limits

- A plain word given as "the password is sunshine" counts as a password only when it ends
  the message. In the middle of a sentence it is treated as talk, and the model sees it.
- "Never invent a limit" is an instruction to the model, not a check on its answer.
