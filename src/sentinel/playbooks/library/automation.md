---
title: What to automate, and how to keep it stable
when: automate, automation, automated test, selenium, playwright, cypress, locator, xpath, page object, test framework, flaky test
---
Automate a case when most of these are true: it is run on every build, the page is stable, the result is clear yes or no, the data can be set up, and doing it by hand is long or boring.
Keep by hand: new pages that still change, looks and ease of use, exploring, things run once.
Order: login and smoke first, then the main money or data job, then regression of old bugs, then many-value checks of one form.
Make it stable:
1. Locators, best first: test id, id, role and name, label, short CSS. Avoid long XPath and positions such as div[3].
2. Wait for what you need (button can be clicked, spinner gone, text shows). Never a fixed sleep.
3. Each test makes its own data and runs alone, in any order.
4. One test checks one thing, with a check at the end that can fail.
5. Page objects hold the locators, tests hold the checks.
6. On failure keep the screenshot, the page address and the log.
7. Passwords come from settings, never from the code.
A flaky test: find the reason (wait, data, order, a real bug). Take it out of the main run until it is fixed, and write that down.
Check a new test once by making it fail on purpose. A test that cannot fail tests nothing.
Shape of the answer: a list, best candidate first, each with its reason.
