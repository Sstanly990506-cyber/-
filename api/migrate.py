"""Apply the PostgreSQL schema and review legacy customer links."""

import argparse
import hashlib
import hmac
import json

from api import records
from api import storage
from api.errors import ApiError


def migrate_customer_links(apply=False, *, expected_preview=None):
    """Link exact, unique active customer names without rewriting display names."""
    records.ensure_record_storage()

    def plan(source):
        source = list(source)
        candidates, all_customers, name_groups, tax_groups = {}, set(), {}, {}
        for entity, rid, data in source:
            if entity != 'customers':
                continue
            all_customers.add(rid)
            name = str(data.get('name') or '').strip().casefold()
            tax = str(data.get('taxId') or '').strip()
            if name:
                name_groups.setdefault(name, []).append(rid)
                if data.get('active') is not False:
                    candidates.setdefault(name, []).append(rid)
            if tax:
                tax_groups.setdefault(tax, []).append(rid)
        duplicates = [{'field': field, 'value': value, 'ids': sorted(ids)}
                      for field, groups in (('name', name_groups), ('taxId', tax_groups))
                      for value, ids in sorted(groups.items()) if len(ids) > 1]
        writes = []
        matches = []
        unresolved = []
        for entity, rid, data in source:
            if entity == 'orders':
                fields = {
                    'billingCustomerId': data.get('billingCustomer') or data.get('upstream'),
                    'upstreamCustomerId': data.get('upstream'),
                    'downstreamCustomerId': data.get('downstream'),
                }
            elif entity == 'lineDestinations' and data.get('accessMode') != 'internal':
                fields = {'customerId': data.get('customerName')}
            else:
                continue
            additions = {}
            for field, label in fields.items():
                name = str(label or '').strip().casefold()
                existing_id = data.get(field)
                if existing_id:
                    if not isinstance(existing_id, str) or existing_id not in all_customers:
                        unresolved.append({'entity': entity, 'id': rid, 'field': field, 'reason': 'missingId'})
                    continue
                if not name:
                    continue
                ids = candidates.get(name, ())
                if len(ids) == 1:
                    additions[field] = ids[0]
                else:
                    unresolved.append({'entity': entity, 'id': rid, 'field': field,
                                       'reason': 'ambiguous' if ids else 'unmatched'})
            if additions:
                writes.append((entity, rid, {**data, **additions}))
                matches.append((entity, rid, additions))
        unresolved.sort(key=lambda row: (row['entity'], row['id'], row['field']))
        match_fields = sum(len(fields) for _, _, fields in matches)
        plan_json = json.dumps([sorted(matches), unresolved, duplicates], sort_keys=True).encode()
        preview = hashlib.sha256(plan_json).hexdigest()
        if expected_preview is not None and not hmac.compare_digest(preview, expected_preview):
            raise ApiError('客戶配對結果已變更，請重新預覽。', 409)
        return writes, unresolved, match_fields, preview, duplicates

    entities = ('customers', 'orders', 'lineDestinations')
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            if apply:
                records.lock_record_entities(cur, entities)
            cur.execute('SELECT entity, record_id, data_json FROM app_records WHERE entity=ANY(%s) AND NOT deleted',
                        (list(entities),))
            writes, unresolved, fields, preview, duplicates = plan((row['entity'], row['record_id'], row['data_json']) for row in cur.fetchall())
            if apply and writes:
                tick = records.allocate_record_tick(cur)
                cur.executemany('UPDATE app_records SET data_json=%s, updated_at=%s WHERE entity=%s AND record_id=%s',
                                ((storage.Jsonb(data), tick + i, entity, rid)
                                 for i, (entity, rid, data) in enumerate(writes)))
    else:
        with records.RECORDS_LOCK:
            source = records._load_local()
            writes, unresolved, fields, preview, duplicates = plan((entity, rid, entry['data']) for entity in entities
                                                       for rid, entry in source.get(entity, {}).items() if not entry.get('deleted'))
            if apply and writes:
                tick = records.local_record_tick(source)
                for i, (entity, rid, data) in enumerate(writes):
                    source[entity][rid] = {'data': data, 'updatedAt': tick + i, 'deleted': False}
                records._write_local(source)
    return {'applied': apply, 'recordsWithMatches': len(writes), 'fieldsWithMatches': fields,
            'unresolved': unresolved, 'duplicateCustomers': duplicates, 'preview': preview}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--customer-links', action='store_true', help='預覽可連結的工單與 LINE 群組。')
    parser.add_argument('--apply', action='store_true', help='寫入預覽中可唯一核對的關聯。')
    args = parser.parse_args()
    if args.apply and not args.customer_links:
        parser.error('--apply 必須與 --customer-links 一起使用。')
    if args.customer_links:
        print(json.dumps(migrate_customer_links(args.apply), ensure_ascii=False))
        return
    if not storage.DATABASE_URL:
        raise SystemExit('請設定 DATABASE_URL 後再執行資料庫遷移。')
    storage.ensure_storage()
    records.migrate_record_schema()
    print('資料庫遷移已完成。')


if __name__ == '__main__':
    main()
