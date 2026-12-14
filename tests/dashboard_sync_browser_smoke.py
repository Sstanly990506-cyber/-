"""Run python tests/dashboard_sync_browser_smoke.py with local Chromium."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from order_save_browser_smoke import PASSWORD, ROOT, wait_for_server, new_order


def customers():
    rows = {}
    for i in range(185):
        role = '上游' if i < 120 else '兩者' if i == 184 else '下游'
        data = {'name': f'模擬印刷{i:03}', 'role': role, 'active': i != 121,
                'address': f'測試路{i}號'}
        rows[str(i)] = {'data': data, 'updatedAt': 1000-i, 'deleted': False}
    return rows


def check_customers(page, mobile):
    new_order(page, 'TEST-123')
    page.locator('#openPriceRulesFromOrderBtn').click()
    card = page.locator('#ordersPricingScreen > article')
    for selector in ('#priceRuleBounds', '#priceRuleMatrix'):
        table = page.locator(selector)
        expect(table).to_be_visible()
        assert table.bounding_box()['width'] >= card.bounding_box()['width'] - 60
    page.locator('#ordersPricingScreen [data-order-screen="form"]').click()
    field = page.locator('#downstreamInput')
    options = page.locator('#downstreamInputSuggestions [role=option]')
    field.click()
    expect(options.first).to_be_visible(timeout=4000)
    for query in ('', '模擬印刷'):
        if query:
            field.fill(query)
        expect(options).to_have_count(40, timeout=4000)
        expect(page.locator('#downstreamInputSuggestions small')).to_contain_text('40 / 64')
        options.last.scroll_into_view_if_needed()
        expect(options).to_have_count(64, timeout=4000)
        assert set(options.locator('strong').all_text_contents()) == {
            f'模擬印刷{i:03}' for i in range(120, 185) if i != 121}
    field.fill('刷184')
    expect(options).to_have_count(1)
    if mobile:
        options.first.tap()
    else:
        field.press('ArrowDown')
        field.press('Enter')
    expect(field).to_have_value('模擬印刷184')
    expect(page.locator('#orderAddress')).to_have_value('測試路184號')
    expect(page.locator('#downstreamInputSuggestions')).to_be_hidden()


def exercise(browser, base, mobile):
    context = browser.new_context(
        viewport={'width': 390 if mobile else 1280, 'height': 844},
        is_mobile=mobile, has_touch=mobile, timezone_id='America/Los_Angeles',
        service_workers='block',
    )
    try:
        context.route('**/*', lambda route: route.continue_()
                      if route.request.url.startswith(base + '/') else route.abort())
        page = context.new_page()
        page.set_default_timeout(15000)
        # Hold the list until a first delta containing just three orders has arrived.
        page.add_init_script("""
          const request = window.fetch.bind(window);
          const gate = new Promise(resolve => { window.releaseOrderPage = resolve; });
          window.fetch = async (url, options) => {
            const response = await request(url, options);
            if (String(url).startsWith('/api/data/orders?')) await gate;
            if (String(url).startsWith('/api/changes?') && !window.deltaCount) {
              const data = await response.json();
              data.changes = data.changes.filter(row => row.entity === 'orders').slice(0, 3);
              window.deltaCount = data.changes.length;
              return Response.json(data);
            }
            return response;
          };
        """)
        page.goto(base, wait_until='domcontentloaded')
        page.wait_for_function('window.__appBootstrapped === true')
        page.locator('#username').fill('admin')
        page.locator('#password').fill(PASSWORD)
        page.locator('#loginForm button[type=submit]').click()
        expect(page.locator('#dashboardView')).to_be_visible()
        clock = page.locator('#dashboardClock')
        expect(clock).to_have_count(1)
        if mobile:
            expect(clock).to_be_hidden()
        else:
            expect(clock).to_be_visible()
            page.wait_for_function("""() => {
              const clock = document.querySelector('#dashboardClock');
              const taipei = new Date(Date.now()+8*3600000).toISOString().slice(0,19);
              return clock.dateTime === taipei+'+08:00' &&
                     clock.textContent === taipei.replace('T',' ');
            }""")

        page.locator('[data-target="ordersView"]').click()
        page.wait_for_function('window.deltaCount === 3')
        expect(page.locator('#ordersListSummary')).to_contain_text('正在載入')
        expect(page.locator('#ordersTbody [data-edit]')).to_have_count(0)
        page.evaluate('window.releaseOrderPage()')
        expect(page.locator('#ordersTbody tr[data-edit]')).to_have_count(16)
        expect(page.locator('#ordersListSummary')).to_contain_text('共 16 筆')
        page.locator('#ordersView [data-back]').click()

        def sync(event):
            return urlsplit(event.url).path == '/api/changes'

        # A visibility refresh with unchanged state must not rewrite the three cards.
        mutations = page.evaluate("""() => {
          document.dispatchEvent(new Event('visibilitychange'));
          const nodes = document.querySelectorAll('[id^="dashPriorityLabel"],[id^="dashPriorityValue"],[data-dashboard-target]');
          const observer = new MutationObserver(() => {});
          for (const node of nodes) observer.observe(node, {attributes:true,childList:true,characterData:true,subtree:true});
          document.dispatchEvent(new Event('visibilitychange'));
          const count = observer.takeRecords().length;
          observer.disconnect();
          return count;
        }""")
        assert mutations == 0, f'unnecessary priority-card DOM mutations: {mutations}'

        context.set_offline(True)
        page.wait_for_function('navigator.onLine === false')
        offline_requests = []
        def track_offline(request):
            if sync(request):
                offline_requests.append(request.url)
        page.on('request', track_offline)
        # More than the existing six-second quiet polling interval.
        page.wait_for_timeout(6500)
        page.remove_listener('request', track_offline)
        assert not offline_requests, 'offline page continued background polling'
        with page.expect_response(lambda r: sync(r) and r.ok) as recovered:
            context.set_offline(False)
        assert isinstance(recovered.value.json()['changes'], list)
        page.locator('[data-target="ordersView"]').click()
        expect(page.locator('#ordersListScreen')).to_be_visible()
        check_customers(page, mobile)
        print('PASS', 'mobile' if mobile else 'desktop', 'clock, offline recovery, orders, customer search')
    finally:
        context.close()


def main():
    with tempfile.TemporaryDirectory(prefix='sq-dashboard-') as tmp:
        orders = {str(i): {'data': {'orderNumber': f'MOCK-{i}', 'status': '未完成'},
                           'updatedAt': 2000+i, 'deleted': False} for i in range(16)}
        (Path(tmp) / 'records.json').write_text(json.dumps({'customers': customers(), 'orders': orders}),
                                               encoding='utf-8')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(PATH=os.environ['PATH'], HOME=tmp, APP_DATA_DIR=tmp, DATABASE_URL='',
                   INIT_ADMIN_PASSWORD=PASSWORD, APP_SESSION_SECRET='dashboard-local-test-only')
        with subprocess.Popen([sys.executable, 'api_server.py', '--host', '127.0.0.1',
                               '--port', str(port)], cwd=ROOT, env=env,
                              stdout=subprocess.DEVNULL) as server:
            try:
                wait_for_server(base, server)
                with sync_playwright() as p:
                    browser = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium') or None)
                    for mobile in (False, True):
                        exercise(browser, base, mobile)
                    browser.close()
            finally:
                server.terminate()


if __name__ == '__main__':
    main()
