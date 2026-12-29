---
title: Looking things up in a database
when: sql, query, database, select from, join, db check, database check, check in database, data check, test data
gives: words
---
1. Tables and columns: use only names they gave or the records hold. Not known? Ask for the table's columns, or mark a name as a guess.
2. For checking, only read: SELECT. Never write UPDATE, DELETE, INSERT or DROP unless they ask, and then only for a test database: show the SELECT with the same WHERE first, and say how to go back.
3. Always limit the first look (LIMIT 20, or TOP 20 in SQL Server). Ask which database it is when the words differ.
4. Useful checks for a tester:
   - Was it saved once? GROUP BY the key, HAVING COUNT(*) > 1.
   - Does the total match its lines? SUM of the lines against the stored total.
   - Lines without a parent: LEFT JOIN ... WHERE parent.id IS NULL.
   - Is it deleted, or only marked as deleted?
   - Who and when: created_by, updated_at. Mind the time zone.
5. NULL is not empty and not 0. "= NULL" never finds anything: use IS NULL.
6. A JOIN can double the rows: count before and after.
7. Test data: make up names nobody has, mark them (TEST_...), keep the limits in mind, and say how to clean up. Never copy real people's data.
Shape of the answer: the query in one block between lines of three backticks, one line on how to read the result, and what result would mean a bug.
