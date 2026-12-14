#!/usr/bin/env bash
set -euo pipefail
state=${BACKUP_STATE_DIR:-${STATE_DIRECTORY:-}}
: "${state:?Backup state directory required}"
max_age=${BACKUP_MAX_AGE_SECONDS:-93600}
[[ $max_age =~ ^[1-9][0-9]{0,8}$ ]] || exit 2
if ! read -r started verified name digest extra <"$state/last-success"; then
  echo 'CRITICAL: no verified backup marker' >&2; exit 1
fi
if [[ ! $started =~ ^[1-9][0-9]{0,11}$ || ! $verified =~ ^[1-9][0-9]{0,11}$ || ! $name =~ ^sanqing-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}\.dump\.gpg$ || ( -n $digest && ! $digest =~ ^[a-f0-9]{64}$ ) || -n $extra ]]; then
  echo 'CRITICAL: invalid backup marker' >&2; exit 1
fi
now=$(date +%s)
if (( started > verified || verified > now || now - started > max_age )); then
  echo 'CRITICAL: stale or inconsistent verified backup timestamp' >&2; exit 1
fi
if [[ ${BACKUP_VERIFY_REMOTE:-0} == 1 ]]; then
  : "${BACKUP_REMOTE:?Backup remote required}"
  [[ $BACKUP_REMOTE =~ ^[a-zA-Z0-9_][-a-zA-Z0-9_]*:.+ ]] || exit 2
  if [[ -z $digest ]]; then
    echo 'CRITICAL: legacy marker has no checksum; create a new verified backup' >&2; exit 1
  fi
  if ! actual=$(rclone cat "${BACKUP_REMOTE%/}/$name" | sha256sum); then
    echo 'CRITICAL: remote archive read failed' >&2; exit 1
  fi
  if [[ ${actual%% *} != "$digest" ]]; then
    echo 'CRITICAL: remote archive checksum mismatch' >&2; exit 1
  fi
  echo 'OK: remote ciphertext checksum verified'
fi
printf 'OK: verified backup age=%ss archive=%s\n' "$((now-started))" "$name"
