# Backup and disaster recovery — tasks 41–48

Scope: PostgreSQL logical archives only. No production changes, credentials, deletion or deployment. The existing remote must be dedicated to this database; unrelated files are not managed. External objects, configuration, cluster roles, and WAL are not included.

## 41–44: backup verification and freshness

`tools/backup_offsite.sh` validates the full generated archive with `pg_restore --file=/dev/null` while encrypting it, without writing plaintext to disk. It requires an exact primary-key fingerprint and a nonempty encrypted output. The entire remote object must match the local ciphertext before the success marker is atomically published. An invalid archive, failed transfer or mismatch leaves the previous marker unchanged. Parsing is not a substitute for a database restore. A failed transfer can leave a remote object that must not be assumed verified.

Systemd sets `StateDirectory=sanqing-backup` (0700). Manual runs may set `BACKUP_STATE_DIR` to a private existing writable directory; otherwise no marker is recorded. Install the backup and health service/timer units only on the authorized backup host. The health timer checks hourly and fails on a missing, invalid, future or stale marker (default 93600 seconds = 26 hours from backup start). Service failure and health failure are visible in systemd/journald; connect them to the operator's actual alerting system before production acceptance. The optional daily 12:00 Taipei audit service reads back the latest ciphertext and compares SHA-256 to the four-field success marker. The hourly freshness service accepts legacy three-field markers; the remote audit rejects them. Audit failure returns nonzero without replacing the marker. A state-directory flock rejects concurrent backups. These controls do not verify historical objects or deliver external alerts by themselves. Keep the existing daily 02:00 Asia/Taipei schedule until a tighter target is approved.

## 45: restore drill

Run `bash tests/isolated_backup_benchmark.sh` in a non-root disposable environment with PostgreSQL client/server, GPG, OpenSSL and rclone. It generates synthetic data, creates a disposable key and local mock remote, restores into a new database and compares ordered row hashes. It does not test actual remote credentials, real production backups or external dependencies. Run at least monthly and after tool/provider changes; store elapsed time, backup identifier, row hashes, result and operator. Schedule the drill on an independent runner after approval. For a real backup drill, use a separate restricted restoration host, independently stored private key, verified archive and a newly created disposable database; compare schema, record counts, representative business records and application smoke tests. Never use production as the restore target. No real restore schedule is installed here.

## 46: retention (proposed, read-only)

Daily: retain all archives for the most recent 14 Taipei calendar dates. Weekly: retain newest per ISO week for current and prior seven weeks. Monthly: retain newest per calendar month for current and prior eleven months. Keep newest available archive even if older. `rclone lsf --files-only "$BACKUP_REMOTE" | python3 tools/backup_retention.py` produces HOLD for all names by default. Supply `--verified-inventory /path/to/reviewed-list` (one exact archive name per line) to classify verified archives as KEEP/REVIEW/IGNORE, and repeat `--protect NAME` to pin required archives. Unverified files remain HOLD; it never deletes. Filenames do not prove verification; review successful backup inventory, restoration evidence, storage immutability and legal requirements before approving any expiry. Do not delete the last known restorable copy. Enable storage-side expiration only after separate approval and verified retention behavior.

## 47: accidental deletion / PITR

1. Record incident time in Asia/Taipei and UTC, suspected affected data and last known good transaction. Preserve logs and suspend destructive or conflicting writes via the incident owner.
2. Determine whether the actual PostgreSQL provider supports point-in-time recovery and check WAL coverage, base backup, retention, access and restore permissions. A daily pg_dump is not PITR. Do not claim that WAL recovery is enabled.
3. Recover to a new isolated instance just before the incident using the provider's authorized PITR workflow, or restore the last verified logical archive if PITR is unavailable. Check the recovery point and application compatibility; preserve the current production database.
4. Compare affected records and audit data with production, including transactions after the recovery point; prefer reviewed selective repair over full database replacement when safe. Obtain business owner and technical sign-off before any production write or cutover. Revalidate operations and preserve evidence.

## 48: proposed recovery objectives (not measured or approved)

- Interim logical-backup RPO target <=24 hours; daily backup alone cannot guarantee this, especially during failed jobs or long transfers. Alert at 26 hours is a failure detection threshold, not an RPO guarantee. Consider more frequent backups or managed PITR after cost/capability review.
- Proposed RTO <=4 hours for core work-order and finance service recovery. Measure from disruption declaration until validated service availability, including access, retrieval, restore, verification and authorized cutover; record each stage. No target is certified until a representative drill passes.
- Proposed improved PITR RPO <=15 minutes, only after provider/WAL recovery capability and end-to-end testing are confirmed. Include external objects, app configuration, credentials recovery and dependency outages in the separate production plan.

## Verification limits

`python3 tests/test_backup_safety.py -v` tests mocked failures and retention/health logic without database or network access. Run the actual isolated PostgreSQL benchmark separately. Production key, destination, alert routing, provider PITR, retention, drill cadence and RPO/RTO must be approved and verified by the infrastructure owner. Do not enable deployment or delete any data from this branch.

## Round 2: executable isolated recovery and measurements

`bash tests/backup_recovery_drill.sh logical` creates a private temporary PostgreSQL cluster and synthetic orders, encrypts a dump with a disposable GPG key, uses an rclone local remote, verifies SHA-256, deletes the fixture records, restores into a new database and compares ordered row digests and counts. `bash tests/backup_recovery_drill.sh pitr` uses a separate disposable cluster, base backup, WAL archive and named recovery point before simulated deletion, then promotes the recovered cluster and checks row digests and counts. Both commands reject root, discard inherited PG settings, use a private Unix socket and never accept a production target. They report synthetic recovery gap and elapsed seconds, not production RPO/RTO. Run on a non-root test runner with PostgreSQL 12+, rclone, GPG and OpenSSL. The branch-only GitHub Actions workflow performs these drills without production secrets or deploy steps. An actual provider PITR configuration, alert delivery, external storage, retention deletion and production recovery objectives still require separate authorization and evidence.

## Optional failure notifications

The backup, health and audit services have an OnFailure handler that invokes `tools/backup_alert.sh` through `sanqing-backup-alert@.service`. Without configuration it emits a journal message only. An authorized infrastructure operator may set `BACKUP_ALERT_EMAIL` to a single recipient in `/etc/sanqing/backup.env` and configure a local sendmail-compatible MTA. The message contains only the failed service category and UTC time, not credentials, archive contents or database details. Invalid addresses and delivery failures exit nonzero. Mock tests do not send mail; a real delivery test and ownership of alert response are still required before production acceptance.
