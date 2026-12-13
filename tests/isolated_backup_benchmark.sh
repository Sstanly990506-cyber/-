#!/usr/bin/env bash
# Never accept an existing server, remote or key. Requires non-root PostgreSQL tools.
set -euo pipefail
umask 077
root=$(mktemp -d)
export HOME="$root" PGHOST="$root" PGDATABASE=postgres PGUSER=$(id -un)
export GNUPGHOME="$root/gnupg" RCLONE_CONFIG="$root/rclone.conf"
mkdir "$GNUPGHOME"
unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGOPTIONS PGPASSWORD
initdb -U "$PGUSER" -D "$root/db" -A trust --locale=C -E UTF8 >/dev/null
pg_ctl -D "$root/db" -l "$root/log" -o "-k $root -h ''" start
trap 'pg_ctl -D "$root/db" stop; gpgconf --kill all; rm -rf -- "$root"' EXIT
psql -X -v ON_ERROR_STOP=1 <<'SQL'
CREATE TABLE app_records(entity text,record_id text,data_json jsonb,updated_at bigint,deleted boolean,PRIMARY KEY(entity,record_id));
INSERT INTO app_records SELECT e, i::text,jsonb_build_object('orderNumber','F-'||i,'orderId',i::text),i,false
FROM generate_series(1,50000) i CROSS JOIN (VALUES ('orders'),('receivables')) t(e);
ANALYZE app_records;
SQL
cat >"$root/load.sql" <<'SQL'
\set i random(1,50000)
SELECT record_id FROM app_records WHERE entity='orders' AND NOT deleted AND lower(btrim(data_json->>'orderNumber'))='f-'||:i;
SELECT record_id FROM app_records WHERE entity='receivables' AND NOT deleted AND data_json->>'orderId'=(:i)::text;
SELECT record_id FROM app_records WHERE entity='receivables' AND NOT deleted AND lower(btrim(data_json->>'orderNumber'))='f-'||:i;
SQL
for phase in baseline indexed; do
  if [[ $phase == indexed ]]; then
    psql -X -v ON_ERROR_STOP=1 -f tools/order_save_indexes.sql -c 'ANALYZE app_records'
  fi
  echo "$phase"
  pgbench -n -c 4 -j 2 -t 25 -f "$root/load.sql" postgres
done
gpg --batch --passphrase '' --quick-generate-key 'Fixture <fixture@example.invalid>' rsa2048 encr 1d
export BACKUP_FINGERPRINT=$(gpg --with-colons --list-keys | awk -F: '/^fpr/{print $10;exit}')
printf '[sandbox]\ntype = local\n' >"$RCLONE_CONFIG"
export BACKUP_REMOTE="sandbox:$root/mock"
file=$(bash tools/backup_offsite.sh)
createdb recovered
gpg --batch --decrypt "$root/mock/$file" | pg_restore --exit-on-error --no-owner -d recovered
for db in postgres recovered; do
  psql -X -d "$db" -v ON_ERROR_STOP=1 -Atc "COPY (SELECT * FROM app_records ORDER BY entity,record_id) TO STDOUT" | sha256sum >"$root/$db.sha"
done
cmp "$root/postgres.sha" "$root/recovered.sha"
echo 'Encrypted roundtrip and ordered row digest OK'
