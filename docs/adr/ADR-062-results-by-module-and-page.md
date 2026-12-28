# ADR-062: Results by module and page

Status: Proposed (28 Dec 2026)

## Why

Parth, 28 Dec: "keep each page and model separate and structure in terminal report and html and downloaded report". Results were one flat list, whatever module they were about.

## Decision

- Every case has a place: a module and a page. `reporting/places.py` works it out from the records, without a model: the page most of the run's screenshots were on (matched to the app's menu, else named from the address); a case that names a module of the menu stays in it even if it never got there; a case that has not run is placed by its words.
- Terminal, HTML, Excel and Word all group with the same function, so they always agree. Order is that of the cases.
- Excel and Word get added sheets and sections ("Modules and Pages", one sheet per module, "Results by module and page"). The saved templates are not changed, so a restyled one keeps working.
- Importing such a file skips those tables: they repeat the cases of its "Test Cases" sheet.

## Added on 28 Dec: the report of one job

Parth opened the report of a job he had stopped: "is not in the structure you say it will be in". It was still one grid of pictures under the whole request as its title. Now that report (also of each part of a plan) has a short title, an overview of the modules and pages, and a section per page with its steps in plain words, their pictures and its bugs. A step belongs to the page its evidence shows, else to the page before it. A job that did not finish says so, and that the rest was not checked. The full request, the plan, the charts and the evidence list are folded at the end. The chat's reply after a job lists the same modules and pages.

## Consequences

- A case that walks over several pages is listed once, under the page it was mostly on.
- Without a read menu, names come from the page address and can differ from the menu's words. Exploring the app first gives the exact names.
