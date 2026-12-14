"""Time login to the dashboard and first usable order list on a mobile Chromium profile.

Run: python tools/measure_mobile_login.py [--source /path/to/checkout] [--runs 5]
Uses synthetic records in a temporary local server. Measures initial page load and
starts the login measurements at submit. The dashboard is opened long enough to paint, then the
benchmark selects the normal orders button immediately, excluding human delay.
"""
import argparse
import json
import math
import os
from pathlib import Path
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request

def percentiles(values):
    ordered = sorted(values)
    if not ordered:
        raise ValueError('at least one sample is required')
    return {name: ordered[math.ceil(p * len(ordered)) - 1]
            for name, p in [('p50', .50), ('p95', .95), ('p99', .99)]}


def resource_counts(page, start, end):
    # Completed, same-origin resources only; never retain URLs or query strings.
    return page.evaluate("""([start,end]) => {
      const resources = performance.getEntriesByType('resource').filter(entry =>
        new URL(entry.name).origin === location.origin &&
        entry.startTime >= start && entry.responseEnd > 0 && entry.responseEnd <= end);
      return {
        apiRequests: resources.filter(entry => new URL(entry.name).pathname.startsWith('/api/')).length,
        scriptResources: resources.filter(entry => new URL(entry.name).pathname.endsWith('.js')).length,
        transferredBytes: resources.reduce((total, entry) => total + entry.transferSize, 0),
      };
    }""", [start, end])


def seed(path):
    version = int(time.time() * 1000) - 10000
    orders, customers = {}, {}
    for i in range(320):
        key = f'order-{i}'
        orders[key] = {'updatedAt': version, 'deleted': False, 'data': {
            'id': key, 'orderNumber': f'MOBILE-{i:04d}', 'itemName': f'測試品名 {i}',
            'orderDate': '2026-11-25', 'status': '未完成', 'billingCustomer': f'測試客戶 {i % 70}',
            'sheetCount': 1120, 'sizeLength': 35, 'sizeWidth': 19.6, 'sortOrder': i}}
    for i in range(70):
        key = f'customer-{i}'
        customers[key] = {'updatedAt': version, 'deleted': False, 'data': {'id': key, 'name': f'測試客戶 {i}'}}
    (path / 'records.json').write_text(json.dumps({'orders': orders, 'customers': customers}), encoding='utf-8')
    (path / 'app_state.json').write_text(json.dumps({'syncTick': version}), encoding='utf-8')


def wait_for_server(base, server):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError('Isolated server exited before setup')
        try:
            with urllib.request.urlopen(base, timeout=1):
                return
        except OSError:
            time.sleep(.1)
    raise RuntimeError('Isolated server did not start')


def sample(browser, base, password, remember=False):
    with browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True) as context:
        page = context.new_page()
        cdp = context.new_cdp_session(page)
        cdp.send('Emulation.setCPUThrottlingRate', {'rate': 2})
        cdp.send('Network.enable')
        cdp.send('Network.emulateNetworkConditions', {
            'offline': False, 'latency': 120, 'downloadThroughput': 1_250_000, 'uploadThroughput': 250_000,
        })
        page.goto(base, wait_until='domcontentloaded')
        page.wait_for_function('window.__appBootstrapped')
        startup_end = page.evaluate('performance.now()')
        startup = round(startup_end)
        startup_resources = resource_counts(page, 0, startup_end)
        if remember:
            page.locator('#rememberLogin').check()
        page.locator('#username').fill('admin')
        page.locator('#password').fill(password)
        page.evaluate("""() => {
          const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
          const shown = selector => document.querySelector(selector)?.getClientRects().length > 0;
          document.querySelector('#loginForm').addEventListener('submit', async () => {
            const start = performance.now();
            while (!shown('#dashboardView [data-target="ordersView"]')) await frame();
            await frame();
            const dashboard = performance.now() - start;
            document.querySelector('#dashboardView [data-target="ordersView"]').click();
            const selector = '#ordersTbody tr[data-edit] [data-order-menu]:enabled';
            while (!shown(selector)) await frame();
            await frame();
            const end = performance.now();
            window.loginSample = { dashboard: Math.round(dashboard), orders: Math.round(end - start), start, end };
          }, {once: true, capture: true});
        }""")
        page.locator('#loginForm button[type="submit"]').click()
        page.wait_for_function('window.loginSample', timeout=20000)
        assert 'MOBILE-' in page.locator('#ordersTbody tr[data-edit]').first.inner_text()
        login = page.evaluate('window.loginSample')
        resources = {'startup': startup_resources, 'loginToOrders': resource_counts(page, login.pop('start'), login.pop('end'))}
        result = {'startup': startup, **login}
        if remember:
            page.reload(wait_until='domcontentloaded')
            page.locator('#dashboardView:not(.hidden)').wait_for(timeout=20000)
            result['restore'] = page.evaluate('Math.round(performance.now())')
        return result, resources


def main():
    from playwright.sync_api import sync_playwright
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--remember', action='store_true')
    args = parser.parse_args()
    if args.runs < 1:
        parser.error('--runs must be positive')
    with tempfile.TemporaryDirectory(prefix='sanqing-mobile-login-') as dirname:
        seed(Path(dirname))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        password = secrets.token_urlsafe(20)
        env = dict(os.environ, APP_DATA_DIR=dirname, DATABASE_URL='', INIT_ADMIN_PASSWORD=password,
                   APP_SESSION_SECRET=secrets.token_urlsafe(32))
        with tempfile.TemporaryFile() as log, subprocess.Popen(
            [sys.executable, 'api_server.py', '--host', '127.0.0.1', '--port', str(port)],
            cwd=args.source, env=env, stdout=log, stderr=log,
        ) as server:
            try:
                wait_for_server(base, server)
                with sync_playwright() as p:
                    executable = os.environ.get('CHROMIUM_PATH') or '/usr/bin/chromium'
                    browser = p.chromium.launch(**({'executable_path': executable} if Path(executable).is_file() else {}),
                                                args=['--no-sandbox'])
                    measurements = [sample(browser, base, password, args.remember) for _ in range(args.runs)]
                    browser.close()
                values, resources = map(list, zip(*measurements))
                print(json.dumps({'unit': 'ms', 'samples': values, 'sampleCount': len(values),
                                  'median': {k: statistics.median(v[k] for v in values) for k in values[0]},
                                  'percentiles': {k: percentiles([v[k] for v in values]) for k in values[0]},
                                  'resourceSamples': resources,
                                  'resourcePercentiles': {phase: {metric: percentiles([v[phase][metric] for v in resources])
                                      for metric in resources[0][phase]} for phase in resources[0]}}))
            finally:
                server.terminate()


if __name__ == '__main__':
    main()
