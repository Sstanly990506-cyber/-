-- Optional pagination indexes; evaluate EXPLAIN ANALYZE before installation.
-- Apply only with separate DBA approval, outside a transaction, one at a time.
CREATE INDEX CONCURRENTLY IF NOT EXISTS app_records_active_page_idx
  ON app_records (entity, updated_at DESC, record_id)
  WHERE NOT deleted;

CREATE INDEX CONCURRENTLY IF NOT EXISTS app_records_active_order_status_page_idx
  ON app_records ((COALESCE(NULLIF(btrim(data_json->>'status'), ''), '未完成')),
                  updated_at DESC, record_id)
  WHERE entity='orders' AND NOT deleted;
