"""Inventory preview and stale-write regression against an isolated server."""
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from order_save_browser_smoke import PASSWORD, ROOT, wait_for_server


def main():
    with tempfile.TemporaryDirectory(prefix='sq-inventory-preview-') as directory:
        item = {'id': 'paper', 'material': '紙', 'category': '原料', 'stock': 100,
                'unit': 'kg', 'safetyStock': 20, 'note': '舊備註'}
        inventory = {'paper': {'data': item, 'updatedAt': 1000, 'deleted': False}}
        for index in range(100):
            material_id = f'box-{index:03d}'
            box = {**item, 'id': material_id, 'material': f'紙箱 {index}', 'stock': 0 if index == 0 else 100}
            inventory[material_id] = {'data': box, 'updatedAt': 10 + index, 'deleted': False}
        Path(directory, 'records.json').write_text(json.dumps({'inventory': inventory}), encoding='utf-8')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, APP_DATA_DIR=directory, DATABASE_URL='', INIT_ADMIN_PASSWORD=PASSWORD,
                   APP_SESSION_SECRET='inventory-preview-test')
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
                    page.locator('[data-target="inventoryView"]').click()
                    expect(page.locator('#inventoryTbody tr')).to_have_count(100)
                    expect(page.get_by_text('符合條件的品項總數', exact=True).locator('..')).to_contain_text('101')
                    expect(page.get_by_text('其中低庫存品項', exact=True).locator('..')).to_contain_text('1')
                    page.locator('#inventorySort').select_option('low-stock')
                    expect(page.locator('#inventoryItemsCount')).to_have_text('1')
                    expect(page.locator('#inventoryTbody tr')).to_have_count(1)
                    expect(page.locator('#inventoryTbody')).to_contain_text('紙箱 0')
                    page.locator('#inventorySort').select_option('updatedAt-desc')
                    expect(page.locator('#inventoryItemsCount')).to_have_text('101')
                    csv = '品項,分類,庫存,單位,安全庫存,備註\n紙,原料,80,kg,20,新備註\n油,耗材,2,桶,1,新\n'
                    file = {'name':'inventory.csv', 'mimeType':'text/csv', 'buffer':csv.encode()}
                    page.locator('#inventoryImportFile').set_input_files(file)
                    dialog = page.get_by_role('dialog', name='庫存匯入預覽')
                    expect(dialog).to_contain_text('新增 1 筆，修改 1 筆')
                    expect(dialog).to_contain_text('庫存：100 → 80')
                    expect(dialog).to_contain_text('備註：舊備註 → 新備註')
                    dialog.get_by_role('button', name='取消').click()
                    expect(page.locator('#inventoryOperationStatus')).to_contain_text('已取消匯入')
                    assert json.loads(Path(directory, 'records.json').read_text())['inventory']['paper']['data']['stock'] == 100
                    page.locator('#inventoryImportFile').set_input_files(file)
                    expect(dialog).to_be_visible()
                    # Another user's edit invalidates the exact preview.
                    rows = json.loads(Path(directory, 'records.json').read_text())
                    rows['inventory']['paper']['updatedAt'] = 1001
                    rows['inventory']['paper']['data']['stock'] = 75
                    Path(directory, 'records.json').write_text(json.dumps(rows), encoding='utf-8')
                    dialog.get_by_role('button', name='確認匯入').click()
                    expect(page.locator('#inventoryOperationStatus')).to_contain_text('請重新預覽')
                    assert json.loads(Path(directory, 'records.json').read_text())['inventory']['paper']['data']['stock'] == 75
                    page.locator('#inventoryImportFile').set_input_files(file)
                    expect(dialog).to_contain_text('庫存：75 → 80')
                    dialog.get_by_role('button', name='確認匯入').click()
                    expect(page.locator('#inventoryOperationStatus')).to_contain_text('已匯入 2 筆')
                    saved = json.loads(Path(directory, 'records.json').read_text())['inventory']
                    assert saved['paper']['data']['stock'] == 80
                    assert len(saved) == len(inventory) + 1
                    paper = page.locator('#inventoryTbody tr').filter(has_text='新備註')
                    paper.get_by_role('button',name='異動',exact=True).click()
                    move = page.get_by_role('dialog',name='庫存異動',exact=True)
                    move.get_by_label('異動類型').select_option('issue')
                    move.get_by_label('異動數量').fill('5')
                    move.get_by_label('異動原因').fill('fixture usage')
                    move.get_by_role('button',name='確認異動').click()
                    expect(move).not_to_be_visible()
                    expect(page.locator('#inventoryOperationStatus')).to_contain_text('75')
                    expect(paper).to_contain_text('75')
                    paper.get_by_role('button',name='紀錄',exact=True).click()
                    history = page.get_by_role('dialog',name='庫存異動紀錄',exact=True)
                    expect(history).to_contain_text('fixture usage')
                    expect(history).to_contain_text('領料')
                    history.get_by_role('button',name='關閉').click()
                    browser.close()
            finally:
                server.terminate()
                server.wait()
    print('Inventory import preview, cancel, concurrent update and confirmed import: OK')


if __name__ == '__main__':
    main()
