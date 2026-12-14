# Codex handoff — SANQING-OPS tasks 41–48

## Verified baseline

Engineering branch: `engineering/backup-41-48`. The prior tested implementation is commit `0ab87a4856004d1045f14b891a60636515907032`. GitHub Actions run 49248497766 passed 12 unit/regression tests and both genuine PostgreSQL synthetic logical and PITR drills. The subsequent CI hardening pins checkout to a Node 24 commit, disables persisted checkout credentials and adds syntax checks. Re-fetch the branch and verify the latest CI before integrating. Main was `1fa2f19b5d0c8219b7cc66dc234ba0269c36a0be` at the handoff check.

Do not merge main, deploy, write to production, change provider settings, delete backups, send live notifications or incur new paid services without separate explicit approval. Never commit credentials, actual customer data or private recovery keys. Do not use production as a restore target. Use a separate worktree or branch; coordinate any integration conflicts with the main controller.

## Remaining acceptance work

| Task | Priority | Codex next action | Evidence required |
|---|---|---|---|
| 41–42 | P0 | Inspect actual database engine/client version and approved backup host. Confirm dedicated read permissions, key custody, exact fingerprint and encryption/decryption using an authorized nonproduction fixture. | Backup validation, decryption and isolated restore logs without secrets. |
| 43 | P0 | Identify the approved remote storage, permissions and immutability; run copy/readback, deletion/corruption detection in a disposable test prefix. | Checksum results and storage access scope; no production deletes. |
| 44 | P0 | Review systemd units on a staging host, verify service account, environment file permissions, timer schedules and failure notification using a test recipient after approval. | Timer status, last-success marker, failure logs and authorized delivery evidence. |
| 45 | P0 | Implement recurring isolated restore drill on an approved independent runner. Restore an authorized backup only into a disposable restricted database, validate schema, counts and application work-order/finance smoke tests. | Restore evidence, duration, digest/record validation, and tested cleanup of only disposable resources. |
| 46 | P1 | Confirm policy (14 daily calendar dates, 8 weekly, 12 monthly); verify protected inventory and storage lifecycle behavior in disposable test storage. Prepare expiration proposal; leave real deletion disabled until approved. | Dry-run report, last known restorable copy protected, approval record. |
| 47 | P1 | Identify actual database provider and plan; inspect PITR/WAL availability and coverage read-only. Prepare provider-specific isolated restoration procedure and test with permission. | Provider capability, restore point, isolated result; no production cutover. |
| 48 | P1 | Obtain business-approved RPO/RTO and measure representative recovery including dependencies, verification and cutover simulation. | Timestamped evidence, recovery gap, elapsed time, scope, measured outcome and owner sign-off. |

## Required commands in a disposable environment

- `python3 tests/test_backup_safety.py -v`
- `bash tests/backup_recovery_drill.sh logical`
- `bash tests/backup_recovery_drill.sh pitr`
- `bash tests/isolated_backup_benchmark.sh` (non-root PostgreSQL test runner)
- Inspect systemd templates using the staging host's supported tools.

The 24-hour logical RPO, 15-minute proposed PITR RPO and four-hour RTO are proposals, not guarantees. The 26-hour alert threshold is not an RPO guarantee. Do not label a task complete without evidence. If access or approval is unavailable, report the exact blocker and safe next action. Return task-by-task state, changed files, branch, commit, commands and outcomes, risks, and explicit confirmation that no production deployment or data changes occurred.
