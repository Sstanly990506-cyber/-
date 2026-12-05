"""Verify receivable selection, invoice isolation, and LINE click locking."""
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from order_save_browser_smoke import PASSWORD, ROOT, wait_for_server


def populate(directory):
    orders = {
        'a': dict(id='a', orderNumber='ABC01', billingCustomer='甲公司', billingCustomerId='customer-a', totalPrice=100),
        'b': dict(id='b', orderNumber='ABC02', billingCustomer='乙公司', totalPrice=800),
        'same-name': dict(id='same-name', orderNumber='ABC03', billingCustomer='甲公司', billingCustomerId='other-customer', totalPrice=25),
        'legacy': dict(id='legacy', orderNumber='ABC04', billingCustomer='甲公司', totalPrice=50),
    }
    snapshot = {
        rid: {'data': {**order, 'status': '已完成', 'orderDate': '2026-11-15'},
              'updatedAt': 1000, 'deleted': False}
        for rid, order in orders.items()
    }
    customers = {rid: {'data': {'id': rid, 'name': '甲公司', 'taxId': tax_id}, 'updatedAt': 900, 'deleted': False}
                 for rid, tax_id in [('customer-a', '12345678'), ('other-customer', '87654321')]}
    receivable = {'id':'auto-order-a', 'orderId':'a', 'orderNumber':'ABC01', 'customer':'甲公司',
                  'source':'auto-order', 'date':'2026-11-20', 'amount':90, 'received':40}
    receivables = {receivable['id']: {'data':receivable, 'updatedAt':1000, 'deleted':False}}
    (directory / 'records.json').write_text(json.dumps({'orders':snapshot, 'customers':customers,
                                                       'receivables':receivables}), encoding='utf-8')


def verify(page, base):
    page.on('dialog', lambda dialog: dialog.accept(PASSWORD) if dialog.type == 'prompt' else dialog.accept())
    page.goto(base)
    page.locator('#username').fill('admin')
    page.locator('#password').fill(PASSWORD)
    page.locator('#loginForm button[type=submit]').click()
    detail_reads = []
    page.on('request', lambda request: detail_reads.append(request.url) if request.url.endswith('/api/finance/data') else None)
    with page.expect_response(lambda response: '/api/finance/overview?' in response.url) as overview:
        page.locator('[data-target="financeView"]').click()
    assert overview.value.ok
    assert set(overview.value.json()) == {'ok', 'summary'}
    finance = page.locator('#financeView')
    expect(page.locator('#kpiIncome')).to_have_text('0')
    finance.locator('[data-finance-screen="billing"]').first.click()
    expect(page.locator('#financeBillingScreen')).to_be_visible()
    assert detail_reads == []
    finance.locator('[data-finance-screen="entry"]').first.click()
    number = page.locator('#recvOrderNumber')
    number.fill('ABC0')
    expect(page.locator('#recvAmount')).to_have_value('')
    number.fill('ABC02')
    expect(page.locator('#recvAmount')).to_have_value('800')
    number.fill('ABC01')
    expect(page.locator('#recvCustomer')).to_have_value('甲公司')
    expect(page.locator('#recvAmount')).to_have_value('90')
    expect(page.locator('#recvReceived')).to_have_value('40')
    expect(page.locator('#recvDate')).to_have_value('2026-11-20')
    with page.expect_response(lambda response: '/api/data/receivables/' in response.url and response.request.method == 'PUT') as saved:
        page.locator('#receivableForm button[type=submit]').click()
    assert saved.value.ok
    entry = saved.value.request.post_data_json
    assert (entry['orderNumber'], entry['customer'], entry['amount']) == ('ABC01', '甲公司', 90)
    assert entry['received'] == 40 and entry['date'] == '2026-11-20'
    assert detail_reads == []

    with page.expect_response(lambda response: '/api/finance/reports?' in response.url) as reports:
        finance.locator('[data-finance-screen="workspace"]').first.click()
    assert reports.value.ok and detail_reads == []
    with page.expect_response(lambda response: response.url.endswith('/api/finance/invoice')) as invoices:
        page.locator('#loadInvoiceOrdersBtn').click()
    assert invoices.value.ok
    expect(page.locator('[data-invoice-order-id="legacy"]')).to_be_disabled()
    page.locator('[data-invoice-order-id="a"]').check()
    expect(page.locator('#invoiceBuyerTaxId')).to_have_value('12345678')
    expect(page.locator('[data-invoice-order-id="b"]')).to_be_disabled()
    expect(page.locator('[data-invoice-order-id="same-name"]')).to_be_disabled()
    with page.expect_response(lambda response: response.url.endswith('/api/finance/invoice?all=1')) as all_invoices:
        page.locator('#invoiceSelectAllBtn').click()
    assert all_invoices.value.ok
    expect(page.locator('#invoiceSelectAllBtn')).to_be_enabled()
    expect(page.locator('#invoiceSelectSummary')).to_contain_text('已選 1 筆')
    with page.expect_popup() as popup:
        page.locator('#exportInvoiceBtn').click()
    expect(popup.value.locator('body')).to_contain_text('ABC01')
    expect(popup.value.locator('body')).not_to_contain_text('ABC02')
    expect(popup.value.locator('body')).not_to_contain_text('ABC03')
    expect(popup.value.locator('body')).not_to_contain_text('ABC04')
    popup.value.close()

    finance.locator('[data-finance-screen="concerns"]').first.click()
    requests = []
    def intercept(route):
        requests.append(route.request.post_data_json)
        if len(requests) == 1:
            route.fulfill(json={'ok': False, 'sent': 1, 'failed': [{'id': 'remaining'}]})
        else:
            route.fulfill(json={'ok': True, 'sent': 1, 'failed': []})

    page.route('**/api/line/push', intercept)
    button = page.locator('#sendLineReminderBtn')
    button.evaluate('(button) => { button.click(); button.click(); }')
    expect(button).to_be_enabled()
    assert len(requests) == 1 and requests[0]['manual'] and requests[0]['requestId'], requests
    page.reload()
    page.locator('#username').fill('admin')
    page.locator('#password').fill(PASSWORD)
    page.locator('#loginForm button[type=submit]').click()
    page.locator('[data-target="financeView"]').click()
    finance.locator('[data-finance-screen="concerns"]').first.click()
    button.click()
    expect(button).to_be_enabled()
    assert requests[1] == {**requests[0], 'destinations': ['remaining']}, requests
    assert detail_reads == []


def main():
    with tempfile.TemporaryDirectory(prefix='sq-finance-') as directory:
        populate(Path(directory))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=directory, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   FINANCE_MODULE_PASSWORD=PASSWORD, APP_SESSION_SECRET='local-finance-fixture')
        with subprocess.Popen([sys.executable, 'api_server.py', '--host', '127.0.0.1', '--port', str(port)],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
            try:
                wait_for_server(base, server)
                with sync_playwright() as p:
                    browser = p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium') or None)
                    verify(browser.new_page(), base)
                    browser.close()
            finally:
                server.terminate()
    print('Finance summary and deferred details, receivable and invoice selection, and LINE retry after reload: OK')


if __name__ == '__main__':
    main()
