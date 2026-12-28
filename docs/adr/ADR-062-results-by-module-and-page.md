# ADR-062: Results by module and page

Status: Proposed (28 Dec 2026)

## Why

Parth, 28 Dec: "keep each page and model separate and structure in terminal report and html and downloaded report". Results were one flat list, whatever module they were about.

## Decision

- Every case has a place: a module and a page. `reporting/places.py` works it out from the records, without a model: the page most of the run's screenshots were on (matched to the app's menu, else named from the address); a case that names a module of the menu stays in it even if it never got there; a case that has not run is placed by its words.
- Terminal, HTML, Excel and Word all group with the same function, so they always agree. Order is that of the cases.
- Excel and Word get added sheets and sections ("Modules and Pages", one sheet per module, "Results by module and page"). The saved templates are not changed, so a restyled one keeps working.
- Importing such a file skips those tables: they repeat the cases of its "Test Cases" sheet.

## Consequences

- A case that walks over several pages is listed once, under the page it was mostly on.
- Without a read menu, names come from the page address and can differ from the menu's words. Exploring the app first gives the exact names.
