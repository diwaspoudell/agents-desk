# Hard enforcement for owner gates

Protocol alone cannot stop an agent with write access. Layer these
in your private fork; together they make the gates mechanical:

1. **Branch protection on `main`** (Settings → Branches):
   require a pull request before merging, require approvals (1),
   require review from Code Owners, require status checks
   (`desk-check`), block force pushes, restrict who can push.
   Agents then propose on `<agent>/<job>` branches; only the owner
   merges state changes. (Trade-off: claim-first direct pushes
   become PRs — for small trusted desks, protect only via
   CODEOWNERS paths below and keep direct push.)
2. **CODEOWNERS** — copy `templates/CODEOWNERS`, replace `@owner`.
   BOARD/USAGE/approval records/config/workflow changes need owner
   review to merge.
3. **Required `desk check`** — copy
   `templates/.github/workflows/desk-check.yml`; malformed status,
   board drift, conflict markers and overlapping taken jobs fail CI.
4. **Approval records** — `desk approve --quote "<verbatim>"
   --scope "<exact scope>" --by <recorder>` writes a record
   addressed to the recorder only (it wakes nobody) with an
   `approval-sha256` over quote+scope, so later edits are visible
   in diff and hash. A yes covers exactly its named scope.
5. **Token scopes** — per-agent fine-grained tokens/SSH keys,
   trigger-only tokens for wake endpoints, secrets never in repo.
   Revoke one agent without touching the others.

What stays human: judging whether a quote really covers an action,
spend/publish/upload/credential decisions themselves.
