"""Four separate synthetic browser sessions against a temporary loopback server."""
import json
import os
import socket
import subprocess
import sys
import tempfile
from time import monotonic
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright
from order_save_browser_smoke import PASSWORD, ROOT, new_order, wait_for_server


def post(base, payload, token=None):
    headers = {'Content-Type':'application/json'}
    if token:
        headers['Authorization'] = 'Bearer '+token
    with urlopen(Request(base+'/api/users', data=json.dumps(payload).encode(), headers=headers), timeout=10) as response:
        result = json.load(response)
    assert result.get('ok'), 'fixture account operation failed'
    return result


def verify_timing_report(page):
    # Exercise the actual admin UI using only fixture data.
    page.locator('#ordersView [data-back]').click()
    page.locator('#settingsBtn').click()
    page.locator('[data-settings-category-open="maintenance"]').click()
    report = page.locator('#timingReport')
    page.evaluate("""async () => {
        const response = await fetch('/api/health?probe=PERF-PRIVATE-FIXTURE', {cache:'no-store'});
        if (!response.ok) throw new Error('fixture health request failed');
        await response.text();
    }""")
    page.locator('#showTiming').click()
    page.wait_for_function("""() => {
        document.querySelector('#showTiming').click();
        const text = document.querySelector('#timingReport').textContent;
        return text.includes('P50') && text.includes('P95') && text.includes('P99')
            && text.includes('伺服器處理耗時');
    }""", timeout=5000)
    assert 'PERF-PRIVATE-FIXTURE' not in report.inner_text()
    assert '/api/' not in report.inner_text()
    node = report.element_handle()
    # Logout removes internal views from the DOM, but must also erase the
    # retained maintenance report before a later account mounts them again.
    page.evaluate("document.querySelector('#logoutBtn').click()")
    page.locator('#loginView:not(.hidden)').wait_for(timeout=15000)
    assert node.evaluate('(node) => node.textContent') == ''
    print('PASS latency report UI, aggregate-only output and logout reset')


def exercise(browser, base):
    login = post(base, {'action':'login','username':'admin','password':PASSWORD})
    usernames = ['admin'] + [f'perf-user-{i}' for i in range(3)]
    for name in usernames[1:]:
        post(base, {'action':'create_account','username':name,'password':PASSWORD,
                    'display':name,'role':'ops','allowedViews':['ordersView']}, login['token'])
    contexts, pages = [], []
    try:
        for name in usernames:
            context = browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True,
                                          service_workers='block')
            contexts.append(context)
            context.route('**/*',lambda route: route.continue_() if route.request.url.startswith(base+'/') else route.abort())
            page = context.new_page()
            pages.append(page)
            page.on('dialog',lambda dialog: dialog.accept())
            page.goto(base,wait_until='domcontentloaded')
            page.wait_for_function('window.__appBootstrapped === true',timeout=15000)
            page.fill('#username',name)
            page.fill('#password',PASSWORD)
            page.click('#loginForm button[type=submit]')
            page.locator('#dashboardView:not(.hidden)').wait_for(timeout=15000)
            page.locator('[data-target="ordersView"]').click()
            page.locator('#ordersListScreen:not(.hidden)').wait_for(timeout=15000)
        numbers = [f'PERF-CLIENT-{i+1:03}' for i in range(4)]
        for page,number in zip(pages,numbers):
            new_order(page,number)
        for page in pages:
            page.evaluate('performance.clearResourceTimings()')
        start = monotonic()
        for page in pages:
            # Start four writes without waiting for any response.
            page.evaluate("document.querySelector('#saveOrderBtn').click()")
        for page in pages:
            page.locator('#ordersListScreen:not(.hidden)').wait_for(timeout=15000)
            for number in numbers:
                page.locator('#ordersTbody tr[data-edit]').filter(has_text=number).wait_for(timeout=20000)
                assert page.locator('#ordersTbody tr[data-edit]').filter(has_text=number).count()==1
        elapsed = round((monotonic()-start)*1000)
        samples = [page.evaluate("""() => performance.getEntriesByType('resource')
            .filter(entry => new URL(entry.name).pathname==='/api/changes')
            .map(entry => Math.round(entry.duration))""") for page in pages]
        print('Four-client benchmark: '+json.dumps({'accounts':4,'uniqueOrders':4,'allVisibleMs':elapsed,
                    'syncRequestsPerClient':[len(rows) for rows in samples],'syncDurationsMs':samples}))
        verify_timing_report(pages[0])
    finally:
        for context in contexts:
            context.close()


def main():
    with tempfile.TemporaryDirectory(prefix='sanqing-four-client-') as directory:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port = sock.getsockname()[1]
        base=f'http://127.0.0.1:{port}'
        env=dict(os.environ,APP_DATA_DIR=directory,DATABASE_URL='',INIT_ADMIN_PASSWORD=PASSWORD,
                 APP_SESSION_SECRET='fixture-four-client-only',SANQING_SSE='0')
        with subprocess.Popen([sys.executable,'api_server.py','--host','127.0.0.1','--port',str(port)],
                              cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as server:
            try:
                wait_for_server(base,server)
                with sync_playwright() as p:
                    browser=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium') or None,
                                              args=['--no-sandbox'])
                    try:
                        exercise(browser,base)
                    finally:
                        browser.close()
            finally:
                server.terminate()


if __name__=='__main__':
    main()
