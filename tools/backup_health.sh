#!/usr/bin/env bash
set -euo pipefail
state=${BACKUP_STATE_DIR:-${STATE_DIRECTORY:-}}
: "${state:?Backup state directory required}"
max_age=${BACKUP_MAX_AGE_SECONDS:-93600}
[[ $max_age =~ ^[1-9][0-9]{0,8}$ ]] || exit 2
if ! read -r started verified name extra <"$state/last-success"; then
  echo 'CRITICAL: no verified backup marker' >&2; exit 1
fi
if [[ ! $started =~ ^[1-9][0-9]{0,11}$ || ! $verified =~ ^[1-9][0-9]{0,11}$ || ! $name =~ ^sanqing-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}\.dump\.gpg$ || -n $extra ]]; then
  echo 'CRITICAL: invalid backup marker' >&2; exit 1
fi
now=$(date +%s)
if (( started > verified || verified > now || now - started > max_age )); then
  echo 'CRITICAL: stale or inconsistent verified backup timestamp' >&2; exit 1
fi
printf 'OK: verified backup age=%ss archive=%s\n' "$((now-started))" "$name"
