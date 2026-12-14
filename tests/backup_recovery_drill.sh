#!/usr/bin/env bash
# Disposable synthetic PostgreSQL recovery; never accepts an existing server.
set -euo pipefail
umask 077
mode=${1:-logical}
[[ $mode == logical || $mode == pitr ]] || exit 2
[[ $(id -u) != 0 ]] || { echo 'Run as a non-root test account' >&2; exit 2; }
repo=$(cd "$(dirname "$0")/.." && pwd)
for name in ${!PG@}; do unset "$name"; done
for cmd in initdb pg_ctl psql createdb pg_dump pg_restore pg_basebackup gpg gpgconf rclone openssl; do
  command -v "$cmd" >/dev/null || { echo "Missing test dependency: $cmd" >&2; exit 2; }
done
root=$(mktemp -d /tmp/sanqing-recovery.XXXXXX)
export HOME="$root" PGHOST="$root" PGPORT=55432 PGUSER=$(id -un) PGDATABASE=postgres
export GNUPGHOME="$root/gnupg" RCLONE_CONFIG="$root/rclone.conf" BACKUP_STATE_DIR="$root/state"
mkdir "$GNUPGHOME" "$BACKUP_STATE_DIR" "$root/wal"
cleanup() {
  for db in source recovered; do
    if [[ -f $root/$db/postmaster.pid ]]; then pg_ctl -D "$root/$db" -m immediate -w stop >&2 || true; fi
  done
  gpgconf --kill all || true
  rm -rf -- "$root"
}
trap cleanup EXIT
initdb -U "$PGUSER" -D "$root/source" -A trust --locale=C -E UTF8 >/dev/null
cat >>"$root/source/postgresql.conf" <<CONF
listen_addresses = ''
unix_socket_directories = '$root'
port = 55432
wal_level = replica
archive_mode = on
archive_command = 'test ! -f $root/wal/%f && cp %p $root/wal/%f'
CONF
pg_ctl -D "$root/source" -l "$root/source.log" -w start >/dev/null
sql() { psql -X -v ON_ERROR_STOP=1 -At "$@"; }
sql <<'SQL'
CREATE TABLE app_records(entity text, record_id text, data_json jsonb, PRIMARY KEY(entity,record_id));
INSERT INTO app_records SELECT 'orders', i::text, jsonb_build_object('orderNumber','D-'||i,'amount',i*10) FROM generate_series(1,1000) i;
SQL
digest() { sql -d "$1" -c 'COPY (SELECT * FROM app_records ORDER BY entity,record_id) TO STDOUT' | sha256sum | cut -d ' ' -f1; }
if [[ $mode == logical ]]; then
  expected=$(digest postgres)
  gpg --batch --passphrase '' --quick-generate-key 'Recovery Fixture <fixture@example.invalid>' rsa2048 encr 1d
  BACKUP_FINGERPRINT=$(gpg --batch --with-colons --list-keys | awk -F: '$1=="fpr" && !seen {print $10; seen=1}')
  export BACKUP_FINGERPRINT
  printf '[sandbox]\ntype = local\n' >"$RCLONE_CONFIG"
  export BACKUP_REMOTE="sandbox:$root/remote"
  archive=$(bash "$repo/tools/backup_offsite.sh")
  BACKUP_VERIFY_REMOTE=1 bash "$repo/tools/backup_health.sh"
  read -r recovery_point _ _ _ <"$BACKUP_STATE_DIR/last-success"
  sql -c 'DELETE FROM app_records' >/dev/null
  incident=$(date +%s); SECONDS=0
  createdb recovered
  rclone cat "$BACKUP_REMOTE/$archive" | gpg --batch --decrypt | pg_restore --exit-on-error --no-owner --no-acl -d recovered
  [[ $(digest recovered) == "$expected" ]]
  [[ $(sql -d recovered -c 'SELECT count(*) FROM app_records') == 1000 ]]
else
  pg_basebackup -D "$root/recovered" -X stream -c fast
  sql -c "INSERT INTO app_records VALUES ('orders','after-base','{\"amount\":7}')" >/dev/null
  expected=$(digest postgres)
  recovery_point=$(date +%s)
  wal=$(sql -c "SELECT pg_walfile_name(pg_create_restore_point('sanqing_before_delete'))")
  sql -c 'DELETE FROM app_records' >/dev/null
  [[ $(sql -c 'SELECT count(*) FROM app_records') == 0 ]]
  incident=$(date +%s); SECONDS=0
  sql -c 'SELECT pg_switch_wal()' >/dev/null
  for ((i=0;i<60;i++)); do [[ -s $root/wal/$wal ]] && break; sleep 1; done
  [[ -s $root/wal/$wal ]]
  pg_ctl -D "$root/source" -m fast -w stop >/dev/null
  cat >>"$root/recovered/postgresql.conf" <<CONF
archive_mode = off
restore_command = 'cp $root/wal/%f %p'
recovery_target_name = 'sanqing_before_delete'
recovery_target_action = 'promote'
CONF
  touch "$root/recovered/recovery.signal"
  pg_ctl -D "$root/recovered" -l "$root/recovered.log" -w start >/dev/null
  for ((i=0;i<60;i++)); do [[ $(sql -c 'SELECT pg_is_in_recovery()' 2>/dev/null || true) == f ]] && break; sleep 1; done
  [[ $(sql -c 'SELECT pg_is_in_recovery()') == f ]]
  [[ $(digest postgres) == "$expected" ]]
  [[ $(sql -c 'SELECT count(*) FROM app_records') == 1001 ]]
fi
printf 'PASS synthetic=%s recovery_gap_seconds=%s recovery_elapsed_seconds=%s digest=%s\n' "$mode" "$((incident-recovery_point))" "$SECONDS" "$expected"
