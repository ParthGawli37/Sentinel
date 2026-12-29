---
title: Reading API calls
when: api, endpoint, status code, postman, network tab, network call, backend, server error, 500 error, 404 error
---
What the codes mean: 2xx worked. 400 or 422 wrong input. 401 not logged in. 403 not allowed. 404 not found. 409 already exists or changed. 429 too many calls. 5xx the server broke: nearly always a bug.
Use the calls to find where the fault is:
- Page wrong, call failed (5xx): server side.
- Page wrong, call right and its data right: page side.
- Page wrong, call right but its data wrong: server or data side.
- The page says "saved" but the call failed: serious, the user is misled.
- No call at all after pressing the button: page side.
What to check for one call: right code, right data, required fields missing, wrong type, too long, no login, another role's login, someone else's record number, the same call twice, how long it takes.
Watch for: 200 with an error inside; passwords, tokens or other people's data in the answer; an error text that shows code or database names.
A 401 on the login page before login, or a 404 for an icon, is usually not worth a bug.
Look at the calls the page made by itself. Send calls that change data only when the task asks for it and the site is a test site.
For a bug, note: method, address without tokens, code, the time, and what the user saw.
