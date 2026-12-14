"""Synthetic 50k-order pagination and query-plan verification.
Uses only a session-local temporary table; no persistent schema or production data.
"""
import json
import os
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from api import records, storage


@unittest.skipUnless(os.environ.get('AUDIT_TEST_DATABASE_URL'), 'disposable PostgreSQL not configured')
class PaginationPerformanceTests(unittest.TestCase):
    def test_fifty_thousand_orders_and_optional_index_plans(self):
        url = os.environ['AUDIT_TEST_DATABASE_URL']
        with storage.connect(url, row_factory=storage.dict_row) as conn:
            conn.execute('''CREATE TEMP TABLE app_records (
                entity text NOT NULL, record_id text NOT NULL, data_json jsonb NOT NULL,
                updated_at bigint NOT NULL, deleted boolean NOT NULL DEFAULT false,
                PRIMARY KEY(entity, record_id)) ON COMMIT DROP''')
            conn.execute("""INSERT INTO app_records
                SELECT 'orders', 'o-'||lpad(i::text,6,'0'),
                jsonb_build_object('orderNumber','FIX-'||lpad(i::text,6,'0'),
                    'status',CASE WHEN i%2=0 THEN '未完成' ELSE '已完成' END),
                i/10, i>50000 FROM generate_series(1,51000) i""")
            conn.execute("""INSERT INTO app_records
                SELECT 'customers', 'c-'||i, jsonb_build_object('name','Fixture '||i), i, false
                FROM generate_series(1,1000) i""")
            conn.execute('CREATE INDEX ON app_records(entity, updated_at)')
            conn.execute('CREATE INDEX ON app_records(entity, deleted)')
            conn.execute('ANALYZE app_records')
            status_expr = "COALESCE(NULLIF(btrim(data_json->>'status'), ''), '未完成')"
            queries = {
                'first': ("SELECT record_id,data_json,updated_at FROM app_records WHERE entity=%s AND deleted=FALSE "
                          "ORDER BY updated_at DESC,record_id LIMIT 101 OFFSET 0", ('orders',)),
                'status': (f"SELECT record_id,data_json,updated_at FROM app_records WHERE entity=%s AND deleted=FALSE AND {status_expr}=%s "
                           "ORDER BY updated_at DESC,record_id LIMIT 101 OFFSET 0", ('orders','未完成')),
                'keyset': ("SELECT record_id,data_json,updated_at FROM app_records WHERE entity=%s AND deleted=FALSE "
                           "AND (updated_at<%s OR (updated_at=%s AND record_id>%s)) "
                           "ORDER BY updated_at DESC,record_id LIMIT 101 OFFSET 0", ('orders',2500,2500,'o-025005')),
                'keysetBound': ("SELECT record_id,data_json,updated_at FROM app_records WHERE entity=%s AND deleted=FALSE "
                                "AND updated_at<=%s AND (updated_at<%s OR record_id>%s) "
                                "ORDER BY updated_at DESC,record_id LIMIT 101 OFFSET 0", ('orders',2500,2500,'o-025005')),
                'count': ("SELECT count(*) FROM app_records WHERE entity=%s AND deleted=FALSE", ('orders',)),
            }

            def measure(phase):
                report = {}
                for name, (query, params) in queries.items():
                    plan = conn.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+query, params).fetchone()['QUERY PLAN'][0]
                    self.assertGreaterEqual(plan['Execution Time'], 0)
                    report[name] = {'executionMs':plan['Execution Time'], 'planningMs':plan['Planning Time'],
                                    'plan':plan['Plan']}
                print('Pagination benchmark '+phase+': '+json.dumps(report, ensure_ascii=False))

            measure('baseline')
            script = (Path(__file__).resolve().parents[1]/'tools/order_pagination_indexes.sql').read_text()
            # Run the exact candidate expressions against the temporary table;
            # PostgreSQL does not need concurrent index creation for a temp table.
            conn.execute(script.replace('CREATE INDEX CONCURRENTLY','CREATE INDEX'))
            conn.execute('ANALYZE app_records')
            measure('indexed')
            old_query, old_params = queries['keyset']
            new_query, new_params = queries['keysetBound']
            self.assertEqual(conn.execute(old_query, old_params).fetchall(),
                             conn.execute(new_query, new_params).fetchall())

            with patch.object(storage,'DATABASE_URL',url), patch.object(records,'ensure_record_storage'), \
                    patch.object(storage,'get_read_connection',side_effect=lambda: nullcontext(conn)):
                first = records.list_records('orders',page_size=100)
                second = records.list_records('orders',page=2,page_size=100,after=first['nextCursor'])
                middle = records.list_records('orders',page=251,page_size=100,after=(2500,'o-025005'))
                last = records.list_records('orders',page=500,page_size=100)
                pending = records.list_records('orders',page_size=100,order_status='未完成')
                searched = records.list_records('orders',query='FIX-050000')
                self.assertEqual(first['total'],50000)
                self.assertEqual(first['pages'],500)
                self.assertEqual(len(first['items']),100)
                self.assertEqual(len(last['items']),100)
                self.assertIsNone(last['nextCursor'])
                self.assertEqual(pending['total'],25000)
                self.assertTrue(all(r['status']=='未完成' for r in pending['items']))
                self.assertEqual([r['orderNumber'] for r in searched['items']],['FIX-050000'])
                expected = conn.execute("SELECT record_id FROM app_records WHERE entity='orders' AND NOT deleted "
                                        "ORDER BY updated_at DESC,record_id LIMIT 200").fetchall()
                self.assertEqual([r['id'] for r in first['items']+second['items']],
                                 [r['record_id'] for r in expected])
                self.assertEqual([r['id'] for r in middle['items']],
                                 [r['record_id'] for r in conn.execute(old_query, old_params).fetchall()[:100]])


if __name__ == '__main__':
    unittest.main()
