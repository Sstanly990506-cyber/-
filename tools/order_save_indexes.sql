-- Optional, standalone PostgreSQL optimization. Never run during app startup.
-- Run each statement in autocommit mode. These expressions must match the
-- trimmed, case-insensitive lookups for both manual and auto-linked payments.
CREATE INDEX CONCURRENTLY IF NOT EXISTS app_records_active_order_number_ci
  ON app_records ((lower(btrim(data_json->>'orderNumber'))))
  WHERE entity='orders' AND NOT deleted;
CREATE INDEX CONCURRENTLY IF NOT EXISTS app_records_active_receivable_order
  ON app_records ((data_json->>'orderId'))
  WHERE entity='receivables' AND NOT deleted;
CREATE INDEX CONCURRENTLY IF NOT EXISTS app_records_active_receivable_number_ci
  ON app_records ((lower(btrim(data_json->>'orderNumber'))))
  WHERE entity='receivables' AND NOT deleted;
