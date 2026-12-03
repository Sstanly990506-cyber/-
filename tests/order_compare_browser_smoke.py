"""Exercise two independent mobile editors against an isolated order database."""
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from order_save_browser_smoke import PASSWORD, ROOT, new_page, new_order, open_saved_order, wait_for_server


NUMBER = 'COMPARE-001'


def save(page):
    page.locator('#saveOrderBtn').click()
    page.locator('#ordersListScreen:visible').wait_for(timeout=15000)


def conflict(page):
    page.locator('#saveOrderBtn').click()
    page.locator('#orderVerifySaveBtn:visible').wait_for()
    assert page.locator('#saveOrderBtn').is_disabled()
    page.locator('#orderVerifySaveBtn').click()
    page.locator('#orderReviewPanel:visible').wait_for()


def apply_selections(page):
    panel = page.locator('#orderReviewPanel')
    assert panel.locator('[name="compare-itemName"]').count() == 2
    for field in panel.locator('fieldset').all():
        side = 'local' if field.locator('[name="compare-itemName"]').count() else 'latest'
        field.locator(f'input[value="{side}"]').check()
    panel.get_by_role('button', name='套用至表單').click()
    panel.wait_for(state='hidden')
    assert not page.locator('#saveOrderBtn').is_disabled()


def run(browser, base, data):
    _, alice, _ = new_page(browser, base)
    new_order(alice, NUMBER)
    save(alice)
    _, bob, _ = new_page(browser, base)
    for label, page in [('alice', alice), ('bob', bob)]:
        page.on('pageerror',lambda e, who=label: print(who,e,flush=True))
        page.on('dialog', lambda d, who=label: print(who,d.message,flush=True))
    alice.bring_to_front()
    open_saved_order(alice, NUMBER)
    bob.bring_to_front()
    open_saved_order(bob, NUMBER)
    bob.locator('#orderItemName').fill('保留乙的品名')
    alice.locator('#orderAddress').fill('甲的送貨地址')
    save(alice)
    conflict(bob)
    apply_selections(bob)
    assert bob.locator('#orderAddress').input_value() == '甲的送貨地址'
    assert bob.locator('#orderItemName').input_value() == '保留乙的品名'

    alice.bring_to_front()
    open_saved_order(alice, NUMBER)
    alice.locator('#sheetCount').fill('240')
    alice.locator('#sheetCountText').fill('240')
    save(alice)
    conflict(bob)
    apply_selections(bob)
    save(bob)
    rows = json.loads((data / 'records.json').read_text())['orders']
    assert len(rows) == 1
    merged = next(iter(rows.values()))['data']
    assert (merged['itemName'], merged['address'], merged['sheetCount'], merged['sheetCountText']) == (
        '保留乙的品名', '甲的送貨地址', 240, '240')
    bob.bring_to_front()
    open_saved_order(bob, NUMBER)
    bob.locator('#ordersView [data-order-screen="list"]').first.click()
    assert bob.locator('#resumeOrderForm').inner_text() == '繼續編輯'
    bob.locator('#startBlankOrder').click()
    assert bob.locator('#orderNumber').input_value() == ''
    assert bob.locator('#orderId').input_value() == ''
    assert bob.locator('#orderFormHeading').inner_text() == '新增工單'
    print('Two mobile editors: resolve two successive conflicts, retain local/remote fields, and start a blank order: OK')


def main():
    with tempfile.TemporaryDirectory(prefix='sq-order-review-') as tmp:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=tmp, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   APP_SESSION_SECRET='local-order-review-fixture')
        with subprocess.Popen([sys.executable, 'api_server.py', '--host', '127.0.0.1', '--port', str(port)],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
            try:
                wait_for_server(base, server)
                with sync_playwright() as p:
                    if os.environ.get('SMOKE_BROWSER') == 'webkit':
                        browser = p.webkit.launch()
                    else:
                        browser = p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium') or None, args=['--no-sandbox'])
                    run(browser, base, Path(tmp))
                    browser.close()
            finally:
                server.terminate()


if __name__ == '__main__':
    main()
