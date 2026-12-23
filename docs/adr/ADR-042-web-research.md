# ADR-042: Sentinel researches the web on its own

Status: Accepted (22 Dec 2026). Parth: "it's an agent ... I don't need to ask for it to
research online every single time; it should have will enough to do the research without
asking and give me the result or help guide".

## Decision

- The chat model decides when a question needs the web (`{"type": "research"}`): other
  products, tools, standards, news, methods. Facts about the app under test still come
  only from the records (rule 6 for reports is unchanged: research never goes in one; ADR-049 lets it shape the method in a test plan).
- It does not depend on the model's will alone. A message that asks for the internet goes
  straight to a lookup, and an answer that hides behind "I am limited to this project" or
  "I have no records about ..." is turned into one.
- No yes is asked: it only reads. The search runs as the `web_search` tool through the
  tool pipeline (rule 4), with the public web classified like a live site, so only
  looking is possible. Each lookup is audited and kept as evidence, but is not a run.
- What leaves the PC: one question. Saved user names and passwords, keys, email
  addresses, phone numbers and the app's own address are removed first. The question is
  shown on screen ("Looking it up online: ...").
- The search is the one Groq runs itself (`browser_search`), with the Groq key already
  saved. Which models can use it is a pattern in the provider's settings, matched against
  its own model list, so no model ID is fixed (rule 7).
- The answer is written by the chat model in its own voice. The sources under it are
  added by Sentinel. When Groq reports which pages it opened, any other page is dropped.
- If the search fails, the answer says so and is marked as from memory.

## Limits

- Not run against the real Groq service yet: there is no key in the build sandbox. Groq
  documents only the answer text, so the check on opened pages works only if the reply
  lists them.
- The free Groq plan allows few requests a day (its page says 100 a day and 8,000 tokens
  a minute for each gpt-oss model), so a long search can hit the limit.
- OpenRouter also has a web search, but it is billed per search, so it is not used
  without Parth's yes.
