"""Exercise price confirmation and legacy values with isolated browser data."""
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright
from order_save_browser_smoke import PASSWORD, ROOT, new_page, wait_for_server


def main():
    order = {'id':'o', 'orderNumber':'T001', 'itemName':'測試', 'billingCustomer':'甲公司',
             'status':'未完成', 'sizeLength':30, 'sizeWidth':40, 'sizeUnit':'tai-inch', 'machineType':'BIG',
             'glossType':'PVA光', 'sheetCount':1000, 'unitPrice':900, 'pricingMode':'ream', 'totalPrice':2308}
    rule = {'id':'r', 'customer':'乙公司', 'glossType':'PVA光', 'pricingMode':'formula', 'unitPrice':500}
    with tempfile.TemporaryDirectory(prefix='order-quote-') as directory:
        records = {entity: {item['id']: {'data':item, 'updatedAt':1000, 'deleted':False}}
                   for entity, item in [('orders', order), ('priceRules', rule)]}
        Path(directory, 'records.json').write_text(json.dumps(records, ensure_ascii=False), encoding='utf-8')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=directory, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   APP_SESSION_SECRET='test-quote-secret')
        server = subprocess.Popen([sys.executable, 'api_server.py', '--host', '127.0.0.1', '--port', str(port)],
                                  cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_for_server(base, server)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path='/usr/bin/chromium', args=['--no-sandbox'])
                context, page, dialogs = new_page(browser, base)
                page.evaluate("""async () => {
                  const urls = performance.getEntriesByType('resource').map(entry => entry.name);
                  const {state} = await import(urls.find(url => url.includes('/js/store.js?')));
                  const {openOrderForEdit} = await import(urls.find(url => url.includes('/js/orders.js?')));
                  if (!openOrderForEdit(state, 'o')) throw new Error('could not open fixture');
                }""")
                page.locator('#ordersFormScreen:not(.hidden)').wait_for()
                page.locator('#billingCustomerInput').fill('乙公司')
                assert page.locator('#totalPrice').input_value() == '2308'
                with page.expect_response(lambda response: '/api/data/orders/o' in response.url and response.request.method == 'PUT') as saved:
                    page.locator('#saveOrderBtn').click()
                assert saved.value.ok
                payload = saved.value.request.post_data_json
                assert payload['unitPrice'] == 500 and payload['totalPrice'] != 2308, payload
                assert any('報價條件已變更' in text for text in dialogs)
                page.locator('#ordersListScreen:not(.hidden)').wait_for()
                page.close()
                page = context.new_page()
                decisions = []
                def handle_dialog(dialog):
                    decisions.append(dialog.message)
                    if len(decisions) == 1: dialog.dismiss()
                    else: dialog.accept()
                page.on('dialog', handle_dialog)
                page.goto(base, wait_until='domcontentloaded')
                page.wait_for_function('window.__appBootstrapped === true', timeout=15000)
                page.locator('#username').fill('admin')
                page.locator('#password').fill(PASSWORD)
                page.locator('#loginForm button[type=submit]').click()
                page.locator('#dashboardView:not(.hidden)').wait_for(timeout=15000)
                page.locator('[data-target="ordersView"]').click()
                page.locator('#ordersListScreen:not(.hidden)').wait_for()
                page.evaluate("""async () => {
                  const urls = performance.getEntriesByType('resource').map(entry => entry.name);
                  const {state} = await import(urls.find(url => url.includes('/js/store.js?')));
                  const {openOrderForEdit} = await import(urls.find(url => url.includes('/js/orders.js?')));
                  if (!openOrderForEdit(state, 'o')) throw new Error('could not reopen fixture');
                }""")
                page.locator('#billingCustomerInput').fill('甲公司')
                with page.expect_response(lambda response: '/api/data/orders/o' in response.url and response.request.method == 'PUT') as saved:
                    page.locator('#saveOrderBtn').click()
                kept = saved.value.request.post_data_json
                assert saved.value.ok and kept['unitPrice'] == 500 and kept['totalPrice'] == payload['totalPrice'], kept
                assert len(decisions) == 2 and '保留原單價' in decisions[1], decisions
                browser.close()
        finally:
            server.terminate(); server.wait()
    print('Changing customer asks for and saves the selected customer price: OK')


if __name__ == '__main__':
    main()
