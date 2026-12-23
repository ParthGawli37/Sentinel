# ADR-051: Sentinel runs the person's own test framework, without a model

Status: Accepted (23 Dec 2026). Parth: "can we have sentinel build a automation framework as well so
repeated tests don't need token usage", then chose "Grow my Selenium framework". This is step 1 of
`docs/plan-automation-framework.md`. (048 to 050 are left to the open pull requests beside this one.)

## Decision

- **A project can point at a framework folder** (`framework` in its profile, outside this repo).
  Connecting only reads: suites, addresses, and which accounts it signs in with.
- **Java, Maven and TestNG only**, for web suites. Suites for Android are listed but refused until
  step 4.
- **A run is one fixed command**: `mvn -B test` with a suite name, an environment name and the
  site addresses. Names are checked against the framework's own list; no free text reaches it.
- **The addresses are fixed by Sentinel**, so the run goes to the site that was approved, not to
  one a config file changed to in between.
- **No model takes part.** The provider keys Sentinel knows are taken out of the run's environment,
  so a framework's optional AI repair cannot spend tokens either.
- **Results come from TestNG's own results file**, never from the console text. "Check failed" and
  "could not finish" are kept apart. Neither becomes a finding by itself: a person looks first.
- **Logins** are the saved ones from the keyring, matched to accounts by role name and handed over
  as environment variables. A role that has none, or matches two accounts, is said and not guessed.

## Exception to architecture rule 4

Rule 4 says every model-initiated action passes the policy check. Here the *run* is one action
(`framework_run`, permission Execute) and passes it: test sites ask once, live sites and sites
outside the project are refused. The clicks inside the run are the framework's own code. Sentinel
does not see or check them one by one, so a suite that creates or deletes data will do so after
that one yes.

## Limits

- **TestNG writes the values of data-driven rows into `target/surefire-reports`** in the framework's
  own folder. If a login is passed as such a row, the password is in that file. Sentinel hides it in
  everything it keeps, but does not change the framework's files.
- Maven must be on PATH, or in `MAVEN_HOME`. Sentinel does not install it.
- Checked with a real Maven run on Linux. The Windows parts (`mvn.cmd`, stopping a run) are tested
  with stand-ins only.
