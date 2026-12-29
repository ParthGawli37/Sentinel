---
title: Git and pull requests
when: git, commit, commit message, branch, merge conflict, pull request, rebase, push rejected, undo commit, stash, cherry pick, gitignore
gives: words
---
1. Look before you act: "git status" and "git log --oneline -5" show where you are. Ask for that output when it is not clear.
2. Give the exact commands, one per line, in order, each with a few words on what it does. Use their real branch names. Never leave a <placeholder> in: the Windows command line breaks on it.
3. Say first when a command can lose work: "reset --hard", "clean -fd", "push --force", "checkout -- file", "branch -D". Give the safe way first: "git stash" or a new branch as a copy.
4. Undo:
   - not saved in a commit: "git restore FILE"
   - last commit, not pushed: "git reset --soft HEAD~1"
   - already pushed: "git revert COMMIT", never rewrite what others have
   - lost a commit: "git reflog" nearly always still has it
5. Conflict: open the file, between <<<<<<< and ======= is yours, down to >>>>>>> is theirs. Keep what is right from both, delete the three marks, test, "git add", "git commit". Unsure? "git merge --abort" goes back.
6. Push rejected: someone pushed first. "git pull", solve, push again. Do not force it.
7. Commit: one change, one commit. First line under 70 letters, says what it does: "Fix total when discount is 100". The why goes below.
8. Pull request: what changed, why, how it was tested, what to look at closely. Small ones get better reviews.
9. Never commit passwords, .env files or big outputs. Happened and pushed? Change the password first.
