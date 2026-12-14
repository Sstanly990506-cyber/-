#!/usr/bin/env bash
# Requires an explicitly named database via libpq and a pinned encryption key.
set -euo pipefail
umask 077
: "${PGDATABASE:?}" "${PGHOST:?}" "${BACKUP_FINGERPRINT:?}" "${BACKUP_REMOTE:?}"
[[ $BACKUP_FINGERPRINT =~ ^([[:xdigit:]]{40}|[[:xdigit:]]{64})$ ]] || exit 2
[[ $BACKUP_REMOTE =~ ^[a-zA-Z0-9_][-a-zA-Z0-9_]*:.+ ]] || exit 2
state=${BACKUP_STATE_DIR:-${STATE_DIRECTORY:-}}
if [[ -n $state ]]; then
  [[ -d $state && -w $state ]] || exit 2
  exec 9>"$state/backup.lock"
  flock -n 9 || { echo "Backup already running" >&2; exit 1; }
fi
started=$(date +%s)
tmp=$(mktemp -d)
validator=
marker=
cleanup() {
  if [[ -n $validator ]]; then kill "$validator" 2>/dev/null || true; wait "$validator" 2>/dev/null || true; fi
  if [[ -n $marker ]]; then rm -f -- "$marker"; fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
# Require an exact primary-key fingerprint, not a name or partial key ID.
gpg --batch --no-options --with-colons --list-keys "$BACKUP_FINGERPRINT" |
  awk -F: -v wanted="$BACKUP_FINGERPRINT" '
    $1=="pub" { primary=1; next }
    $1=="fpr" && primary { if (toupper($10)==toupper(wanted)) found=1; primary=0 }
    END { exit !found }'
name="sanqing-$(date -u +%Y%m%dT%H%M%SZ)-$(openssl rand -hex 6).dump.gpg"
# Parse the complete archive in parallel; never write plaintext to disk.
mkfifo "$tmp/archive"
pg_restore --exit-on-error --file=/dev/null <"$tmp/archive" &
validator=$!
stream_ok=1
pg_dump --no-password --format=custom --no-acl --no-owner |
  tee "$tmp/archive" |
  gpg --batch --no-options --trust-model always --recipient "$BACKUP_FINGERPRINT" --encrypt --output "$tmp/$name" || stream_ok=0
validation_ok=1
wait "$validator" || validation_ok=0
validator=
if [[ $stream_ok != 1 || $validation_ok != 1 || ! -s $tmp/$name ]]; then
  echo 'Backup stream, archive validation or encryption failed' >&2
  exit 1
fi
digest=$(sha256sum <"$tmp/$name")
digest=${digest%% *}
target="${BACKUP_REMOTE%/}/$name"
rclone copyto --immutable "$tmp/$name" "$target"
rclone cat "$target" | cmp - "$tmp/$name"
# Publish success atomically only after verified remote readback.
if [[ -n $state ]]; then
  marker=$(mktemp "$state/.last-success.XXXXXX")
  printf '%s %s %s %s\n' "$started" "$(date +%s)" "$name" "$digest" >"$marker"
  mv -f -- "$marker" "$state/last-success"
  marker=
fi
printf '%s\n' "$name"
