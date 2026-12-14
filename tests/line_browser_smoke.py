"""Check the built app's LINE task history and versioned resolution in Chromium."""
import json
import mimetypes
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

from order_save_browser_smoke import PASSWORD, ROOT, wait_for_server


def verify(page, base):
    package = ROOT / 'dist'
    assert (package / 'index.html').is_file(), 'Missing fingerprinted build: run node tools/build_frontend.mjs first'
    assert (package / 'js' / 'main.js').is_file(), 'Incomplete fingerprinted build'
    scripts = set()

    def assets(route):
        url = urlparse(route.request.url)
        path = (package / (url.path.lstrip('/') or 'index.html')).resolve()
        if not path.is_relative_to(package) or not path.is_file():
            if url.path.startswith('/js/') and url.path.endswith('.js'):
                # Never silently fall back to unbuilt JavaScript.
                scripts.add('missing-built-module')
            route.continue_()
            return
        if path.suffix == '.js':
            scripts.add(url.query)
        route.fulfill(path=path, content_type=mimetypes.guess_type(path)[0])

    page.route(f'{base}/**', assets)
    page.goto(base)
    page.locator('#username').fill('admin')
    page.locator('#password').fill(PASSWORD)
    with page.expect_response(lambda response: response.url.endswith('/api/users')) as login:
        page.locator('#loginForm button[type=submit]').click()
    assert login.value.headers.get('server-timing', '').startswith('app;dur=')
    page.locator('[data-target="notificationsView"]').click()
    task = page.locator('[data-line-task-history="missing-order"]')
    task.get_by_text('先前處理紀錄', exact=False).click()
    expect(task.locator('li').first).to_contain_text('員工 21')
    task.get_by_role('button', name='下一頁').click()
    expect(task.locator('li').first).to_contain_text('員工 01')
    with page.expect_response(lambda response: response.url.endswith('/api/line/tasks/resolve')) as resolution:
        page.get_by_role('button', name='標記已處理').click()
    assert resolution.value.ok
    assert resolution.value.request.post_data_json == {'id': 'missing-order', 'expectedVersion': 50}
    page.locator('#lineTaskFilter').select_option('done')
    expect(page.locator('#lineTaskList')).to_contain_text('已處理')
    assert len(scripts) == 1 and scripts.pop().startswith('v='), 'JS modules did not share the build version'


def main():
    with tempfile.TemporaryDirectory(prefix='sq-line-browser-') as directory:
        task = {'id': 'missing-order', 'kind': 'line_task', 'taskStatus': 'pending', 'count': 1,
                'historyCount': 21, 'message': '測試查不到工單'}
        history = {}
        for i in range(1, 22):
            rid = f'round-{i}'
            history[rid] = {'data': {'id': rid, 'taskId': task['id'], 'resolvedBy': f'員工 {i:02}', 'count': i},
                            'updatedAt': i}
        records = {'events': {task['id']: {'data': task, 'updatedAt': 50}}, 'lineTaskHistory': history}
        (Path(directory) / 'records.json').write_text(json.dumps(records), encoding='utf-8')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=directory, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   APP_SESSION_SECRET='line-task-browser-fixture')
        with subprocess.Popen([sys.executable, 'api_server.py', '--host', '127.0.0.1', '--port', str(port)],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
            try:
                wait_for_server(base, server)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(
                        executable_path=os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium') or None)
                    verify(browser.new_page(), base)
                    browser.close()
            finally:
                server.terminate()
    print('Fingerprint, login timing, task history pagination, and resolution: OK')


if __name__ == '__main__':
    main()
