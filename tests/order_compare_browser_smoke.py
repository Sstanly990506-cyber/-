"""Exercise mobile order editing and photo upload against isolated fixtures."""
import base64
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
    page.bring_to_front()
    try:
        page.locator('#saveOrderBtn').click()
        page.locator('#ordersListScreen:visible').wait_for(timeout=15000)
    except Exception:
        print('save diagnostic:', page.evaluate("""() => ({
            visibility: document.visibilityState,
            status: document.querySelector('#orderSaveStatus')?.textContent,
            blocked: document.querySelector('#orderForm')?.dataset.saveBlocked,
            valid: document.querySelector('#orderForm')?.checkValidity(),
            requests: window.__saveGate?.requests.length
        })"""), flush=True)
        raise


def conflict(page):
    page.bring_to_front()
    page.locator('#saveOrderBtn').click()
    try:
        page.locator('#orderVerifySaveBtn:visible').wait_for()
    except Exception:
        print('conflict state:', page.evaluate("""() => ({
            status: document.querySelector('#orderSaveStatus').textContent,
            version: document.querySelector('#orderForm').dataset.expectedVersion,
            attempted: window.__saveGate.requests.at(-1)?.body._expectedVersion,
        })"""), flush=True)
        raise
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
    photo = bob.evaluate("""() => {
        const canvas = document.createElement('canvas');
        canvas.width = 4000;
        canvas.height = 3000;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = 'white';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.fillStyle = 'black';
        ctx.font = '120px sans-serif';
        ctx.fillText('PHOTO-001', 80, 300);
        return canvas.toDataURL('image/png').split(',')[1];
    }""")
    bob.route('**/api/orders/recognize', lambda route: route.fulfill(json={
        'ok': True, 'order': {
            'orderNumber': 'PHOTO-001', 'itemName': '測試品名', 'address': '照片指定倉庫',
            'customerAddress': '客戶主檔辦公室', 'unrecognizedOrderDate': '115/02/31',
            'reviewFields': ['address', 'orderDate'],
        },
    }))
    bob.locator('#aiOrderImage').set_input_files({'name': 'order-fixture.png', 'mimeType': 'image/png', 'buffer': base64.b64decode(photo)})
    with bob.expect_request('**/api/orders/recognize') as uploaded:
        bob.locator('#recognizeOrderBtn').click()
    image = uploaded.value.post_data_json['image']
    assert image.startswith('data:image/jpeg;base64,')
    assert base64.b64decode(image.split(',', 1)[1]).startswith(b'\xff\xd8')
    assert bob.evaluate('async source => { const img = new Image(); img.src = source; await img.decode(); return [img.width, img.height]; }', image) == [1600, 1200]
    bob.wait_for_function("document.getElementById('orderItemName').value === '測試品名'")
    assert bob.locator('#orderNumber').input_value() == 'PHOTO-001'
    assert bob.locator('#orderDate').input_value() == ''
    assert '115/02/31' in bob.locator('#photoDateWarning').inner_text()
    assert bob.locator('#orderAddress').input_value() == '照片指定倉庫'
    assert '照片指定倉庫' in bob.locator('#usePhotoAddress').inner_text()
    assert '客戶主檔辦公室' in bob.locator('#useMasterAddress').inner_text()
    previous_requests = len(bob.evaluate('window.__saveGate.requests'))
    bob.locator('#saveOrderBtn').click()
    assert len(bob.evaluate('window.__saveGate.requests')) == previous_requests
    bob.locator('#keepReviewedDate').click()
    assert not bob.locator('#orderForm').evaluate('(form) => form.checkValidity()')
    bob.locator('#useMasterAddress').click()
    save(bob)
    rows = json.loads((data / 'records.json').read_text())['orders']
    uploaded = next(row['data'] for row in rows.values() if row['data']['orderNumber'] == 'PHOTO-001')
    assert (uploaded['address'], uploaded['orderDate']) == ('客戶主檔辦公室', '')
    print('Mobile 12 MP photo is resized and uploaded as JPEG, and recognition fills both fields: OK')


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
