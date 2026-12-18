# ADR-028: Popups, new windows, frames and remembered confirms

Status: accepted (18 Dec 2026; Parth reported that Sentinel clicked "Platform Admin" on
his app but could not pick a society, and could not use browser popups that confirm a
task or floating windows: "it should interact with every element like a manual tester").

## Context

Sentinel lists elements by their markup (links, buttons, inputs, ARIA roles). Four kinds
of things a person clicks every day were invisible or unreachable:

1. **Script-only clickables.** Rows, cards and list items that the app makes clickable
   in script (a click listener, a hand cursor) and marks with no role or `onclick`. A
   "Choose a society" list built that way had nothing Sentinel could click.
2. **Floating panels.** A picker or dialog drawn as a plain fixed/absolute panel (no
   `role=dialog`, no known library class) was not recognised as a popup, so its items
   were not listed first and the model was not told a popup was open.
3. **New windows and tabs.** `window.open` popups and `target=_blank` links opened a
   window Sentinel never looked at; it stayed on the old page.
4. **Frames.** Buttons inside an iframe (payment forms, embedded widgets) were not read.

Also, a browser confirm that would delete, pay or send ("Delete all history?") behind an
innocent-looking button was dismissed (ADR-024) and a person was never asked, so the
task could not go on even when allowed.

## Decision

- **Clickables by cursor.** An element with a hand cursor and text, outermost of its run
  and not inside a real control, is listed as `[clickable]`.
- **Floating panels are popups.** Besides known library classes (MUI, Ant, Angular CDK,
  Bootstrap, select2, ng-select, react-select, PrimeNG, Vuetify, Element), a fixed or
  absolute panel stacked above the page (z-index 10 or more) that holds two or more
  things to click is a popup, unless it is shaped like the site's top bar or side menu.
  When a full-screen backdrop is open, everything stacked at or above it counts. Popup
  items are listed first, highest layer first; aria-hidden is not trusted inside them.
- **Windows.** Sentinel follows a window the site opens, as a person would, says so in the
  observation, lists open windows, and goes back to the previous window when the new one
  closes. A new tool, `browser_windows`, switches to a window by number or closes the one
  on screen (Execute, like other browser actions).
- **Frames.** Visible iframes are read after the page; their elements are numbered on and
  marked `(in frame '<title>')`. Actions use frame-aware locators.
- **Remembered confirms.** When a risky browser confirm is dismissed, Sentinel remembers it
  for that element (page, label, id). The next click on the same element is judged by
  that confirm, so the normal ADR-024 approval runs: a person is asked (or production
  refuses), and once allowed the confirm is accepted.
- **Covered elements.** When a click fails because something lies over the element,
  the error names what covers it and says how to deal with it.

## Consequences

- Pages with many hand-cursor elements list more items; the 150-element cap now covers
  the page and its frames together.
- The floating-panel rule is a heuristic: an unusual fixed panel may be called a popup.
  The wording says the page behind "may not" take clicks, and nothing is blocked by it.
- Closed shadow roots and canvas-drawn apps (for example Flutter web without semantics)
  are still out of reach; those need screen-coordinate clicks (Phase 5 computer use).
