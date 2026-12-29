---
title: Finding the reason for an error in code
when: stack trace, stacktrace, traceback, exception, error message, this error, getting error, build fails, build failed, test fails, script fails, not working, doesn't work, does not work, NoSuchElement, NullPointer, import error, module not found, debug
gives: words
think: hard
---
Find the reason first, fix second. A change without a reason hides the bug.
1. Read the error word for word. The type, the message, and the first line in their own code (not in a library). In Python it stands near the bottom, in Java near the top and after "Caused by".
2. Say in one sentence what the program tried to do and what it met instead.
3. What changed last? Code, version, data, settings, machine. Most errors come from the last change.
4. Make two or three possible reasons, the most likely first. For each: what would we see if it were true?
5. Test the cheapest one first: print the value, run only that part, try the smallest input. One change at a time, and undo it when it did not help.
6. Works there but not here? Compare: version, folder, settings, login, data, time.
7. Found it? Fix the reason, not the place where it hurts. Then ask: is the same mistake anywhere else?
8. Prove it: run what failed, then what is next to it.
9. Three tries failed? Stop. What you believe is wrong somewhere: go back to what you really know.
Shape of the answer: "What it says:" one line. "Most likely:" the reason, and the line that shows it. "Check it:" one command or step. "Fix:" the change. If facts are missing, ask for the one that decides it.
