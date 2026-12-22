# ADR-035: Clicks that do not go through: say why, and click as a person would

- Status: Accepted (2026-12-21; Parth: "it still can't interact with some elements, fix
  it", with a log from his staging site)
- Relates to: ADR-028 (popups, windows, frames), ADR-024 (risky clicks), rule 4

## Context

In Parth's log the "Select society" picker (a Radix popover with a search box and a list)
opened, but clicks on its items timed out after 10 s with "covered, disabled or not
ready", and typing into the picker timed out too. The model then tried the same thing
dozens of times. Such pickers block clicks on the rest of the page while open, animate
their items, and show greyed-out rows ("Loading", "No results").

## Decision

- Every element read says if it is **disabled** (disabled, aria-disabled or
  data-disabled): "(disabled: cannot be used now)". A click on one is refused at once
  with that reason, not after 10 s.
- When a click times out but a person clicking at the element's place would hit it
  (nothing on top), Sentinel **clicks at that place with the mouse** and says so ("it
  kept moving or ignored the first try"). This covers animated lists and popups that
  take the page's clicks.
- When it still fails, the error **says why**: disabled, not visible, off the screen,
  what lies on top of it, or "the page does not take clicks there because a popup is
  open".
- **Typing into an open picker** types into its search box: the button is not clicked
  again (it is blocked while the list is open).

- **Wait for a list that loads after its popup opens.** Checked on Parth's staging
  site (21 Dec, with the staging test login he gave): the society picker opens with its
  search box only and fills in the societies about 2 s later. Sentinel read the page in
  between, saw no societies, and the model clicked the top bar behind the picker, which
  the picker blocks: that was the failure in his log. Now, after an action, while an
  open popup says it is loading or shows a search box with nothing under it, Sentinel
  waits (up to 5 s) for the list.
- **The site's top bar is not a popup**, also when it spans only the part beside the
  side menu; a floating panel the open popup hid (aria-hidden) is not one either.

## Consequences

- Fewer wasted steps; the reason goes into findings ("Society list shows only
  Loading").
- A mouse click at a place is still a real click through `tools.invoke()` and policy.
- Test: tests/browser/test_blocked_clicks.py (a Radix + cmdk style picker, and one that
  loads its list late). On staging: picked "Smoke Society"; typed "Demo Sunrise" into
  the picker and picked it; the Audit Trail page then loaded with no failed calls.
