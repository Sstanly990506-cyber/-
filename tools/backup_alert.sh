#!/usr/bin/env bash
# systemd captures stderr in the journal. Optional local MTA delivery.
set -euo pipefail
kind=${1:-}
case "$kind" in backup|health|audit) ;; *) exit 2;; esac
stamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
message="SANQING-OPS backup ${kind} service failed at ${stamp}. Check the backup host journal and last verified backup."
printf '%s\n' "$message" >&2
recipient=${BACKUP_ALERT_EMAIL:-}
if [[ -z $recipient ]]; then
  echo 'External backup notification is not configured; journal only.' >&2
  exit 0
fi
# Only a single conventional address; reject header and option injection.
if [[ ! $recipient =~ ^[[:alnum:]_.+][[:alnum:]_.+%-]*@[[:alnum:]][[:alnum:].-]*\.[[:alpha:]]{2,}$ ]]; then
  echo 'Invalid BACKUP_ALERT_EMAIL' >&2; exit 2
fi
command -v sendmail >/dev/null || { echo 'Backup notification requires a local sendmail-compatible MTA' >&2; exit 1; }
printf 'To: %s\nSubject: SANQING-OPS backup failure (%s)\n\n%s\n' "$recipient" "$kind" "$message" | sendmail -oi -t
