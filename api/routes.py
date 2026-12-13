"""Shared API route table for Flask, Vercel, and the built-in HTTP server."""
from api.log_service import log_page_payload, import_audits_payload, mark_events_read_payload
from api.presence import presence_payload
from api.order_draft_key import line_push_key_payload, order_draft_key_payload

from api.local_ai import public_config, demo_session, chat_payload, preview_payload, confirm_payload, stop_payload, session_payload, ticket_payload

from api.service import (
    company_suggestions, order_versions, revert_version, check_save_payload, customer_activity, recycle_page, restore_deleted_order,
    backup_payload,
    bootstrap_payload,
    capacity_payload,
    changes_payload,
    dashboard_payload,
    operations_summary_payload,
    clear_test_data_payload,
    configure_line_destination_payload,
    customer_links_payload,
    execute_trip_payload,
    inventory_export_payload,
    inventory_import_payload,
    inventory_movement_payload,
    inventory_history_payload,
    trip_orders_payload,
    get_state_payload,
    health_payload,
    import_customers_payload,
    line_status_payload,
    line_tasks_page_payload,
    line_task_history_payload,
    resolve_line_task_payload,
    optimize_trip_payload,
    pricing_quote_payload,
    order_hint_payload,
    recognize_order_payload,
    recognize_order_status_payload,
    report_order_correction_payload,
    report_payload,
    finance_data_payload,
    finance_entry_payload,
    finance_reports_payload,
    finance_invoice_payload,
    finance_concerns_payload,
    finance_action_payload,
    finance_movements_payload,
    finance_overview_payload,
    finance_statement_orders_payload,
    restore_backup_payload,
    restore_points_payload,
    restore_preview_payload,
    reorder_orders_payload,
    move_order_payload,
    send_line_payload,
    update_state_payload,
    user_action_payload,
)


def query_value(query, key, default=''):
    value = query.get(key, default)
    if isinstance(value, list):
        return value[0] if value else default
    return value if value is not None else default


def cursor_values(query):
    return query_value(query, 'afterTick'), query_value(query, 'afterId')


def log_filters(query):
    keys = ('page', 'export', 'revision', 'start', 'end', 'field', 'user', 'keyword', 'anomaly', 'level')
    return {key: query_value(query, key) for key in keys}


GET_ROUTES = {
    '/api/inventory/history': lambda token, query: (inventory_history_payload, (token,query_value(query,'id'),*cursor_values(query))),
    "/api/company-suggestions": lambda token, query: (company_suggestions, (token,query_value(query,"q"))),
    '/api/customer-activity': lambda token, query: (customer_activity, (token, query_value(query, 'customerId'))),
    '/api/admin/order-versions': lambda token, query: (order_versions, (token, query_value(query,'number'))),
    '/api/admin/deleted-orders': lambda token, query: (recycle_page, (token,*cursor_values(query))),
    '/api/save-check': lambda token, query: (check_save_payload, (token, query_value(query, 'entity'), query_value(query, 'id'))),
    '/api/logs/audits': lambda token, query: (log_page_payload, (token, 'audits', log_filters(query))),
    '/api/logs/events': lambda token, query: (log_page_payload, (token, 'events', log_filters(query))),
    '/api/line/push-key': lambda token, query: (line_push_key_payload, (token,)),
    '/api/orders/draft-key': lambda token, query: (order_draft_key_payload, (token,)),
    '/api/local-ai/session': lambda token, query: (session_payload, (token,)),
    '/api/local-ai/config': lambda token, query: (public_config, (token, query)),
    '/api/health': lambda token, query: (health_payload, ()),
    '/health': lambda token, query: (health_payload, ()),
    '/api/bootstrap': lambda token, query: (bootstrap_payload, (token,)),
    '/api/inventory/export': lambda token, query: (
        inventory_export_payload, (token, query_value(query, 'q'), query_value(query, 'page', '1'), *cursor_values(query),
                                   query_value(query, 'snapshot'), query_value(query, 'sort')),
    ),
    '/api/trips/orders': lambda token, query: (
        trip_orders_payload,
        (token, query_value(query, 'page', '1'), query_value(query, 'q'), query_value(query, 'selected'),
         *cursor_values(query)),
    ),
    '/api/operations/summary': lambda token, query: (operations_summary_payload, (token,)),
    '/api/dashboard': lambda token, query: (dashboard_payload, (token,)),
    '/api/state': lambda token, query: (get_state_payload, (token,)),
    '/state': lambda token, query: (get_state_payload, (token,)),
    '/api/admin/backup': lambda token, query: (backup_payload, (token,)),
    '/api/admin/customer-links': lambda token, query: (customer_links_payload, (token,)),
    '/api/admin/restore-points': lambda token, query: (restore_points_payload, (token, query_value(query, 'id'))),
    '/api/admin/capacity': lambda token, query: (capacity_payload, (token,)),
    '/api/changes': lambda token, query: (
        changes_payload,
        (token, query_value(query, 'since', '0'), query_value(query, 'limit', '1000')),
    ),
    '/api/finance/statement-orders': lambda token, query: (
        finance_statement_orders_payload,
        (token, query_value(query, 'customerId'), query_value(query, 'month'), query_value(query, 'includePending')),
    ),
    '/api/finance/data': lambda token, query: (finance_data_payload, (token,)),
    '/api/finance/movements': lambda token, query: (finance_movements_payload,(token,query_value(query,'entity'),query_value(query,'id'),*cursor_values(query))),
    '/api/finance/entry': lambda token, query: (finance_entry_payload, (token, query_value(query, 'number'))),
    '/api/finance/reports': lambda token, query: (finance_reports_payload, (
        token, query_value(query, 'start', None), query_value(query, 'end', None), query_value(query, 'month'),
        tuple(query_value(query, 'page' + suffix, '1') for suffix in ('A', 'B', 'C')),
        query_value(query, 'export'), query_value(query, 'customerId'),
    )),
    '/api/finance/invoice': lambda token, query: (finance_invoice_payload, (token, *cursor_values(query), query_value(query, 'all'))),
    '/api/finance/concerns': lambda token, query: (finance_concerns_payload, (
        token, query_value(query, 'start', None), query_value(query, 'end', None),
    )),
    '/api/finance/overview': lambda token, query: (
        finance_overview_payload, (token, query_value(query, 'start', None), query_value(query, 'end', None)),
    ),
    '/api/reports/summary': lambda token, query: (report_payload, (token,)),
    '/api/orders/recognize/status': lambda token, query: (
        recognize_order_status_payload,
        (token, query_value(query, 'id', '')),
    ),
    '/api/line/status': lambda token, query: (line_status_payload, (token,)),
    '/api/line/tasks': lambda token, query: (
        line_tasks_page_payload,
        (token, query_value(query, 'status', 'pending'), query_value(query, 'page', '1'), *cursor_values(query)),
    ),
    '/api/line/task-history': lambda token, query: (
        line_task_history_payload, (token, query_value(query, 'id'), query_value(query, 'page', '1'), *cursor_values(query)),
    ),
}


POST_ROUTES = {
    '/api/inventory/movement': lambda token, payload: (inventory_movement_payload,(token,payload)),
    '/api/admin/revert-version': lambda token, payload: (revert_version, (token,payload)),
    '/api/admin/recover-order': lambda token, payload: (restore_deleted_order, (token,payload)),
    '/api/logs/audits/import': lambda token, payload: (import_audits_payload, (token, payload)),
    '/api/logs/events/read': lambda token, payload: (mark_events_read_payload, (token, payload)),
    '/api/finance/action': lambda token, payload: (finance_action_payload, (token, payload)),
    '/api/line/tasks/resolve': lambda token, payload: (resolve_line_task_payload, (token, payload)),
    '/api/presence': lambda token, payload: (presence_payload, (token, payload)),
    '/api/orders/move': lambda token, payload: (move_order_payload, (token, payload)),
    '/api/orders/reorder': lambda token, payload: (reorder_orders_payload, (token, payload)),
    '/api/local-ai/ticket': lambda token, payload: (ticket_payload, (token, payload)),
    '/api/local-ai/stop': lambda token, payload: (stop_payload, (token, payload)),
    '/api/local-ai/demo-session': lambda token, payload: (demo_session, (token, payload)),
    '/api/local-ai/chat': lambda token, payload: (chat_payload, (token, payload)),
    '/api/local-ai/preview': lambda token, payload: (preview_payload, (token, payload)),
    '/api/local-ai/confirm': lambda token, payload: (confirm_payload, (token, payload)),
    '/api/state': lambda token, payload: (update_state_payload, (token, payload)),
    '/state': lambda token, payload: (update_state_payload, (token, payload)),
    '/api/users': lambda token, payload: (user_action_payload, (token, payload)),
    '/users': lambda token, payload: (user_action_payload, (token, payload)),
    '/api/admin/clear-test-data': lambda token, payload: (clear_test_data_payload, (token, payload)),
    '/api/admin/customer-links': lambda token, payload: (customer_links_payload, (token, payload or {})),
    '/api/admin/restore-preview': lambda token, payload: (restore_preview_payload, (token, payload)),
    '/api/admin/restore': lambda token, payload: (restore_backup_payload, (token, payload)),
    '/api/admin/import-customers': lambda token, payload: (import_customers_payload, (token, payload)),
    '/api/trips/optimize': lambda token, payload: (optimize_trip_payload, (token, payload)),
    '/trips/optimize': lambda token, payload: (optimize_trip_payload, (token, payload)),
    '/api/inventory/import': lambda token, payload: (inventory_import_payload, (token, payload)),
    '/api/trips/execute': lambda token, payload: (execute_trip_payload, (token, payload)),
    '/trips/execute': lambda token, payload: (execute_trip_payload, (token, payload)),
    '/api/orders/hint': lambda token, payload: (order_hint_payload, (token, payload)),
    '/api/pricing/quote': lambda token, payload: (pricing_quote_payload, (token, payload)),
    '/api/line/push': lambda token, payload: (send_line_payload, (token, payload)),
    '/api/line/destinations/configure': lambda token, payload: (configure_line_destination_payload, (token, payload)),
    '/api/orders/recognize': lambda token, payload: (recognize_order_payload, (token, payload)),
    '/api/orders/recognize/corrections': lambda token, payload: (
        report_order_correction_payload,
        (token, payload),
    ),
}


def resolve_get_route(path, token, query):
    factory = GET_ROUTES.get(path)
    return factory(token, query) if factory else None


def resolve_post_route(path, token, payload, peer=None):
    if peer is not None and path in ('/users', '/api/users'):
        return user_action_payload, (token, payload, peer)
    if path == '/api/admin/clear-test-data':
        return clear_test_data_payload, (token, payload, peer)
    if path == '/api/admin/restore':
        return restore_backup_payload, (token, payload, peer)
    factory = POST_ROUTES.get(path)
    return factory(token, payload) if factory else None
