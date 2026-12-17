# Plan: test suites (lock, run all / one module / one case, web + API + Android)

Status: approved 16 Dec 2026 (order: steps 1+2, review, then 3, review, then 4). Steps 1 and 2 built (ADR-020, ADR-016 update). Source: Parth: "after finalizing one
full suite it should be capable of executing the full suite or unit, and should support
API and APK also; instead of randomly exploring or testing make it follow an order".

## What you get

```
/suite save "Release 1.4"        lock the current approved cases as a suite (a snapshot)
/suite                           list suites: name, cases, modules, last result
/suite run "Release 1.4"         run every case, in order
/suite run "Release 1.4" PIM     run one module (or several: PIM, Leave)
/suite run "Release 1.4" TC-07   run one case (or a list)
/suite show "Release 1.4"        the order it will run in
/suite export "Release 1.4"      the suite as the QA workbook and Word document
```

From cmd: `sentinel suite run "Release 1.4" -p NAME [--module PIM] [--case TC-07]`.

## A fixed order, everywhere

- **Suite order**: module, then scenario (TS-01, TS-02 ...), then case (TC-01 ...),
  in the order of the workflows written down by `/explore` (or the imported file's
  order). It is shown before the run and never shuffled.
- **Locked means locked**: a saved suite keeps its own copy of each case (steps, expected
  result). Editing or re-designing cases later does not change it. Make a new version
  with `/suite save "Release 1.5"`. Results are kept per suite run, so you can compare
  runs of the same suite.
- **Exploring in order**: `/explore` goes through the navigation top to bottom and
  saves the module list first, then explores module by module in that order (no
  jumping around). `/auto` uses the same order.

## Three kinds of case in one suite

Each case gets a **type**: `web`, `api` or `android`. One suite can mix them; each
case runs with only its own tools.

- **web**: as today (Playwright).
- **api** (new): tools to send GET / POST / PUT / PATCH / DELETE with headers and a
  JSON body, and check status code, response time, JSON fields and a JSON schema. An
  auth token can be saved in the keyring like `/login`. Write actions (POST/PUT/
  DELETE) are only allowed on test and local targets (same rule as the browser).
  Cases can also be imported from a Postman collection (v2.1) or an OpenAPI file:
  each request becomes a case.
- **android**: uses the ADB tools that exist (install APK, launch, tap, type, swipe,
  screen). `/apk PATH` adds the app to the project and an emulator target. Explore and
  design work per screen the same way as web modules.

## Build steps (in order, each with tests and all gates)

1. Suites: tables, `/suite save|list|show|run|export`, run all / module / case, per-suite
   results, the CLI command and headless tests.
2. Ordered exploring: module list first, then module by module (`/explore`, `/auto`).
3. API tests: request and check tools, saved token, Postman / OpenAPI import, `api` cases.
4. Android: `/apk`, `android` cases in suites, explore and design per screen
   (tested with the fake ADB; a real emulator run on your PC).
5. ADR-020, README, push to PR #7.

## Questions for Parth

1. Steps 1 and 2 first (suites and order), then 3 (API), then 4 (Android), with a
   review stop after each? Recommended: yes.
2. For API tests, do you have a Postman collection or an OpenAPI (Swagger) file for the
   apps you test? If yes, import comes first; if no, Sentinel writes API cases itself.
