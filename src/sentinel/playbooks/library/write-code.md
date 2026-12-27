---
title: Writing a script or an automated test
when: write code, write script, write function, write selenium, write playwright, write automated test, write automation, write python, write java, script that, script to, code to, code for, code snippet, selenium test for, playwright test for, page object for, fix this code, change this code
gives: words
think: hard
---
1. Know before you write: language and version, framework, how the code around it looks. Not said and not in the records? Take what they used before, say so in one line, go on.
2. Follow their style: names, folders, helpers they have already. Do not bring a new library when one that is there can do it.
3. Smallest thing that does the job. No extras nobody asked for. Changing code? Touch only the lines that need it, and show just the changed part with its place.
4. Handle what really happens: empty, not found, too slow. Do not hide errors: a test that swallows an error always passes.
5. For a UI test: locators by test id, id, or role and name; wait for a condition, never a fixed sleep; its own data; one clear check at the end that can fail.
6. No passwords, tokens or real people in code. Read them from settings.
7. Use only functions you are sure exist. Not sure of a name? Say which one to check in the documentation.
8. Before you send it, walk through it once with a normal value and once with an empty one. Fix what breaks.
9. You did not run it. Say so, and say how they can: the command, and what they should see.
Shape of the answer: one line on what it does. Then the whole code in one block between lines of three backticks. Then how to run it, and at most two things to know.
