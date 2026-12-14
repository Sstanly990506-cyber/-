"""Exercise the mobile backup and recovery flow against disposable data only."""
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from order_save_browser_smoke import PASSWORD, ROOT, wait_for_server


def maintenance(page):
    if not page.locator('#settingsView').is_visible():
        if not page.locator('#dashboardView').is_visible():
            page.locator('#username').fill('admin')
            page.locator('#password').fill(PASSWORD)
            page.get_by_role('button', name='登入', exact=True).click()
        page.locator('#settingsBtn').click()
    if not page.locator('#downloadBackupBtn').is_visible():
        page.locator('[data-settings-category-open="maintenance"]').click()


def approve(page):
    dialog = page.locator('dialog[data-admin-approval]')
    dialog.locator('input[type=password]').fill(PASSWORD)
    dialog.get_by_role('button', name='驗證並繼續').click()


def download_json(page, selector, path):
    with page.expect_download() as download:
        page.locator(selector).click()
        approve(page)
    download.value.save_as(path)
    return json.loads(path.read_text(encoding='utf-8'))


def restore(page, file, require_preview=True):
    page.locator('#restoreBackupFile').set_input_files(file)
    if require_preview:
        preview = page.locator('#backupPreview')
        preview.wait_for(state='visible')
        page.wait_for_function("document.querySelector('#backupPreview').textContent.includes('客戶')")
    with page.expect_event('framenavigated', predicate=lambda frame: frame == page.main_frame):
        with page.expect_response(lambda r: r.url.endswith('/api/admin/restore') and r.request.method == 'POST' and r.ok) as result:
            page.locator('#restoreBackupBtn').click()
            approve(page)
    assert result.value.ok, result.value.status
    page.wait_for_function('window.__appBootstrapped === true')


def main():
    with tempfile.TemporaryDirectory(prefix='sq-restore-ui-') as tmp:
        folder = Path(tmp)
        customer = {'id': 'example', 'name': '還原前測試客戶'}
        (folder / 'records.json').write_text(json.dumps({
            'customers': {'example': {'data': customer, 'updatedAt': 1000, 'deleted': False}}
        }), encoding='utf-8')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=tmp, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   APP_SESSION_SECRET='local-backup-browser-fixture')
        with subprocess.Popen([sys.executable, 'api_server.py', '--host', '127.0.0.1', '--port', str(port)],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
            try:
                wait_for_server(base, server)
                with sync_playwright() as p:
                    browser = p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium') or None, args=['--no-sandbox'])
                    page = browser.new_page(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True)
                    page.set_default_timeout(10000)
                    page.on('dialog', lambda d: d.accept('還原備份') if d.type == 'prompt' else d.accept())
                    page.goto(base, wait_until='domcontentloaded')
                    page.wait_for_function('window.__appBootstrapped === true')
                    # Login after a completed restore/reload, or reopen maintenance on the current screen.
                    maintenance(page)
                    original = download_json(page, '#downloadBackupBtn', folder / 'original.json')
                    assert original['records']['customers'][0]['name'] == customer['name']
                    original['records']['customers'][0]['name'] = '來自備份檔的客戶'
                    incoming = folder / 'incoming.json'
                    incoming.write_text(json.dumps(original), encoding='utf-8')
                    restore(page, incoming)
                    maintenance(page)
                    after = download_json(page, '#downloadBackupBtn', folder / 'after.json')
                    assert after['records']['customers'][0]['name'] == '來自備份檔的客戶'
                    page.locator('#refreshRestorePoints').click()
                    select = page.locator('#restorePointSelect')
                    select.locator('option[value]:not([value=""])').first.wait_for(state='attached')
                    select.select_option(value=select.locator('option[value]:not([value=""])').first.get_attribute('value'))
                    recovered = folder / 'recovery.json'
                    point = download_json(page, '#downloadRestorePoint', recovered)
                    assert point['records']['customers'][0]['name'] == customer['name']
                    restore(page, recovered)
                    maintenance(page)
                    final = download_json(page, '#downloadBackupBtn', folder / 'final.json')
                    assert final['records']['customers'][0]['name'] == customer['name']
                    browser.close()
                    print('Preview, restore, download recovery point, and restore original customer: OK')
            finally:
                server.terminate()


if __name__ == '__main__':
    main()
