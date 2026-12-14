"""Verify full audit imports, filtered downloads and paged notices in Chromium."""
import csv
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from order_save_browser_smoke import PASSWORD, ROOT, wait_for_server
from backup_browser_smoke import approve


def download_rows(page, button):
    with page.expect_download() as download:
        page.locator(button).click()
    with open(download.value.path(), encoding='utf-8-sig', newline='') as stream:
        return list(csv.reader(stream))


def check_audits(page):
    pending = []
    page.route('**/js/audit.js*', lambda route: pending.append(route), times=1)
    page.locator('[data-target="auditView"]').click()
    page.wait_for_function('document.querySelector("#auditImportFile") !== null')
    expect(page.locator('#auditImportFile')).to_be_disabled()
    page.wait_for_timeout(100)
    assert pending
    pending.pop().continue_()
    expect(page.locator('#auditImportFile')).to_be_enabled()
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['工單', '欄位', '修改前', '修改後', '時間', '使用者', '裝置/IP'])
    for index in range(501):
        writer.writerow([f'A-{index:04}', '品名', '', '藍色,"紙盒"', '2026-12-01', '員工', '桌機'])
    upload = dict(name='audits.csv', mimeType='text/csv', buffer=output.getvalue().encode())
    dialogs = []
    page.on('dialog', lambda dialog: (dialogs.append(dialog.message), dialog.accept()))
    page.locator('#auditImportFile').set_input_files(upload)
    approve(page)
    expect(page.locator('#auditPage')).to_contain_text('第 1 / 6 頁，共 501 筆')
    expect(page.locator('#auditImportFile')).to_be_enabled()
    assert any('新增 501 筆' in message for message in dialogs), dialogs
    page.locator('#auditImportFile').set_input_files(upload)
    approve(page)
    expect(page.locator('#auditImportFile')).to_be_enabled()
    assert any('先前已匯入 501 筆' in message for message in dialogs), dialogs

    page.locator('#auditNext').click()
    expect(page.locator('#auditPage')).to_contain_text('第 2 / 6 頁')
    expect(page.locator('#auditTbody tr')).to_have_count(100)
    audit = download_rows(page, '#exportAuditBtn')
    assert len(audit) == 502 and len({row[0] for row in audit[1:]}) == 501
    page.locator('#auditKeyword').fill('A-0000')
    expect(page.locator('#auditPage')).to_contain_text('共 1 筆')
    expect(page.locator('#auditTbody')).to_contain_text('A-0000')
    assert download_rows(page, '#exportAuditBtn')[1:] == [['A-0000', '品名', '', '藍色,"紙盒"', '2026-12-01', '員工', '桌機']]
    page.locator('#auditView [data-back]').click()


def check_notices(page):
    page.locator('[data-target="notificationsView"]').click()
    page.locator('#noticeKeyword').fill('日誌測試')
    expect(page.locator('#noticePage')).to_contain_text('第 1 / 3 頁，共 85 筆')
    expect(page.locator('#noticeWarningCount')).to_have_text('3')
    assert int(page.locator('#noticeTotalCount').text_content()) >= 85
    expect(page.locator('#notificationsList li')).to_have_count(40)
    page.locator('#noticeNext').click()
    expect(page.locator('#noticePage')).to_contain_text('第 2 / 3 頁')
    page.locator('#noticeNext').click()
    expect(page.locator('#notificationsList li')).to_have_count(5)
    assert len(download_rows(page, '#exportNoticeBtn')) == 86
    page.locator('#noticeKeyword').fill('日誌測試000')
    expect(page.locator('#noticePage')).to_contain_text('第 1 / 1 頁，共 1 筆')
    page.locator('#markNoticeReadBtn').click()
    expect(page.locator('#notificationsList .notice-read')).to_have_count(1)
    page.locator('#noticeKeyword').fill('日誌測試')
    page.locator('#noticeTypeFilter').select_option('warning')
    expect(page.locator('#noticePage')).to_contain_text('共 3 筆')
    warnings = download_rows(page, '#exportNoticeBtn')[1:]
    assert len(warnings) == 3 and sum(bool(row[4]) for row in warnings) == 1


def main():
    with tempfile.TemporaryDirectory(prefix='sq-log-pages-') as directory, socket.socket() as sock:
        events = {}
        for i in range(85):
            rid = f'notice-{i}'
            data = dict(id=rid, at=1796126400000 + i * 1000, level='warning' if i < 3 else 'info',
                        message=f'日誌測試{i:03}', user='員工')
            events[rid] = dict(data=data, updatedAt=100 + i, deleted=False)
        Path(directory, 'records.json').write_text(json.dumps({'events': events}), encoding='utf-8')
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        sock.close()
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=directory, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   APP_SESSION_SECRET='log-pages-test')
        with subprocess.Popen([sys.executable, 'api_server.py', '--host', '127.0.0.1', '--port', str(port)],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
            try:
                wait_for_server(base, server)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium') or None)
                    page = browser.new_page()
                    page.goto(base)
                    page.locator('#username').fill('admin')
                    page.locator('#password').fill(PASSWORD)
                    page.locator('#loginForm button[type=submit]').click()
                    check_audits(page)
                    check_notices(page)
                    browser.close()
            finally:
                server.terminate()
                server.wait()
    print('Audit import, retry, exports, full-history search and notification paging: OK')


if __name__ == '__main__':
    main()
