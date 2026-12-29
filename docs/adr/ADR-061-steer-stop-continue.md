# ADR-061: Steer a run, stop it, go on with it

Status: Proposed (28 Dec 2026). Parth, after a test chat on a staging site: "make it work like
claude code even in cancellation, pause, correction, option + direction", "I should be able to
coordinate with sentinel and sentinel to coordinate with me both ways", "make it capable of
reading and remembering the on going chat memory", "closing and reopening starts a new chat".

## Decision

- **Correct it while it works.** What is typed during a run goes to the model before its next
  step; steps it had already chosen are held back. Before, typing stopped the run. Logins and
  settings are not sent along: Sentinel asks to stop first.
- **Stop at once.** Esc, Ctrl+C (not on Windows since ADR-063) or "stop" does not wait for a slow model; a late answer is not
  used. On Windows the browser is started so that Ctrl+C does not reach it.
- **"continue".** The stopped work (task, role, what was done, corrections) is kept in the
  project folder. "continue", with or without more words, goes on with it without a second
  yes: it is the same work the person already agreed to. A new kind of action still asks.
- **Yes or no with words.** "yes, pick a society first" is a yes, and the words go into the
  work. "no, use the QA society" changes the job shown and asks again.
- **Sentinel can ask.** `ask_person`: one question during a run, for something only the
  person knows. Without a person at the screen (schedules) the tool is not offered.
- **Memory.** A run gets the last messages of the chat. The chat model gets the newest 30
  whole, older ones shortened, and a little of the chats before it. Opening a project goes on
  with its last chat; "new chat" starts another. Passwords are masked before they are stored,
  as before.
- **A list of finished changes** ("Done: 1. ... 7. ...") becomes a plan with one check for
  each point, made by code, so no point is dropped.

## Added on 28 Dec, after Parth tried it ("I couldn't coordinate")

- A hands-off run cut off earlier was offered and run at start-up, outside the chat: nothing
  typed reached it. Now the chat opens first and the run is part of it. This replaces the
  three start-up choices of ADR-025; "continue" goes on, "new chat" leaves it.
- After Ctrl+C the prompt came back while the run went on (Python 3.12 takes an interrupted
  `Thread.join` for the end of the thread). It now waits for the step it is in.
- "stop this and check Taxes", "that is not what I asked" or a pasted list of changes ends the
  running work and is done next. Pasted lines stay lines.
- A hands-off job keeps the person's own words, and every part of it reads them and the chat.
- A request that was never answered because the window closed is offered first.
- What the person asked to leave alone ("pay little attention to ...") is not suggested.
- When the server refuses a request while a picker in the top bar still says "Select ...",
  the page reading says so: choose first, it is no bug yet.

## Reading a page

The same chat had 16 scrolls in a row that never reached the table. The mouse wheel was over
the side menu, and the menu filled the text the model got. Now:

- the page's own text comes first and the menu last; an observation holds 8,000 characters;
- scrolling moves the main panel and says how much is left, or "Nothing moved";
- names of icon fonts ("expand_more") are not part of a button's label;
- a re-check signs in like the run did and skips steps that touched nothing in the run.

## Limits

- A correction is read between two steps; a step already running is finished first.
- A stopped run is not frozen in the middle of a page. "continue" is a new run that knows what
  was done and opens the last page again; half-filled forms are lost.
- How well a correction is followed depends on the model.
