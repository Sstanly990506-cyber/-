"""Append-only inventory history, captured with each storage transaction."""
from datetime import datetime, timezone


def inventory_snapshot(row):
    if row is None:
        return None
    data = row.get('data') or {}
    return {'material': data.get('material') or data.get('name'),
            'stock': data.get('stock'), 'safetyStock': data.get('safetyStock'),
            'unit': data.get('unit'), 'deleted': bool(row.get('deleted'))}


def local_movement(previous, current, actor=None):
    """Carry history forward across edits, tombstones and backup restoration."""
    before, after = inventory_snapshot(previous), inventory_snapshot(current)
    history = list((previous or {}).get('inventoryHistory', []))
    if before != after:
        history.append({'movementId': current['updatedAt'], 'version': current['updatedAt'],
                        'before': before, 'after': after, 'actor': actor or 'system',
                        'changedAt': datetime.now(timezone.utc).isoformat()})
    current['inventoryHistory'] = history
    return current


def install_postgres_ledger(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS app_inventory_movements (
        movement_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        inventory_id TEXT NOT NULL,
        version BIGINT NOT NULL,
        before_snapshot JSONB,
        after_snapshot JSONB,
        actor TEXT NOT NULL,
        changed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
    )""")
    cur.execute("""CREATE INDEX IF NOT EXISTS app_inventory_movements_item_idx
        ON app_inventory_movements(inventory_id, movement_id DESC)""")
    cur.execute("""CREATE OR REPLACE FUNCTION app_inventory_snapshot(data JSONB, deleted BOOLEAN)
        RETURNS JSONB LANGUAGE sql IMMUTABLE AS $$
        SELECT jsonb_build_object('material', COALESCE(NULLIF(data->>'material',''),data->>'name'),
                                  'stock',data->'stock','safetyStock',data->'safetyStock',
                                  'unit',data->'unit','deleted',deleted)
        $$""")
    cur.execute("""CREATE OR REPLACE FUNCTION app_capture_inventory_movement()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE previous_snapshot JSONB; next_snapshot JSONB;
                item_id TEXT; item_version BIGINT;
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                previous_snapshot := app_inventory_snapshot(OLD.data_json, OLD.deleted);
                item_id := OLD.record_id;
                item_version := OLD.updated_at;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                next_snapshot := app_inventory_snapshot(NEW.data_json, NEW.deleted);
                item_id := NEW.record_id;
                item_version := NEW.updated_at;
            END IF;
            IF previous_snapshot IS DISTINCT FROM next_snapshot THEN
                INSERT INTO app_inventory_movements(inventory_id,version,before_snapshot,after_snapshot,actor)
                VALUES (item_id,item_version,previous_snapshot,next_snapshot,
                        COALESCE(NULLIF(current_setting('sanqing.inventory_actor',true),''),'system'));
            END IF;
            RETURN NULL;
        END; $$""")
    cur.execute("""CREATE OR REPLACE FUNCTION app_reject_inventory_history_change()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'inventory movement history is append-only';
            RETURN NULL;
        END; $$""")
    for name, operation, condition in (
        ('app_inventory_insert_log', 'INSERT', "NEW.entity='inventory'"),
        ('app_inventory_update_log', 'UPDATE', "NEW.entity='inventory'"),
        ('app_inventory_delete_log', 'DELETE', "OLD.entity='inventory'"),
    ):
        cur.execute(f'DROP TRIGGER IF EXISTS {name} ON app_records')
        cur.execute(f"""CREATE TRIGGER {name} AFTER {operation} ON app_records
            FOR EACH ROW WHEN ({condition}) EXECUTE FUNCTION app_capture_inventory_movement()""")
    cur.execute('DROP TRIGGER IF EXISTS app_inventory_history_protected ON app_inventory_movements')
    cur.execute("""CREATE TRIGGER app_inventory_history_protected
        BEFORE UPDATE OR DELETE OR TRUNCATE ON app_inventory_movements
        FOR EACH STATEMENT EXECUTE FUNCTION app_reject_inventory_history_change()""")
    # A baseline is a snapshot at migration time, not invented prior history.
    cur.execute("""INSERT INTO app_inventory_movements(inventory_id,version,after_snapshot,actor)
        SELECT r.record_id,r.updated_at,app_inventory_snapshot(r.data_json,r.deleted),'migration-baseline'
        FROM app_records r WHERE r.entity='inventory' AND NOT r.deleted
        AND NOT EXISTS (SELECT 1 FROM app_inventory_movements m WHERE m.inventory_id=r.record_id)""")
