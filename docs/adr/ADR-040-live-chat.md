# ADR-040: Live chat: answers appear as they are written, a fast model for talking

Status: Accepted (22 Dec 2026). First part of slice B5 in `docs/plan-qa-brain.md`.
Parth: "to make it more human like live chat ... what is necessary".

## Decision

- Streaming to the screen. `OpenAICompatibleClient.complete_streaming` passes each
  piece of the answer text to an optional `on_text`. `Router.complete(..., on_text=)`
  passes on only the pieces from the first route that starts writing, and names it in
  `Router.spoke`. A model that cannot stream gives its whole answer at once.
- The chat model replies in JSON. `AnswerStream` decodes only the `"text"` of an
  `"answer"` while it is being written and sends it as `chat.delta` events. Task, test
  and command replies are not shown live. The terminal writes the deltas as they come
  and does not print the same answer again. If the router used another model's answer
  in the end, the terminal says so and shows that answer.
- A `chat` model role, set like the others (`sentinel models use chat nim:<fast
  model>`). When it is unset, the chat uses the planner's models, so nothing changes
  until a fast model is picked. The chat's models are also backups for the other roles
  (ADR-021).
- Cutting in (Windows terminal): starting to type while Sentinel works stops it after
  the current step, as Esc does. What was typed is kept and fills the next prompt, so
  the person just finishes the sentence. Keys typed while an approval question is open
  are left alone.
- Still to do in B5: speaking first when something happens in a run, and referring
  back to earlier days.
