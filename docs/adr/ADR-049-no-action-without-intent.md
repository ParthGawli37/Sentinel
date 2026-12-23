# ADR-049: No click, tap or entry without intent

Status: Accepted (23 Dec 2026). Parth: "it shouldn't randomly tap, it needs intent", then "same on
web sites". Extends item 9 of ADR-048 from Android to every website action.

## Decision

1. **Element and reason.** Click, double-click, right-click, point at, type, pick from a list, drag
   and upload need the element's words as listed (`label`) and the reason (`why`: which step it is
   for and what should happen). A key press needs the reason. Without them the call is refused
   before policy and nothing is touched. One shared rule for web and Android: `tools/intent.py`.
2. **It must be the element that was meant.** The words are compared with the element at that ID.
   If they differ, or a button or link has changed its text since the page was read, nothing is
   touched and the model has to choose again. The risk check of ADR-024 still runs first, on the
   text as it is now.
3. **The reason is kept:** shown on the dim line under the step, in the permission question and in
   the step's record. The reason is not part of loop detection, so rewording it does not make a
   repeated action count as a new one.
4. **Look-only checks** never click a control that has no name, on top of never clicking Save,
   Delete, Pay and the like.
5. **Replays** aim by the saved locators (ADR-030), so recorded runs keep working. The model
   cannot use that way in.

## Consequences

- Opening a page, reading, scrolling, windows, dialogs and the saved login need no reason: they
  touch no element, or are their own reason.
- The reason is the model's own words. Sentinel checks that it is there and that the element is the
  right one; it cannot prove that the reason is a good one.
