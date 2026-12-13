"""End-to-end order-save regression against an isolated local server.

Run: python tests/order_save_browser_smoke.py
Requires Playwright and /usr/bin/chromium. No production data is touched.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = 'temporary-fixture-pass-123'
GATE = r'''() => {
  const original = window.fetch.bind(window);
  window.__saveGate = { blocked: false, mode: 'pass', requests: [] };
  window.fetch = async (url, options = {}) => {
    const path = typeof url === 'string' ? url : url.url;
    if (path.includes('/api/users') && window.__denyDraftKey) {
      const response = await original(url, options);
      const data = await response.json();
      if (data.bootstrap) delete data.bootstrap.orderDraftKey;
      return new Response(JSON.stringify(data), {status:response.status});
    }
    if (path.includes('/api/orders/draft-key') && window.__denyDraftKey) return new Response('{}', {status:503});
    if (path.includes('/api/data/orders/') && String(options.method || 'GET').toUpperCase() === 'PUT') {
      const gate = window.__saveGate;
      gate.requests.push({url: path, body: JSON.parse(options.body)});
      if (gate.editOnSend) {
        const address = document.querySelector('#orderAddress');
        address.value = gate.editOnSend;
        address.dispatchEvent(new Event('input',{bubbles:true}));
      }
      while (gate.blocked) await new Promise(resolve => setTimeout(resolve, 20));
      if (gate.mode === 'conflict') return new Response(JSON.stringify({ok:false,error:'資料已更新',conflict:true}), {status:409,headers:{'Content-Type':'application/json'}});
      const result = await original(url, options);
      if (gate.mode === 'lost') throw new TypeError('simulated lost response after write');
      return result;
    }
    return original(url, options);
  };
}'''


def wait_for_server(url, proc):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError('fixture server exited')
        try:
            with urllib.request.urlopen(url, timeout=1):
                return
        except OSError:
            time.sleep(.1)
    raise RuntimeError('fixture server did not start')


def new_page(browser, base, deny_draft_key=False, without_poll=False):
    ctx = browser.new_context(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True)
    ctx.add_init_script('(' + GATE + ')()')
    if without_poll:
        ctx.add_init_script('''const originalInterval = window.setInterval;
          window.setInterval = (action, delay, ...args) => delay === 3000 ? 0 : originalInterval(action, delay, ...args);
          const originalFetch = window.fetch;
          window.fetch = async (...args) => {
            const res = await originalFetch(...args);
            if (args[0] === '/api/live' && res.status === 200) window.streamReady = true;
            return res;
          };''')
    if deny_draft_key:
        ctx.add_init_script('window.__denyDraftKey = true')
    page = ctx.new_page()
    dialogs = []
    page.on('dialog', lambda dialog: (dialogs.append(dialog.message), dialog.accept()))
    page.goto(base, wait_until='domcontentloaded')
    page.wait_for_function('window.__appBootstrapped === true', timeout=15000)
    page.locator('#username').fill('admin')
    page.locator('#password').fill(PASSWORD)
    page.locator('#loginForm button[type=submit]').click()
    page.locator('#dashboardView:not(.hidden)').wait_for(timeout=15000)
    page.locator('[data-target="ordersView"]').click()
    page.locator('#ordersListScreen:not(.hidden)').wait_for()
    return ctx, page, dialogs


def new_order(page, number):
    page.locator('#ordersView [data-order-screen="form"]').first.click()
    page.locator('#ordersFormScreen:not(.hidden)').wait_for()
    page.locator('#orderNumber').fill(number)
    assert not page.locator('#orderItemName').is_visible()
    assert not page.locator('#sizeNotation').is_visible()
    assert page.locator('fieldset').filter(has_text='基本資料').locator('#sheetCount').is_visible()
    page.locator('#sheetCount').fill('120')


def gate(page, mode='pass', blocked=True):
    page.evaluate('([mode, blocked]) => { Object.assign(window.__saveGate, {mode, blocked, requests: []}); }', [mode, blocked])


def wait_requests(page, n=1):
    try:
        page.wait_for_function('(n) => window.__saveGate.requests.length >= n', arg=n, timeout=10000)
    except Exception:
        print('save diagnostic:', page.evaluate("({status:document.querySelector('#orderSaveStatus')?.textContent, blocked:document.querySelector('#orderForm')?.dataset.saveBlocked, button:document.querySelector('#saveOrderBtn')?.textContent})"), flush=True)
        raise


def release(page):
    page.evaluate('window.__saveGate.blocked = false')


def count_requests(page):
    return page.evaluate('window.__saveGate.requests.length')


def open_saved_order(page, number):
    cell = page.locator('#ordersTbody tr').filter(has_text=number).first.locator('td.order-number-copy')
    form = page.locator('#ordersFormScreen:not(.hidden)')
    for attempt in range(3):
        if form.is_visible():
            return
        try:
            cell.scroll_into_view_if_needed(timeout=5000)
            page.wait_for_timeout(350)  # let mobile scroll events settle before tapping
            if not form.is_visible():
                cell.tap(timeout=5000)
            form.wait_for(timeout=2500)
            return
        except Error:
            if attempt == 2:
                raise


def form_visible(page):
    return page.locator('#ordersFormScreen').is_visible()


def wait_idle(page):
    page.wait_for_function("() => !document.querySelector('#saveOrderBtn').disabled", timeout=15000)


def verify_rapid_entry(browser, base):
    import statistics
    ctx, page, dialogs = new_page(browser, base)
    page.evaluate("""() => {
        document.addEventListener('submit', e => {
            if (e.target.id === 'orderForm') window.start = performance.now();
        }, true);
        const real = window.fetch;
        window.fetch = async (url, opts) => {
            if (opts?.method === 'PUT' && String(url).includes('/api/data/orders/'))
                await new Promise(r => setTimeout(r, 650));
            return real(url, opts);
        };
    }""")
    samples = []
    for i in range(50):
        new_order(page, f'TEST-STRESS-{i:03}')
        page.evaluate("()=>{for(let i=0;i<10;i++)document.querySelector('#saveOrderBtn').click()}")
        page.locator('#ordersListScreen:visible').wait_for(timeout=5000)
        samples.append(page.evaluate('performance.now()-start'))
    page.locator('#pendingSaveBadge').wait_for(state='hidden', timeout=15000)
    assert count_requests(page) == 50, dialogs
    assert page.evaluate('new Set(__saveGate.requests.map(r=>r.body.orderNumber)).size===50')
    page.reload()
    page.wait_for_function('window.__appBootstrapped')
    page.fill('#username', 'admin')
    page.fill('#password', PASSWORD)
    page.locator('#loginForm button[type=submit]').click()
    page.locator('[data-target=ordersView]').click()
    page.wait_for_function("document.querySelector('#ordersListScreen').innerText.split('TEST-STRESS-').length===51")
    print(f'50 confirmed after reload, release ms median={statistics.median(samples):.1f} '
          f'p95={sorted(samples)[47]:.1f} max={max(samples):.1f}', flush=True)
    ctx.close()


def verify_duplicate_hint(browser, base):
    ctx, page, _ = new_page(browser, base)
    try:
        new_order(page, 'HINT-1')
        page.route('**/api/orders/hint', lambda route: route.fulfill(json={'ok':True,'number':'OLD-123'}))
        page.fill('#billingCustomerInput','虛構公司')
        page.fill('#orderDate','2026-10-07')
        page.fill('#sizeLength','20')
        page.fill('#sizeWidth','19')
        if not page.input_value('#glossType'):
            page.select_option('#glossType',index=1)
        hint = page.locator('#orderDuplicateHint')
        hint.wait_for(state='visible', timeout=5000)
        assert 'OLD-123' in hint.inner_text()
        page.fill('#sizeWidth','')
        hint.wait_for(state='hidden', timeout=2000)
        assert count_requests(page)==0
        print('Cross-page hint clears on spec change without saving: OK',flush=True)
    finally:
        ctx.close()


def verify_compact_entry(browser, base):
    ctx, page, dialogs = new_page(browser, base)
    page.set_viewport_size({'width': 1366, 'height': 768})
    new_order(page, 'COMPACT-001')
    page.fill('#sizeLength', '35')
    page.fill('#sizeWidth', '19.6')
    page.fill('#actualCost', '50')
    page.fill('#orderAddress', '虛構倉庫')
    page.press('#orderDate', 'Enter')
    assert page.evaluate('document.activeElement.id') == 'sheetCountText'
    for width, height in [(1366, 768), (1920, 1080)]:
        page.set_viewport_size({'width': width, 'height': height})
        page.wait_for_function("document.getAnimations().every(a=>a.playState!=='running'||a.effect.getTiming().iterations===Infinity)",timeout=4000)
        assert page.evaluate("""() => {
            const root = document.documentElement;
            const fields = [...document.querySelectorAll('#orderForm fieldset input, #orderForm fieldset select, #orderForm .actions button')];
            return root.scrollWidth <= innerWidth && root.scrollHeight <= innerHeight &&
              fields.filter(e=>e.getClientRects().length).every(e=>{
                const r = e.getBoundingClientRect();
                return r.top >= 0 && r.bottom <= innerHeight && e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
              });
        }"""), width
    for panel in ['orderDraftTools', 'aiOrderRecognizer']:
        toggle = page.locator(f'[aria-controls="{panel}"]')
        assert page.locator('#'+panel).is_hidden()
        toggle.click()
        assert page.locator('#'+panel).is_visible()
        toggle.click()
    page.click('[aria-controls="carryOptions"]')
    page.check('#carryOptions input[value^="sizeLength"]')
    page.click('[aria-controls="carryOptions"]')
    gate(page)
    page.click('#saveNextOrder')
    page.wait_for_function("document.activeElement.id==='orderNumber' && !document.activeElement.value", timeout=5000)
    assert page.input_value('#orderAddress') == '虛構倉庫'
    assert page.input_value('#sizeWidth') == '19.6'
    for key in ['orderId', 'sheetCount', 'actualCost', 'totalPrice']:
        assert not page.input_value('#'+key), key
    page.fill('#orderNumber', 'COMPACT-002')
    release(page)
    page.locator('#pendingSaveBadge').wait_for(state='hidden')
    assert page.input_value('#orderNumber') == 'COMPACT-002'
    assert count_requests(page) == 1, dialogs
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.locator('#aiOrderRecognizer').is_visible()
    ctx.close()
    print('Desktop single screen, optional tools and selective carry across a slow save: OK', flush=True)


def verify_workspace(browser, base):
    ctx, page, dialogs = new_page(browser, base)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.set_default_timeout(6000)
    new_order(page, 'TOOLS-901')
    page.fill('#sizeLength', '35')
    page.fill('#sizeWidth', '19.6')
    page.click('#orderHelpers')
    page.click('#compareQuotes')
    assert page.inner_text('#helperResult'), errors
    page.evaluate("window.prompt = () => '測試範本'")
    page.click('#saveTemplate')
    page.fill('#sizeLength', '30')
    page.click('#useTemplate')
    assert page.input_value('#sizeLength') == '35', errors
    page.click('#saveOrderBtn')
    page.locator('#ordersTbody tr[data-edit]').filter(has_text='TOOLS-901').wait_for()
    page.click('#batchMode')
    page.locator('tr').filter(has_text='TOOLS-901').locator('.batch-select').check()
    page.select_option('#batchAction', label='已完成')
    page.click('#batchRun')
    page.wait_for_function("document.querySelector('#batchResult').textContent.includes('1 / 1')",timeout=6000)
    page.keyboard.press('Control+k')
    page.fill('.quick-find input', 'TOOLS-901')
    page.locator('.quick-find button').filter(has_text='TOOLS-901').click()
    page.locator('#ordersFormScreen:not(.hidden)').wait_for()
    assert page.input_value('#orderNumber') == 'TOOLS-901'
    assert not errors, errors
    ctx.close()
    print('Template, quote comparison, batch status, global search: OK')


def verify_live(browser, base):
    ctx, page, _ = new_page(browser,base)
    other, peer, _ = new_page(browser,base, without_poll=True)
    peer.wait_for_function("window.streamReady === true", timeout=8000)
    new_order(page,'LIVE-500')
    page.fill('#orderAddress','虛構倉庫甲')
    page.click('#saveOrderBtn')
    page.locator('#ordersTbody tr[data-edit]').filter(has_text='LIVE-500').wait_for(timeout=8000)
    peer.locator('#ordersTbody tr[data-edit]').filter(has_text='LIVE-500').wait_for(timeout=8000)
    open_saved_order(page,'LIVE-500')
    page.fill('#orderAddress','虛構倉庫乙')
    page.click('#saveOrderBtn')
    page.locator('#ordersListScreen:not(.hidden)').wait_for(timeout=8000)
    page.locator('#pendingSaveBadge').wait_for(state='hidden',timeout=8000)
    peer.evaluate("document.querySelector('#settingsBtn').click()")
    peer.click('[data-settings-category-open="maintenance"]', timeout=8000)
    peer.fill('#historyNumber','LIVE-500')
    peer.click('#checkHistory')
    peer.locator('#historyDiff summary').first.click(timeout=6000)
    assert '虛構倉庫乙 → 虛構倉庫甲' in peer.inner_text('#historyDiff')
    peer.click('#historyDiff button')
    peer.wait_for_function("document.querySelector('#historyDiff').textContent.includes('已復原')",timeout=6000)
    ctx.close()
    other.close()
    print('SSE without polling across browser contexts and admin version restore OK')


def main():
    with tempfile.TemporaryDirectory(prefix='sanqing-order-ui-') as data_dir:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=data_dir, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   APP_SESSION_SECRET='isolated-order-fixture-secret')
        with tempfile.TemporaryFile(mode='w+') as log:
            proc = subprocess.Popen([sys.executable, 'api_server.py', '--host', '127.0.0.1', '--port', str(port)],
                                    cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                wait_for_server(base, proc)
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True, executable_path=os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium') or None, args=['--no-sandbox'])
                    try:
                        if os.environ.get('SANQING_SSE') == '1':
                            verify_live(browser, base)
                            return
                        if os.environ.get('ORDER_WORKSPACE_TEST') == '1':
                            verify_workspace(browser, base)
                            return
                        if os.environ.get('ORDER_SAVE_STRESS') == '1':
                            verify_rapid_entry(browser, base)
                            return
                        verify_duplicate_hint(browser, base)
                        verify_compact_entry(browser, base)
                        ctx, page, dialogs = new_page(browser, base)
                        gate(page)
                        for number in ['UI-QUEUE-1','UI-QUEUE-2']:
                            new_order(page, number)
                            page.locator('#saveOrderBtn').click()
                            page.locator('#ordersListScreen:visible').wait_for(timeout=5000)
                            page.locator('tr[data-pending-order]').filter(has_text=number).wait_for()
                        assert count_requests(page) == 2
                        assert page.locator('tr[data-pending-order] [data-quick-status]').count() == 0
                        new_order(page, 'UI-NEXT')
                        release(page)
                        page.locator('#pendingSaveBadge').wait_for(state='hidden')
                        assert page.locator('#orderNumber').input_value() == 'UI-NEXT'
                        assert form_visible(page)
                        print('two durable pending saves, next form preserved: OK', flush=True)
                        ctx.close()

                        ctx, page, dialogs = new_page(browser, base)
                        gate(page)
                        new_order(page, 'UI-RECOVER')
                        page.locator('#saveOrderBtn').click()
                        page.locator('tr[data-pending-order]').wait_for()
                        page.reload(wait_until='domcontentloaded')
                        page.wait_for_function('window.__appBootstrapped')
                        page.fill('#username','admin')
                        page.fill('#password', PASSWORD)
                        page.click('#loginForm button[type=submit]')
                        page.click('[data-target="ordersView"]')
                        page.locator('tr[data-edit]').filter(has_text='UI-RECOVER').wait_for(timeout=15000)
                        assert count_requests(page) == 1
                        print('reload before commit verifies and replays original once: OK', flush=True)
                        ctx.close()
                        ctx, page, dialogs = new_page(browser, base)
                        new_order(page, 'UI-OFFLINE')
                        ctx.set_offline(True)
                        page.wait_for_function('!navigator.onLine')
                        page.locator('#saveOrderBtn').click()
                        page.locator('tr[data-pending-order]').filter(has_text='離線待補送').wait_for(timeout=5000)
                        assert count_requests(page) == 0
                        ctx.set_offline(False)
                        page.locator('tr[data-edit]').filter(has_text='UI-OFFLINE').wait_for(timeout=12000)
                        assert count_requests(page) == 1
                        print('offline entry resumes once after reconnection: OK', flush=True)
                        ctx.close()

                        ctx, page, dialogs = new_page(browser, base)
                        gate(page, mode='conflict')
                        new_order(page, 'UI-BACKGROUND-CONFLICT')
                        page.locator('#saveOrderBtn').click()
                        page.locator('tr[data-pending-order]').wait_for()
                        release(page)
                        page.locator('tr[data-pending-order]').filter(has_text='資料衝突').wait_for(timeout=5000)
                        page.locator('#pendingSaveBadge').click()
                        page.locator('.save-tray summary').click()
                        assert 'UI-BACKGROUND-CONFLICT' in page.locator('.save-tray pre').inner_text()
                        assert count_requests(page) == 1
                        page.reload(wait_until='domcontentloaded')
                        page.wait_for_function('window.__appBootstrapped')
                        page.fill('#username', 'admin')
                        page.fill('#password', PASSWORD)
                        page.click('#loginForm button[type=submit]')
                        page.click('[data-target="ordersView"]')
                        page.locator('tr[data-pending-order]').filter(has_text='請手動核對').wait_for(timeout=5000)
                        assert count_requests(page) == 0
                        print('background conflict survives reload without blind replay: OK', flush=True)
                        ctx.close()

                        # A request in flight remains visible, indicates progress, and rejects a second submit.
                        ctx, page, dialogs = new_page(browser, base)
                        page.evaluate("window.__saveGate.editOnSend = '尚未送出的新內容'")
                        new_order(page, 'UI-WAIT-001')
                        gate(page)
                        page.locator('#saveOrderBtn').click()
                        wait_requests(page)
                        assert form_visible(page)
                        assert page.locator('#saveOrderBtn').is_disabled()
                        assert '處理' in page.locator('#saveOrderBtn').inner_text() or '儲存' in page.locator('#orderSaveStatus').inner_text()
                        page.evaluate("document.querySelector('#orderForm').dispatchEvent(new Event('submit', {bubbles:true,cancelable:true}))")
                        page.wait_for_timeout(200)
                        assert count_requests(page) == 1, 'second submit sent a duplicate write'
                        # An edit made after submission must survive the first response.
                        assert page.locator('#orderAddress').input_value() == '尚未送出的新內容'
                        release(page)
                        wait_idle(page)
                        assert form_visible(page), 'confirmation erased newer edits'
                        assert page.locator('#orderAddress').input_value() == '尚未送出的新內容'
                        print('pending, duplicate submit and edits during save: OK', flush=True)
                        ctx.close()

                        # A normal confirmed write can return to the list and must be editable.
                        ctx, page, dialogs = new_page(browser, base)
                        new_order(page, 'UI-CONFLICT-002')
                        gate(page, blocked=False)
                        page.locator('#saveOrderBtn').click()
                        page.locator('#ordersListScreen:not(.hidden)').wait_for(timeout=15000)
                        open_saved_order(page, 'UI-CONFLICT-002')
                        page.locator('#orderItemName').fill('本機編輯保留')
                        gate(page, mode='conflict', blocked=False)
                        page.locator('#saveOrderBtn').click()
                        wait_requests(page)
                        captured = page.evaluate('window.__saveGate.requests[0].body')
                        assert captured.get('_expectedVersion', 0), 'existing order was saved without the version that was opened'
                        release(page)
                        page.wait_for_function("() => document.querySelector('#orderForm').dataset.saveBlocked === 'conflict'", timeout=15000)
                        assert form_visible(page)
                        assert page.locator('#orderItemName').input_value() == '本機編輯保留'
                        print('server conflict retains the form and sends the viewed version: OK', flush=True)
                        ctx.close()

                        # Switching to another order while the first is in flight must not
                        # let the first response erase or close the newly opened form.
                        ctx, page, dialogs = new_page(browser, base)
                        new_order(page, 'UI-NAV-004')
                        gate(page)
                        page.locator('#saveOrderBtn').click()
                        wait_requests(page)
                        page.locator('#ordersView [data-order-screen="list"]').first.click()
                        page.locator('#ordersListScreen:not(.hidden)').wait_for()
                        open_saved_order(page, 'UI-CONFLICT-002')
                        page.locator('#orderItemName').fill('另一張工單的新內容')
                        release(page)
                        page.wait_for_timeout(800)
                        assert form_visible(page), 'first response closed a different order'
                        assert page.locator('#orderNumber').input_value() == 'UI-CONFLICT-002'
                        assert page.locator('#orderItemName').input_value() == '另一張工單的新內容'
                        print('list navigation and opening another order during save: OK', flush=True)
                        ctx.close()

                        # Model the critical case: server saved successfully, but the response vanished.
                        ctx, page, dialogs = new_page(browser, base)
                        new_order(page, 'UI-LOST-003')
                        gate(page, mode='lost', blocked=False)
                        page.locator('#saveOrderBtn').click()
                        wait_requests(page)
                        captured = page.evaluate('window.__saveGate.requests[0]')
                        release(page)
                        page.locator('#orderVerifySaveBtn').wait_for(state='visible', timeout=15000)
                        assert form_visible(page)
                        assert page.locator('#orderNumber').input_value() == 'UI-LOST-003'
                        assert page.locator('#saveOrderBtn').is_disabled(), 'unknown result may not be retried blindly'
                        page.evaluate("document.querySelector('#orderForm').dispatchEvent(new Event('submit', {bubbles:true,cancelable:true}))")
                        page.wait_for_timeout(200)
                        assert count_requests(page) == 1
                        page.evaluate("window.__saveGate.mode = 'pass'")
                        page.locator('#orderVerifySaveBtn').click()
                        page.wait_for_function("() => document.querySelector('#orderSaveStatus').textContent.includes('已確認')", timeout=15000)
                        assert page.locator('#orderNumber').input_value() == 'UI-LOST-003'
                        assert page.evaluate("Number(document.querySelector('#orderForm').dataset.expectedVersion)") > 0
                        assert not page.locator('#saveOrderBtn').is_disabled()
                        assert count_requests(page) == 1, 'verification must not send another PUT'
                        assert captured['body'].get('id'), 'request needs a stable identifier for verification'
                        print('lost response blocks retry and verification does not write twice: OK', flush=True)
                        ctx.close()
                        # When the encryption key is unavailable, protect the
                        # current unsaved form without locking the work-order list.
                        ctx, page, dialogs = new_page(browser, base, deny_draft_key=True)
                        new_order(page, 'UI-UNPROTECTED-006')
                        page.wait_for_function("() => document.querySelector('[aria-label=\"工單草稿\"] [role=status]').textContent.includes('無法保護')", timeout=10000)
                        page.locator('#clearOrderBtn').click()
                        assert any('無法保存工單草稿' in message for message in dialogs), dialogs
                        assert page.locator('#orderNumber').input_value() == 'UI-UNPROTECTED-006'
                        page.locator('#ordersView [data-order-screen="list"]').first.click()
                        page.locator('#ordersListScreen:not(.hidden)').wait_for()
                        # Directly invoke the same row-edit handler after the list is visible;
                        # separate tests exercise the actual mobile tap and list rendering.
                        page.evaluate("""async () => {
                          const entries = performance.getEntriesByType('resource').map(e => e.name);
                          const {state} = await import(entries.find(url => url.includes('/js/store.js?')));
                          const {openOrderForEdit} = await import(entries.find(url => url.includes('/js/orders.js?')));
                          const other = state.orders.find(item => item.orderNumber === 'UI-CONFLICT-002');
                          if (!other) throw new Error('fixture order missing');
                          openOrderForEdit(state, other.id);
                        }""")
                        assert len(dialogs) >= 2, dialogs
                        assert page.locator('#orderNumber').input_value() == 'UI-UNPROTECTED-006'
                        print('unavailable draft protection preserves form while list remains accessible: OK', flush=True)
                        ctx.close()

                        # Draft data survives reload but stays private between accounts
                        # using the same browser profile. No order write is performed.
                        ctx, page, dialogs = new_page(browser, base)
                        new_order(page, 'PRIVATE-DRAFT-005')
                        page.locator('#orderAddress').fill('帳號私有草稿內容')
                        page.wait_for_function("() => [...document.querySelectorAll('[aria-label=\"選擇工單草稿\"] option')].some(o => o.textContent.includes('PRIVATE-DRAFT-005'))", timeout=15000)
                        stored = page.evaluate("Object.entries(localStorage).filter(([k]) => k.startsWith('sanqing-order-draft-v1:')).map(([,v]) => v).join(' ')")
                        assert stored and 'PRIVATE-DRAFT-005' not in stored and '帳號私有草稿內容' not in stored
                        created = page.evaluate("""async () => {
                          const storeUrl = performance.getEntriesByType('resource').map(entry => entry.name).find(url => url.includes('/js/store.js?'));
                          const {state} = await import(storeUrl);
                          const res = await fetch('/api/users', {method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+state.authToken},body:JSON.stringify({action:'create_account',username:'draft-other',password:'other-fixture-pass-123',display:'另一位員工',role:'ops',allowedViews:['ordersView'],adminPassword:'temporary-fixture-pass-123'})});
                          return {status:res.status, data:await res.json()};
                        }""")
                        assert created['status'] == 200, created
                        page.reload(wait_until='domcontentloaded')
                        page.wait_for_function('window.__appBootstrapped === true', timeout=15000)
                        page.locator('#loginView:not(.hidden)').wait_for(timeout=15000)
                        page.locator('#username').fill('admin')
                        page.locator('#password').fill(PASSWORD)
                        page.locator('#loginForm button[type=submit]').click()
                        page.locator('#dashboardView:not(.hidden)').wait_for(timeout=15000)
                        page.locator('[data-target="ordersView"]').click()
                        page.locator('#ordersView [data-order-screen="form"]').first.click()
                        select = page.locator('[aria-label="選擇工單草稿"]')
                        page.wait_for_function("() => [...document.querySelectorAll('[aria-label=\"選擇工單草稿\"] option')].some(o => o.textContent.includes('PRIVATE-DRAFT-005'))", timeout=15000)
                        select.select_option(label=next(o.inner_text() for o in select.locator('option').all() if 'PRIVATE-DRAFT-005' in o.inner_text()))
                        page.get_by_role('button', name='恢復草稿').click()
                        page.wait_for_function("() => document.querySelector('#orderAddress').value === '帳號私有草稿內容'")
                        assert page.locator('#orderNumber').input_value() == 'PRIVATE-DRAFT-005'
                        page.locator('#ordersView [data-back]').click()
                        page.locator('#logoutBtn').click()
                        page.locator('#loginView:not(.hidden)').wait_for(timeout=15000)
                        page.locator('#username').fill('draft-other')
                        page.locator('#password').fill('other-fixture-pass-123')
                        page.locator('#loginForm button[type=submit]').click()
                        page.locator('#dashboardView:not(.hidden)').wait_for(timeout=15000)
                        page.locator('[data-target="ordersView"]').click()
                        page.locator('#ordersView [data-order-screen="form"]').first.click()
                        page.wait_for_function("() => document.querySelector('[aria-label=\"工單草稿\"] [role=status]').textContent.includes('加密保存在')", timeout=15000)
                        assert 'PRIVATE-DRAFT-005' not in select.inner_text()
                        assert page.locator('#orderAddress').input_value() != '帳號私有草稿內容'
                        print('encrypted draft survives reload and stays isolated across accounts: OK', flush=True)
                        ctx.close()

                        ctx, page, dialogs = new_page(browser, base)
                        gate(page)
                        new_order(page, 'PRIVATE-QUEUE')
                        page.locator('#saveOrderBtn').click()
                        page.locator('tr[data-pending-order]').wait_for()
                        page.reload(wait_until='domcontentloaded')
                        page.wait_for_function('window.__appBootstrapped')
                        page.fill('#username', 'draft-other')
                        page.fill('#password', 'other-fixture-pass-123')
                        page.click('#loginForm button[type=submit]')
                        page.click('[data-target="ordersView"]')
                        page.locator('tr[data-edit]').first.wait_for()
                        assert page.locator('#pendingSaveBadge').is_hidden()
                        assert 'PRIVATE-QUEUE' not in page.locator('#ordersTbody').inner_text()
                        assert count_requests(page) == 0
                        print('different account cannot display or submit a pending save: OK', flush=True)
                        ctx.close()
                    finally:
                        browser.close()
            except Exception:
                log.seek(0)
                print('Fixture server log:\n' + log.read()[-4000:], file=sys.stderr)
                raise
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == '__main__':
    main()
