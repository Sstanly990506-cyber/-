"""Measure merging and rendering a batch of 500 simulated order changes."""
import os
import socket
import subprocess
import sys
import tempfile
from statistics import median

from playwright.sync_api import sync_playwright

from order_save_browser_smoke import PASSWORD, ROOT, new_page, wait_for_server


def measure(page):
    for index in range(3):
        tick = 1000 + index * 1000
        changes = [
            {'entity': 'orders', 'id': str(i), 'updatedAt': tick + i + 1,
             'data': {'orderNumber': f'BENCH-{i:03}', 'status': '未完成'}}
            for i in range(500)
        ]

        def fill(route):
            route.fulfill(json={'ok': True, 'cursor': tick + len(changes), 'changes': changes})

        page.route('**/api/changes?*', fill, times=1)
        page.wait_for_function(
            "count => performance.getEntriesByName('sanqing:sync-render').length >= count",
            arg=index + 1, timeout=12000,
        )
    for phase in ('merge', 'render'):
        entries = page.evaluate(
            "name => performance.getEntriesByName(name).map(e => [e.duration, e.detail.records])",
            f'sanqing:sync-{phase}',
        )
        assert len(entries) == 3 and all(count == 500 for _, count in entries)
        print(f'{phase} median: {median(ms for ms, _ in entries):.2f} ms')


def main():
    with tempfile.TemporaryDirectory(prefix='sq-sync-measure-') as directory:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=directory, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   APP_SESSION_SECRET='sync-metrics-fixture')
        with subprocess.Popen([sys.executable, 'api_server.py', '--port', str(port)], cwd=ROOT, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
            try:
                wait_for_server(base, server)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium') or None)
                    _, page, _ = new_page(browser, base)
                    measure(page)
                    browser.close()
            finally:
                server.terminate()


if __name__ == '__main__':
    main()
