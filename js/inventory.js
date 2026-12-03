import { $, money, downloadCsv, escapeHtml, formatBusinessTimestamp } from './shared.js?v=20261203-code-improvements-4';

import { createBusyAction } from './busy-action.js?v=20261023-busy-actions-1';
import { parseInventoryCsv } from './csv.js?v=20261015-audit-fixes-1';

function buildItem(state) {
  return {
    id: $('inventoryItemId').value || crypto.randomUUID(),
    material: $('inventoryMaterial').value.trim(),
    category: $('inventoryCategory').value.trim(),
    stock: Number($('inventoryStock').value || 0),
    unit: $('inventoryUnit').value.trim() || 'kg',
    safetyStock: Number($('inventorySafetyStock').value || state.settings?.inventoryLowStockDefault || 100),
    note: $('inventoryNote').value.trim(),
    updatedAt: new Date().toISOString(),
  };
}

function clearInventoryForm() {
  $('inventoryForm')?.reset();
  if ($('inventoryItemId')) $('inventoryItemId').value = '';
}

function toSafeNumber(value, fallback = 0) {
  const num = Number(value);
  return Number.isFinite(num) ? num : fallback;
}

function sortInventoryItems(items) {
  const sortBy = $('inventorySort')?.value || 'updatedAt-desc';
  const source = [...items];
  source.sort((a, b) => {
    if (sortBy === 'material-asc') return String(a.material || a.name || '').localeCompare(String(b.material || b.name || ''), 'zh-Hant');
    if (sortBy === 'stock-asc') return toSafeNumber(a.stock) - toSafeNumber(b.stock);
    if (sortBy === 'stock-desc') return toSafeNumber(b.stock) - toSafeNumber(a.stock);
    if (sortBy === 'safety-asc') {
      const riskA = toSafeNumber(a.stock) - toSafeNumber(a.safetyStock);
      const riskB = toSafeNumber(b.stock) - toSafeNumber(b.safetyStock);
      return riskA - riskB;
    }
    return Number(b._updatedAt || 0) - Number(a._updatedAt || 0);
  });
  return source;
}

export function renderInventory(state) {
  const body = $('inventoryTbody');
  const items = state.inventoryItems || [];
  const keyword = ($('inventorySearch')?.value || '').trim().toLowerCase();
  const page = state.pagination?.inventoryItems;
  const serverPage = page?.summary && String(page.query || '').trim().toLowerCase() === keyword
    && page.sort === $('inventorySort')?.value;
  const visible = serverPage ? items : sortInventoryItems(items.filter(item =>
    [item.material || item.name, item.category, item.note].some(value => String(value || '').toLowerCase().includes(keyword))));
  if ($('inventoryItemsCount')) $('inventoryItemsCount').textContent = serverPage ? String(page.total) : '—';
  if ($('inventoryLowCount')) $('inventoryLowCount').textContent = serverPage ? String(page.summary.low) : '—';
  if ($('inventoryStockValue')) $('inventoryStockValue').textContent = serverPage
    ? page.summary.units.map(([unit, amount]) => `${money(amount)} ${unit}`).join(' / ') || '—' : '—';
  if (!body) return;
  body.innerHTML = visible.map((item) => {
    const low = Number(item.stock || 0) <= Number(item.safetyStock || 0);
    const danger = Number(item.stock || 0) <= Number(item.safetyStock || 0) * 0.5;
    return `<tr>
      <td><span class="${danger ? 'stock-danger' : low ? 'stock-warning' : ''}">${escapeHtml(item.material || item.name || '-')}</span></td>
      <td>${escapeHtml(item.category || '-')}</td>
      <td>${money(item.stock)} ${escapeHtml(item.unit || '')}</td>
      <td>${money(item.safetyStock)} ${escapeHtml(item.unit || '')}</td>
      <td><span class="tag ${danger ? 'danger' : low ? 'warn' : ''}">${danger ? '危險' : low ? '偏低' : '正常'}</span></td>
      <td>${escapeHtml(item.note || '-')}</td>
      <td>${escapeHtml(formatBusinessTimestamp(item.updatedAt) || '-')}</td>
      <td><button class="btn" data-edit-inventory="${escapeHtml(item.id)}">編輯</button></td>
    </tr>`;
  }).join('');
}

export function bindInventoryEvents(state, saveRecord, reloadInventory) {
  const status = $('inventoryOperationStatus');
  const form = $('inventoryForm');
  const submit = form?.querySelector('button[type=submit]');
  const exportButton = $('inventoryExportBtn');
  const fileInput = $('inventoryImportFile');
  const busy = createBusyAction();
  let editVersion = 0;
  let newId;
  let working = false;
  let accountId = state.accountId;

  async function request(url, token, items) {
    const response = await fetch(url, {
      headers: { Authorization: `Bearer ${token}`, ...(items && { 'Content-Type': 'application/json' }) },
      cache: 'no-store',
      ...(items && { method: 'POST', body: JSON.stringify({ items }) }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data?.ok) throw new Error(data?.error || `HTTP ${response.status}`);
    return data;
  }
  function clearForm() {
    clearInventoryForm();
    editVersion = 0;
    newId = null;
  }
  function run(button, task, pending) {
    if (working) return;
    const owner = state.accountId;
    const token = state.authToken;
    const current = () => state.accountId === owner && state.authToken === token;
    working = true;
    return busy({ button, controls: [...form.elements, fileInput, exportButton], task: async () => {
      status.textContent = pending;
      try { await task(token, current); }
      catch (error) { if (current()) status.textContent = error.message; }
      finally { working = false; }
    } });
  }
  window.addEventListener('app:auth-changed', () => {
    if (state.accountId === accountId) return;
    accountId = state.accountId;
    clearForm();
    fileInput.value = '';
    $('inventorySearch').value = '';
    status.textContent = '';
  });
  form?.addEventListener('submit', event => {
    event.preventDefault();
    if (working) return;
    const item = buildItem(state);
    if (!item.material) return alert('請輸入材料名稱。');
    if (!$('inventoryItemId').value) {
      newId ||= item.id;
      item.id = newId;
    }
    run(submit, async (_token, current) => {
      if (await saveRecord('inventoryItems', item, editVersion) && current()) {
        clearForm();
        status.textContent = '庫存品項已儲存。';
        try {
          await reloadInventory('inventoryItems', 1, $('inventorySearch')?.value || '');
        } catch (error) {
          if (current()) status.textContent = `庫存品項已儲存，清單更新失敗：${error.message}`;
        }
      }
    }, '正在儲存品項…');
  });
  $('inventoryClearBtn')?.addEventListener('click', clearForm);
  $('inventorySearch')?.addEventListener('input', () => renderInventory(state));
  $('inventorySort')?.addEventListener('change', () => {
    renderInventory(state);
    const owner = state.authToken;
    void reloadInventory('inventoryItems', 1, $('inventorySearch')?.value || '').catch(error => {
      if (state.authToken === owner) status.textContent = `庫存排序失敗：${error.message}`;
    });
  });

  exportButton?.addEventListener('click', () => {
    const query = $('inventorySearch')?.value || '';
    run(exportButton, async (token, current) => {
      const matches = new Map();
      let cursor;
      for (let page = 1; ; page++) {
        const args = new URLSearchParams({ page, q: query });
        if (cursor) {
          args.set('afterTick', cursor[0]);
          args.set('afterId', cursor[1]);
        }
        const data = await request('/api/inventory/export?' + args, token);
        if (!current()) return;
        for (const item of data.items) matches.set(item.id, item);
        cursor = data.nextCursor;
        if ('nextCursor' in data ? !cursor : page >= data.pages) break;
      }
      const items = sortInventoryItems(matches.values());
      const rows = [['品項', '分類', '庫存', '單位', '安全庫存', '備註', '更新時間']];
      items.forEach(item => rows.push([item.material || item.name, item.category, item.stock, item.unit, item.safetyStock, item.note, item.updatedAt]));
      downloadCsv('inventory-items.csv', rows);
      status.textContent = `已匯出所有符合搜尋條件的 ${items.length} 筆品項。`;
    }, '正在準備所有符合條件的品項…');
  });
  fileInput?.addEventListener('change', () => {
    const file = fileInput.files?.[0];
    if (!file || working) return;
    run(null, async (token, current) => {
      try {
        const rows = parseInventoryCsv(await file.text());
        if (!current()) return;
        if (!rows.length) throw new Error('檔案沒有庫存資料。');
        const preview = rows.slice(0, 5).map(row => `${row.material}：${row.stock} ${row.unit}`).join('\n');
        if (!window.confirm(`準備匯入 ${rows.length} 個品項，系統會搜尋所有頁面的同名品項。
${preview}`)) {
          status.textContent = '已取消匯入。';
          return;
        }
        if (new Blob([JSON.stringify({ items: rows })]).size > 4_490_000) {
          throw new Error('庫存檔案超過網站的上傳上限，請分成較小的檔案。');
        }
        const data = await request('/api/inventory/import', token, rows);
        if (!current()) return;
        status.textContent = `已匯入 ${data.imported} 筆庫存。`;
        try { await reloadInventory('inventoryItems', 1, $('inventorySearch')?.value || ''); }
        catch { if (current()) status.textContent += ' 列表載入失敗，請重新搜尋。'; }
      } finally { fileInput.value = ''; }
    }, '正在檢查庫存檔案…');
  });

  $('inventoryTbody')?.addEventListener('click', event => {
    if (working) return;
    const btn = event.target.closest('button[data-edit-inventory]');
    const item = state.inventoryItems.find(row => row.id === btn?.dataset.editInventory);
    if (!item) return;
    $('inventoryItemId').value = item.id;
    editVersion = item._updatedAt;
    $('inventoryMaterial').value = item.material || item.name || '';
    $('inventoryCategory').value = item.category || '';
    $('inventoryStock').value = item.stock ?? '';
    $('inventoryUnit').value = item.unit || '';
    $('inventorySafetyStock').value = item.safetyStock ?? '';
    $('inventoryNote').value = item.note || '';
  });
}
