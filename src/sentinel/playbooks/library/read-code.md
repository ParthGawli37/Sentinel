---
title: Finding the way in code
when: codebase, code base, understand code, explain code, read code, what does code do, how does code work, where in the code, folder of code, project structure, source code, this function, this class, this script, repo
gives: words
---
1. Start from the outside: the README, the settings files, the list of folders. What starts the program? What are the main parts?
2. Do not read everything. Take one question ("what happens when Save is pressed?") and follow only that road: the button or address, the function it calls, the data it changes, the answer it gives.
3. Search for words a user sees: a button text, an error message, an address. That is the quickest way in.
4. For each step note: file, function, what goes in, what comes out.
5. Read the tests. They say what the code is meant to do. Then see what they do not test.
6. Look at what code does, not at its name or comments: those can be old.
7. Only say what you have seen. Name the file and line. A part you did not see: "I have not seen X". Never fill the gap with a guess.
8. For a tester, end with: which inputs change the road it takes (each "if" is a test), what happens on an error, what is not checked.
For one function: one sentence on what it is for, then its steps in order, then what could go wrong.
No code given? Ask for the file or folder path, or to paste the part.
