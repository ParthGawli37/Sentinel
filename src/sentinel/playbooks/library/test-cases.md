---
title: Writing test cases
when: test case, test cases, write case, write test, positive and negative, review my case, improve my case, test script steps, expected result
---
1. One case checks one thing. If the title needs "and", split it.
2. Title says what must be true: "Wrong password shows an error", not "Check login".
3. Start with the main path (positive), then what must be refused (negative), then limits, then other roles, then what happens afterwards (list, total, message, the next person).
4. Steps: one action each, with the page, the field or button by its words on screen, and the exact value. "Enter 101 in Quantity", not "enter a large value".
5. Expected result: something a person can see and that can fail. "The message 'Quantity must be 100 or less' shows and nothing is saved." Never "works fine" or "as expected".
6. If you do not know the exact message or limit, write what must be true ("an error shows next to the field, nothing is saved") and mark "text to confirm".
7. Before step 1 state what must exist: role, record, status. A case must run alone, in any order.
8. Priority: high = money, login, data, or the daily main job. Medium = other functions and common mistakes. Low = looks and rare cases.
9. For each form: one positive, one per required field left empty, one per limit, one duplicate. For each status: one allowed and one refused move.
10. Do not write two cases that would find the same bug.
Example. Title: Discount above 100 is refused. Before: signed in as Manager, order 12 open. Steps: 1. Open Orders > 12. 2. Enter 101 in Discount %. 3. Press Save. Expected: an error shows at Discount %, the order total has not changed.
