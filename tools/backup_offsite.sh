#!/usr/bin/env bash
# Requires an explicitly named database via libpq and a pinned encryption key.
set -euo pipefail
umask 077
: "${PGDATABASE:?}" "${PGHOST:?}" "${BACKUP_FINGERPRINT:?}" "${BACKUP_REMOTE:?}"
[[ $BACKUP_FINGERPRINT =~ ^[[:xdigit:]]{40,64}$ ]] || exit 2
[[ $BACKUP_REMOTE =~ ^[a-zA-Z0-9_][-a-zA-Z0-9_]*:.+ ]] || exit 2
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
name="sanqing-$(date -u +%Y%m%dT%H%M%SZ)-$(openssl rand -hex 6).dump.gpg"
pg_dump --no-password --format=custom --no-acl --no-owner |
  gpg --batch --no-options --trust-model always --recipient "$BACKUP_FINGERPRINT" --encrypt --output "$tmp/$name"
target="${BACKUP_REMOTE%/}/$name"
rclone copyto --immutable "$tmp/$name" "$target"
rclone cat "$target" | cmp - "$tmp/$name"
printf '%s\n' "$name"
