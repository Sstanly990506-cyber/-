"""Bounded reads for internal LINE queries. Customer portals use their own scope."""
from api import records, storage

ORDER_FIELDS = ['orderNumber', 'itemName', 'orderDate', 'billingCustomer', 'upstream',
                'downstream', 'address', 'status', 'updatedAt']
CLOSED = ['已完成', '完成', '已送出', '已出貨', '送出', '已取消', '取消']


def order_list(keyword, size, *, kind='', day=None, overdue=False):
    records.ensure_record_storage()
    where = ["entity='orders'", "NOT deleted"]
    params = []
    if keyword:
        where.append("""EXISTS (SELECT 1 FROM unnest(%s::text[]) AS fields(field)
                      WHERE strpos(lower(data_json->>field), %s)>0)""")
        params.extend([ORDER_FIELDS, keyword.strip().lower()])
    status = "btrim(coalesce(data_json->>'status',''))"
    if kind in ('pending', 'delivery'):
        where.append(f'NOT ({status} = ANY(%s))')
        params.append(CLOSED)
        if kind == 'delivery':
            where.append("""coalesce(nullif(data_json->>'orderNumber',''),
                          nullif(data_json->>'downstream',''),nullif(data_json->>'address','')) IS NOT NULL""")
    elif kind:
        aliases = {'已送出': ['已送出', '已出貨', '送出'], '已完成': ['已完成', '完成']}
        where.append(f'{status} = ANY(%s)')
        params.append(aliases.get(kind, [kind]))
    date = "coalesce(nullif(data_json->>'orderDate',''),nullif(data_json->>'deliveryDate',''),'9999-99-99')"
    if day:
        operator = '<' if overdue else '='
        where.append(f'app_business_day(left(btrim({date}),10)) {operator} %s')
        params.append(day)
    sort = 'updated_at DESC, record_id'
    if kind and kind != 'pending':
        sort = f"{date}, coalesce(data_json->>'orderNumber',''), " + sort
    count = 'count(*) OVER ()' if kind else 'NULL'
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        cur.execute(f"""SELECT record_id, data_json, updated_at, {count} AS total
                    FROM app_records WHERE {' AND '.join(where)} ORDER BY {sort} LIMIT %s""",
                    [*params, size])
        rows = cur.fetchall()
    items = [dict(r['data_json'], id=r['record_id'], _updatedAt=r['updated_at']) for r in rows]
    return items, (rows[0]['total'] if rows and kind else len(items))


def receipt_scope(keyword):
    """Single statement snapshot. Include other customers sharing an order ID
    or a legacy number, even when the receipt overrides the billing name.
    The caller still reconciles and filters before returning any results.
    """
    records.ensure_record_storage()
    # Search only textual company queries here. Numeric/metadata searches can
    # also match computed fields, so retain their full reconciliation path.
    term = ''.join(keyword.split())
    spaces = ''.join(chr(i) for i in (*range(9, 14), *range(28, 33), 133, 160, 5760,
                     *range(8192, 8203), 8232, 8233, 8239, 8287, 12288))
    # The term contains only CJK and digits. LIKE is a cheap superset of
    # whitespace-insensitive matching; the final Python filter is authoritative.
    pattern = '%' + '%'.join(term[:12]) + '%'
    query = """
        WITH candidates AS MATERIALIZED (
          SELECT entity, record_id,
            CASE WHEN entity='orders' THEN record_id ELSE nullif(data_json->>'orderId','') END AS oid,
            lower(coalesce(nullif(btrim(data_json->>'orderNumber', %s),''),
                 CASE WHEN entity='orders' THEN 'ORDER-' || record_id END)) AS num,
            CASE WHEN entity='orders' THEN
                concat_ws('|',coalesce(nullif(data_json->>'billingCustomer',''),nullif(data_json->>'downstream',''),data_json->>'upstream'),data_json->>'orderDate')
                 ELSE concat_ws('|',data_json->>'customer',data_json->>'note',data_json->>'dueDate',data_json->>'date') END AS label
          FROM app_records WHERE NOT deleted AND entity IN ('orders','receivables')
        ), hits AS (
          SELECT entity,record_id,oid,num FROM candidates
          WHERE label LIKE %s OR num LIKE %s
        ), numbers AS (
          SELECT num FROM hits UNION
          SELECT num FROM candidates WHERE entity='orders' AND oid IN (SELECT oid FROM hits)
        ), ids AS (
          SELECT oid FROM hits UNION
          SELECT oid FROM candidates WHERE entity='orders' AND num IN (SELECT num FROM numbers)
        )
        SELECT r.entity,r.record_id,r.data_json,r.updated_at
        FROM candidates c JOIN app_records r USING(entity,record_id)
        WHERE c.oid IN (SELECT oid FROM ids)
          OR (c.oid IS NULL AND c.num IN (SELECT num FROM numbers))
          OR (c.entity,c.record_id) IN (SELECT entity,record_id FROM hits)
        ORDER BY r.entity,r.updated_at DESC,r.record_id"""
    result = {'orders': [], 'receivables': []}
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        cur.execute(query, (spaces, pattern, pattern))
        for row in cur.fetchall():
            result[row['entity']].append(dict(row['data_json'], id=row['record_id'], _updatedAt=row['updated_at']))
    return result
