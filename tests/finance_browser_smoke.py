"""Verify receivable selection, invoice isolation, and LINE click locking."""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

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
    for i in range(112):
        customers[f'z{i:03}'] = {'data':{'id':f'z{i:03}', 'name':f'測試廠商{i:03}'},'updatedAt':800,'deleted':False}
    customers['customer-b'] = {'data': {'id': 'customer-b', 'name': '乙公司'}, 'updatedAt': 900, 'deleted': False}
    day = datetime.now(ZoneInfo('Asia/Taipei')).date().isoformat()
    for rid, number in [('first', 'Old-1'), ('second', 'OLD-1')]:
        snapshot[rid] = {'data': dict(id=rid, orderNumber=number, status='已完成', orderDate=day,
                                      itemName=rid, billingCustomer='丙公司', totalPrice=100),
                         'updatedAt': 1000, 'deleted': False}
    receivables['orphan'] = {'data': dict(id='orphan', orderNumber='old-1', customer='丙公司',
                                         date=day, received=60, amount=100),
                             'updatedAt': 1000, 'deleted': False}
    (directory / 'records.json').write_text(json.dumps({'orders':snapshot, 'customers':customers,
                                                       'receivables':receivables}), encoding='utf-8')


def verify_monthly_output(page, base, headers):
    page.locator('#monthlyCustomer').select_option('customer-b')
    page.locator('#monthlyMonth').fill('2026-11')
    page.locator('#monthlyGenerateBtn').click()
    preview = page.locator('#monthlyPreview tr').last
    expect(preview.locator('td').nth(6)).to_have_text('800')
    order_url = base + '/api/data/orders/b'
    updated = page.request.put(order_url, headers=headers, data={'_expectedVersion': 1000, 'totalPrice': 999})
    assert updated.ok, updated.text()
    downloads = []
    page.on('download', lambda download: downloads.append(download))
    page.locator('#monthlyExportBtn').click()
    expect(preview.locator('td').nth(6)).to_have_text('999')
    expect(page.locator('#monthlySummary')).to_contain_text('核對最新預覽')
    assert not downloads
    with page.expect_download() as csv:
        page.locator('#monthlyExportBtn').click()
    assert '999' in csv.value.path().read_text(encoding='utf-8-sig')

    changed = page.request.put(base + '/api/data/customers/customer-b', headers=headers,
                               data={'_expectedVersion': 900, 'name': '乙公司', 'address': '月底新地址'})
    assert changed.ok, changed.text()
    page.locator('#monthlyPrintBtn').click()
    expect(page.locator('#monthlyCustomerDetails')).to_contain_text('月底新地址')
    expect(page.locator('#monthlySummary')).to_contain_text('核對最新預覽')
    with page.expect_popup() as printed:
        page.locator('#monthlyPrintBtn').click()
    expect(printed.value.locator('body')).to_contain_text('月底新地址')
    expect(printed.value.locator('body')).to_contain_text('999')
    printed.value.close()


def verify_receipt_draft(page, base, headers, dialogs):
    held = []
    entry_url = base + '/api/finance/entry?number=ABC01'
    page.route(entry_url, lambda route: held.append(route), times=1)
    with page.expect_request(entry_url):
        page.locator('#recvOrderNumber').fill('ABC01')
    field = page.locator('#recvReceived')
    field.fill('72')
    assert held
    held.pop().continue_()
    expect(page.locator('#financeSmartHint')).to_contain_text('系統「40」')
    expect(field).to_have_value('72')
    receipt = page.request.get(entry_url, headers=headers).json()['receivable']
    updated = page.request.put(base + '/api/data/receivables/auto-order-a', headers=headers,
                               data={**receipt, '_expectedVersion': receipt['_updatedAt'], 'received': 58})
    assert updated.ok, updated.text()
    save = page.locator('#receivableForm button[type=submit]')
    save.click()
    expect(page.locator('#financeSmartHint')).to_contain_text('系統「58」')
    expect(field).to_have_value('72')
    assert page.request.get(entry_url, headers=headers).json()['receivable']['received'] == 58
    with page.expect_response(lambda r: r.request.method == 'PUT' and r.url.endswith('/receivables/auto-order-a')) as saved:
        save.click()
    assert saved.value.ok
    assert any('系統「58」' in message and '表單「72」' in message for message in dialogs)
    assert page.request.get(entry_url, headers=headers).json()['receivable']['received'] == 72


def verify(page, base):
    dialogs = []
    def handle_dialog(dialog):
        dialogs.append(dialog.message)
        dialog.accept(PASSWORD) if dialog.type == 'prompt' else dialog.accept()
    page.on('dialog', handle_dialog)
    other_login = page.request.post(base + '/api/users', data={'action': 'login', 'username': 'admin', 'password': PASSWORD})
    other_finance = page.request.post(base + '/api/users', headers={'Authorization': 'Bearer ' + other_login.json()['token']},
                                      data={'action': 'verify_finance_password', 'password': PASSWORD})
    headers = {'Authorization': 'Bearer ' + other_finance.json()['token']}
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
    select = page.locator('#monthlyCustomer')
    expect(select.locator('option')).to_have_count(101)
    page.locator('#monthlyCustomer + button').click()
    expect(select.locator('option')).to_have_count(116)
    search = page.locator('#financeBillingScreen input[type="search"]').first
    search.fill('測試廠商111')
    expect(select.locator('option')).to_have_count(2)
    select.select_option('z111')
    search.fill('')
    expect(select.locator('option[value="customer-b"]')).to_have_count(1)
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
    verify_receipt_draft(page, base, headers, dialogs)
    assert detail_reads == []

    page.locator('#financePaymentHistoryBtn').click()
    ledger=page.get_by_role('dialog',name='收付款流水帳')
    ledger.get_by_label('款項搜尋').fill('ABC01')
    ledger.get_by_role('button',name='查詢',exact=True).click()
    ledger.get_by_role('button',name=re.compile(r'ABC01.*累計')).click()
    ledger.get_by_label('本次金額').fill('1.25')
    ledger.get_by_label('收付款原因').fill('fixture partial')
    with page.expect_response(lambda response: response.url.endswith('/api/finance/action')) as payment:
        ledger.get_by_role('button',name='確認收付款').click()
    assert payment.value.ok, payment.value.text()
    expect(ledger.get_by_text('已確認收付款。',exact=True)).to_be_visible()
    ledger.get_by_role('button',name='查詢',exact=True).click()
    ledger.get_by_role('button',name=re.compile(r'ABC01.*累計')).click()
    expect(ledger).to_contain_text('fixture partial')
    ledger.get_by_label('收付款操作').select_option('refund')
    ledger.get_by_label('本次金額').fill('1.25')
    ledger.get_by_label('收付款原因').fill('fixture refund')
    with page.expect_response(lambda response: response.url.endswith('/api/finance/action')) as refund:
        ledger.get_by_role('button',name='確認收付款').click()
    assert refund.value.ok, refund.value.text()
    ledger.get_by_role('button',name='查詢',exact=True).click()
    ledger.get_by_role('button',name=re.compile(r'ABC01.*累計')).click()
    original=ledger.locator('li').filter(has_text='fixture partial')
    original.get_by_role('button',name='沖銷此筆').click()
    ledger.get_by_label('收付款原因').fill('fixture correction')
    with page.expect_response(lambda response: response.url.endswith('/api/finance/action')) as reversed_payment:
        ledger.get_by_role('button',name='確認沖銷').click()
    assert reversed_payment.value.ok, reversed_payment.value.text()
    ledger.get_by_role('button',name='關閉',exact=True).click()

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

    finance.locator('[data-finance-screen="main"]:visible').first.click()
    finance.locator('[data-finance-screen="billing"]').first.click()
    verify_monthly_output(page, base, headers)
    finance.locator('[data-finance-screen="concerns"]').first.click()
    review = page.locator('#financeReceivableActions tr').filter(has=page.locator('select'))
    review.locator('select').select_option('first')
    finance.locator('[data-finance-screen="billing"]').first.click()
    finance.locator('[data-finance-screen="concerns"]').first.click()
    expect(review.locator('select')).to_have_value('first')
    with page.expect_response(lambda r: r.url.endswith('/api/finance/action')) as resolved:
        review.locator('[data-finance-receivable-link]').click()
    assert resolved.value.ok, resolved.value.text()
    assert resolved.value.request.post_data_json['id'] == 'orphan'
    expect(review).to_have_count(0)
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
