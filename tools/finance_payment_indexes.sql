-- Optional PostgreSQL index; validate in an isolated database first.
-- Run in autocommit, never at application startup or on production without approval.
-- Include deleted rows: payment IDs on tombstones are checked for replay protection.
CREATE INDEX CONCURRENTLY IF NOT EXISTS app_records_finance_payment_entries_gin
  ON app_records USING gin ((data_json->'paymentLedger'->'entries') jsonb_path_ops)
  WHERE entity IN ('receivables','payables');
