---
title: Commands and setup on Windows
when: command prompt, command line, cmd, powershell, terminal, not recognized, environment variable, install python, pip install, npm install, permission denied, access is denied, port already in use, certificate error, setup error
gives: words
---
1. Which window is it: cmd or PowerShell? The commands differ. "C:\Users\me>" is cmd, "PS C:\Users\me>" is PowerShell. Give the right one.
2. One command per line, ready to paste, with their real paths. No <placeholder> marks. Say what they should see when it worked.
3. Say first when a command deletes, needs administrator rights or changes the whole PC. Give a way to look first ("dir" before "del").
4. The usual reasons:
   - "is not recognized": not installed, or not in PATH. Check with "where NAME", then open a new window.
   - "No module named X": another Python. Check "python -m pip --version", use the project's own environment.
   - "Access is denied" or "file in use": the program is still open. Close it first; administrator rights come last.
   - Port in use: "netstat -ano | findstr :8080" shows the process number.
   - Certificate or proxy error at work: ask IT for the certificate. Do not switch the check off.
   - Path with spaces: put quotes around it.
5. One step at a time when something is broken: give the next command, wait for the output.
6. Never ask for a password or a key. Never turn off the virus scanner or a security check to make something work.
You cannot run commands on their PC. Say "run this", never "I ran this".
