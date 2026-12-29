---
title: Role and permission checks
when: permission, access, access right, role check, role test, role based, each role, every role, all roles, which role, authorization, authorisation, unauthorized, who can see, who can open, who can edit
---
1. For each role write what it must be able to do, and what it must not. Unknown? Ask, or mark "not confirmed". Do not guess the rule.
2. Check each role in five ways:
   - Menu: does it see only its own pages?
   - Direct address: open the address of a page it must not have. It must be refused, not only hidden from the menu. Use only addresses seen as another role.
   - Buttons: add, edit, delete, approve and export show only when allowed, and work when shown.
   - Data: does it see only its own records? A user must never see another user's bill, name or phone number.
   - Actions: look only, or do they also save? Read access must not save.
3. Try changing the record number in an address only when the task allows it. Seeing someone else's record is critical.
4. Check the session: after logout, the back button must not show private pages. After a role change, old rights must be gone.
5. Follow one item across roles: one creates it, the next sees it and acts, the first sees the new status.
6. Too much access is a serious bug (high or critical). Too little access is high when it blocks the role's daily work.
7. A setting an admin can switch may explain a difference. Say so before calling it a bug.
Shape of the answer: one line per page or action: role, should, did.
