# Plan: repeated tests without tokens

Status: 23 Dec 2026. Parth chose way A. **Step 1 is built (ADR-051) and in review.** Steps 2 to 4
wait for his go-ahead.

## What Parth asked

"Can we have Sentinel build an automation framework as well, so repeated tests don't need
token usage?"

Yes. The model works out a test **once**. Sentinel then writes it down as a normal automated
test, and every run after that is plain code: no model, no tokens.

## You already have a framework

`tickboxes-selenium-framework` on your PC (read only, nothing changed) already has what
Sentinel would otherwise have to build:

- Java, Selenium and TestNG, with page classes, Excel data, HTML and Excel reports.
- 103 web test cases, and Android smoke tests through Appium.
- Backup locators for each element, and an optional AI repair that is off by default.

Its README says the 103 tests have **not yet run against staging**: that machine could not reach
the site and had no logins. Sentinel has your saved logins and knows the site.
So the plan is to connect the two, not to write a second framework.

## What exists and what is new

| Piece | Today | New |
| --- | --- | --- |
| Repeat recorded steps without the model | Yes, but only to re-check a failure | Used for normal repeat runs |
| Locators with backups | Yes, in Sentinel and in the framework | Sentinel's locators written into the framework |
| Test suites | Yes, but **every case uses the model on every run** | Cases with a written test run without it |
| Pass or fail | The model decides | Fixed checks decide, such as "the message 'Member added' is shown" |
| Writing real test code | No | Yes |
| Running the framework from Sentinel | No | Yes |

The fixed checks are the most important new part. Repeating clicks without them proves only that
the buttons still work, not that the result is right.

## How it looks

```
web> run my automation smoke tests as Society Manager
     28 passed, 2 failed, 0 tokens. Report: ...

web> automate TC-07 and TC-09
     TC-07 Add member. I will check: "Member added" is shown, and the name is in the list.
     TC-09 Wrong password. I will check: the error is shown, and you stay on the login page.
     I will add 3 new files to your framework. Go ahead?
web> yes
     Both written. They passed twice without the model. From now on they cost 0 tokens.
```

(The numbers are examples.)

## When tokens are still used

| Moment | Tokens |
| --- | --- |
| Working out a new test the first time | Yes |
| Writing the test code from the recorded steps | No, a fixed template does it |
| Every repeat run | No |
| A button moved, and a backup locator finds it | No |
| A button cannot be found at all | Yes, for that one step only, and Sentinel asks before changing the test |
| A check fails | No. It is reported as a failure |

**A repair may change how an element is found, never what the test expects.** Otherwise a real
bug could be "repaired" into a pass.

## Ways to do it

| Way | Good | Not so good |
| --- | --- | --- |
| **A. Grow your Selenium framework (recommended)** | 103 tests already written; one framework to look after; runs in Eclipse and Jenkins without Sentinel; Java and Selenium are useful skills to show | Needs Java and Maven; Sentinel's Playwright steps must be translated to Selenium |
| B. New Playwright + pytest framework | Closest to how Sentinel already works, so easier to write | A second framework beside yours; the 103 tests would be redone |
| C. No code, Sentinel only repeats its own steps | Smallest job | Works only inside Sentinel; nothing to show or hand over |

Step 2 of A also gives most of C: a site with no framework can still be re-run without tokens
inside Sentinel. B can be added later for such sites if you want real code for them too.

## Build order

Each step is one pull request, then stop for your review.

1. **Run what you have.** Point Sentinel at the framework folder once. It runs a suite with your
   saved logins, reads the results into its own report and lists the failures. Some of the 103
   will probably fail at first because of locators, as the README also expects.
2. **Automate a tested case (web).** Record the fixed checks with the steps. Repeat them without
   the model. Then write the page class, the test and the suite entry in your framework's style.
   A test is kept only if it compiles and passes twice in a row.
3. **Repair.** When a step breaks, use the model for that step only, show the old and new
   locator, and change the file after a yes.
4. **Android.** The same through the framework's Appium part. The app login uses an email code,
   so a person signs in once and the session is kept.

## Rules it keeps

- **Your files are safe.** New tests go in their own `generated` folders. Hand-written files are
  never changed without showing the change first.
- **Passwords** are handed to the run as environment variables, as the framework already
  expects. Sentinel never writes them to a file, a report or the logs. TestNG itself writes the
  values of data-driven rows to its results file in the framework's `target` folder, so a login
  passed that way is in there.
- **Test or local sites only** by default. Tests that create, change or delete data need a yes
  for that run.
- **Sentinel starts only fixed commands**, such as `mvn test` with a suite name. It cannot run
  free-form commands. Single clicks inside a framework run do not pass Sentinel's per-action
  check, so permission is asked for the whole run. This exception to rule 4 is ADR-051.
- Sentinel stays general: the framework's folder is a setting in the project profile, and no
  TickBoxes detail goes into Sentinel's code.

## Risks

- **Tests that create data** can fail the second time ("already exists"). Generated tests use a
  fresh name each time, and say so when something is left behind.
- **No test ids on the site.** The framework's README notes there are none, so locators rely on
  labels and text. Asking the developers for `data-testid` would help more than any repair.
- **Some cases do not fit**, such as "does this look right?" or a login code sent by email.
  Sentinel says so and keeps running those with the model.

## Where it fits

This is a first slice of Phase 3 in the blueprint (section 6), limited to Java, Selenium and
TestNG. It would start from the current chat branch (PR #18).
