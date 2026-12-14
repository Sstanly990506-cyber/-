import { $, money, downloadCsv, escapeHtml, formatBusinessTimestamp } from './shared.js?v=20261203-code-improvements-4';

import { createBusyAction } from './busy-action.js?v=20261023-busy-actions-1';
import { parseInventoryCsv } from './csv.js?v=20261015-audit-fixes-1';
import { requestApiJson } from './api-read.js?v=20261203-code-improvements-5';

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
  const source = [...items].filter(item => sortBy !== 'low-stock' || toSafeNumber(item.stock) <= toSafeNumber(item.safetyStock));
  source.sort((a, b) => {
    if (sortBy === 'material-asc') return String(a.material || a.name || '').localeCompare(String(b.material || b.name || ''), 'zh-Hant');
    if (sortBy === 'stock-asc') return toSafeNumber(a.stock) - toSafeNumber(b.stock);
    if (sortBy === 'stock-desc') return toSafeNumber(b.stock) - toSafeNumber(a.stock);
    if (sortBy === 'safety-asc' || sortBy === 'low-stock') {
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
  const pending = state.outbox?.list('inventory') || [];
  const byId = new Map(pending.map(job => [job.row.id, job]));
  body.innerHTML = [...pending.map(job => job.row), ...visible.filter(item => !byId.has(item.id))].map((item) => {
    const low = Number(item.stock || 0) <= Number(item.safetyStock || 0);
    const danger = Number(item.stock || 0) <= Number(item.safetyStock || 0) * 0.5;
    const restock = item.replenishQuantity != null ? String(item.replenishQuantity) : '';
    return `<tr>
      <td><span class="${danger ? 'stock-danger' : low ? 'stock-warning' : ''}">${escapeHtml(item.material || item.name || '-')}</span></td>
      <td>${escapeHtml(item.category || '-')}</td>
      <td>${money(item.stock)} ${escapeHtml(item.unit || '')}</td>
      <td>${money(item.safetyStock)} ${escapeHtml(item.unit || '')}</td>
      <td><span class="tag ${danger ? 'danger' : low ? 'warn' : ''}">${danger ? '危險' : low ? '偏低' : '正常'}</span>${low && restock ? `<small> 補貨差額 ${escapeHtml(restock)} ${escapeHtml(item.unit || 'kg')}</small>` : ''}</td>
      <td>${escapeHtml(item.note || '-')}</td>
      <td>${escapeHtml(formatBusinessTimestamp(item.updatedAt) || '-')}</td>
      <td>${byId.has(item.id) ? escapeHtml(byId.get(item.id).status) : `<button class="btn" data-edit-inventory="${escapeHtml(item.id)}">編輯</button> <button class="btn" data-inventory-history="${escapeHtml(item.id)}">異動</button>`}</td>
    </tr>`;
  }).join('');
}

const inventoryFields = [
  ['category', '分類'], ['stock', '庫存'], ['unit', '單位'],
  ['safetyStock', '安全庫存'], ['note', '備註'],
];

function prepareInventoryPreview(rows, existing) {
  const byName = new Map();
  for (const item of existing) {
    const name = String(item.material || item.name || '').trim();
    const matches = byName.get(name) || [];
    matches.push(item);
    byName.set(name, matches);
  }
  return rows.map(row => {
    const matches = byName.get(row.material) || [];
    if (matches.length > 1) throw new Error(`庫存品項「${row.material}」已有重複資料，請先核對清單。`);
    const previous = matches[0];
    const changes = inventoryFields.flatMap(([field, label]) => {
      const before = String(previous?.[field] ?? (field === 'unit' ? 'kg' : ''));
      const after = String(row[field] ?? '');
      if (previous && before === after) return [];
      return [`${label}：${previous ? before || '（空白）' : '（新增）'} → ${after || '（空白）'}`];
    });
    return { row, previous, changes };
  });
}

function confirmInventoryPreview(preview, current) {
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    dialog.className = 'order-actions-dialog';
    dialog.setAttribute('aria-label', '庫存匯入預覽');
    dialog.style.width = 'min(800px, calc(100% - 32px))';
    dialog.style.maxWidth = '90vw';
    dialog.style.maxHeight = '80vh';
    dialog.style.overflow = 'auto';
    const heading = document.createElement('h2');
    heading.textContent = '庫存匯入預覽';
    const summary = document.createElement('p');
    const added = preview.filter(item => !item.previous).length;
    const modified = preview.filter(item => item.previous && item.changes.length).length;
    summary.textContent = `共 ${preview.length} 筆，新增 ${added} 筆，修改 ${modified} 筆，無欄位變更 ${preview.length - added - modified} 筆。`;
    const list = document.createElement('ul');
    for (const item of preview) {
      const entry = document.createElement('li');
      const title = document.createElement('strong');
      title.textContent = `${item.previous ? (item.changes.length ? '修改' : '無變更') : '新增'}：${item.row.material}`;
      entry.append(title);
      if (item.changes.length) {
        const details = document.createElement('ul');
        for (const change of item.changes) {
          const line = document.createElement('li');
          line.textContent = change;
          details.append(line);
        }
        entry.append(details);
      }
      list.append(entry);
    }
    const accept = document.createElement('button');
    accept.type = 'button'; accept.className = 'btn primary'; accept.textContent = '確認匯入';
    const cancel = document.createElement('button');
    cancel.type = 'button'; cancel.className = 'btn'; cancel.textContent = '取消';
    accept.addEventListener('click', () => dialog.close('confirm'));
    cancel.addEventListener('click', () => dialog.close());
    const onAuth = () => { if (!current()) dialog.close(); };
    window.addEventListener('app:auth-changed', onAuth);
    dialog.addEventListener('close', () => {
      window.removeEventListener('app:auth-changed', onAuth);
      const confirmed = dialog.returnValue === 'confirm' && current();
      dialog.remove();
      resolve(confirmed);
    }, { once: true });
    dialog.append(heading, summary, list, accept, cancel);
    document.body.append(dialog);
    dialog.showModal();
  });
}

export function bindInventoryEvents(state, saveRecord, reloadInventory) {
  const status = $('inventoryOperationStatus');
  const form = $('inventoryForm');
  const submit = form?.querySelector('button[type=submit]');
  const exportButton = $('inventoryExportBtn');
  const fileInput = $('inventoryImportFile');
  const busy = createBusyAction();
  let editVersion = 0;
  let editOriginal = null;
  let newId;
  let working = false;
  let accountId = state.accountId;

  function request(url, token, items) {
    return requestApiJson(url, {
      headers: { Authorization: `Bearer ${token}`, ...(items && { 'Content-Type': 'application/json' }) },
      requireOk: true,
      timeout: items ? 60000 : 25000,
      ...(items && { method: 'POST', body: JSON.stringify({ items }) }),
    });
  }
  function clearForm() {
    clearInventoryForm();
    editVersion = 0;
    editOriginal = null;
    newId = null;
  }
  let reloadTimer;
  function refreshList(current) {
    clearTimeout(reloadTimer);
    reloadTimer = setTimeout(() => {
      if (current()) reloadInventory('inventoryItems', 1, $('inventorySearch')?.value || '').catch(() => {
        if (current() && !working) status.textContent = '清單更新失敗，請重新搜尋。';
      });
    }, 150);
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
    const unitKey = value => (String(value || 'kg').trim().toLowerCase() || 'kg');
    if (editOriginal && unitKey(item.unit) !== unitKey(editOriginal.unit)) {
      if (item.stock !== Number(editOriginal.stock ?? 0) || item.safetyStock !== Number(editOriginal.safetyStock ?? 0)) {
        return alert('請先保持原庫存與安全庫存數量，完成單位換算後再調整數量。');
      }
      if (!confirm(`確認將「${editOriginal.unit || 'kg'}」換算為「${item.unit}」？伺服器將等量換算庫存與安全庫存。`)) return;
      item._convertUnit = true;
    }
    if (!$('inventoryItemId').value) {
      newId ||= item.id;
      item.id = newId;
    }
    run(submit, async (_token, current) => {
      const version = editVersion;
      const send = async row => {
        const ok = await saveRecord('inventoryItems', row, version);
        if (ok && current()) refreshList(current);
        return ok;
      };
      const result = state.outbox ? await state.outbox.submit('inventory', item, version, send) : await send(item);
      if (result && current()) {
        clearForm();
        status.textContent = result.pending ? '已加密暫存，請查看儲存狀態。' : '庫存品項已儲存。';
        if (result.pending) renderInventory(state);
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
      const args = new URLSearchParams({ snapshot: '1', q: query, sort: $('inventorySort')?.value || '' });
      const { items } = await request('/api/inventory/export?' + args, token);
      if (!current()) return;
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
        const { items } = await request('/api/inventory/export?snapshot=1', token);
        if (!current()) return;
        status.textContent = `正在核對 ${rows.length} 筆庫存…`;
        const preview = prepareInventoryPreview(rows, items);
        if (!await confirmInventoryPreview(preview, current)) {
          if (current()) status.textContent = '已取消匯入。';
          return;
        }
        const confirmedRows = preview.map(({ row, previous }) => ({
          ...row, _previewId: previous?.id || '', _previewVersion: Number(previous?._updatedAt || 0),
        }));
        if (new Blob([JSON.stringify({ items: confirmedRows })]).size > 4_490_000) {
          throw new Error('庫存檔案超過網站的上傳上限，請分成較小的檔案。');
        }
        status.textContent = `正在匯入 ${confirmedRows.length} 筆庫存，等待伺服器確認…`;
        const data = await request('/api/inventory/import', token, confirmedRows);
        if (!current()) return;
        status.textContent = `已匯入 ${data.imported} 筆庫存。`;
        refreshList(current);
      } finally { fileInput.value = ''; }
    }, '正在檢查庫存檔案…');
  });

  $('inventoryTbody')?.addEventListener('click', async event => {
    const history = event.target.closest('button[data-inventory-history]');
    if (!history || working) return;
    const token = state.authToken, owner = state.accountId;
    const dialog = document.createElement('dialog');
    dialog.className = 'order-actions-dialog';
    dialog.setAttribute('aria-label', '庫存異動紀錄');
    dialog.style.maxWidth = '90vw';
    dialog.style.maxHeight = '80vh';
    dialog.style.overflow = 'auto';
    const title = document.createElement('h2');
    title.textContent = '庫存異動紀錄';
    const info = document.createElement('p');
    const entries = document.createElement('div');
    const more = document.createElement('button');
    more.type = 'button';
    more.textContent = '載入更多';
    more.hidden = true;
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = '關閉';
    close.onclick = () => dialog.close();
    dialog.append(title, info, entries, more, close);
    document.body.append(dialog);
    const current = () => dialog.open && state.authToken === token && state.accountId === owner;
    const onAccount = () => { if (!current() && dialog.open) dialog.close(); };
    window.addEventListener('app:auth-changed', onAccount);
    dialog.addEventListener('close', () => {
      window.removeEventListener('app:auth-changed', onAccount);
      dialog.remove();
    }, {once:true});
    dialog.showModal();
    let before = '';
    const snapshot = value => value
      ? `${value.material || '—'}：${value.stock ?? '—'} ${value.unit || '—'} / 安全庫存 ${value.safetyStock ?? '—'}${value.deleted ? '（已刪除）' : ''}`
      : '（無）';
    async function load() {
      more.disabled = true;
      info.textContent = '讀取中…';
      try {
        const result = await request('/api/inventory/movements?id=' + encodeURIComponent(history.dataset.inventoryHistory)
          + (before ? '&before=' + encodeURIComponent(before) : ''), token);
        if (!current()) return;
        for (const row of result.items || []) {
          const line = document.createElement('p');
          line.textContent = `${formatBusinessTimestamp(row.changedAt) || row.changedAt}｜${row.actor}｜${snapshot(row.before)} → ${snapshot(row.after)}`;
          entries.append(line);
        }
        before = result.nextCursor || '';
        info.textContent = entries.childElementCount ? '紀錄自系統開始追蹤時起保存。' : '目前沒有異動紀錄。';
        more.hidden = !before;
      } catch (error) {
        if (current()) info.textContent = error.message;
      } finally { more.disabled = false; }
    }
    more.onclick = load;
    await load();
  });
  $('inventoryTbody')?.addEventListener('click', event => {
    if (working) return;
    const btn = event.target.closest('button[data-edit-inventory]');
    const item = state.inventoryItems.find(row => row.id === btn?.dataset.editInventory);
    if (!item) return;
    $('inventoryItemId').value = item.id;
    editVersion = item._updatedAt;
    editOriginal = { unit: item.unit, stock: item.stock, safetyStock: item.safetyStock };
    $('inventoryMaterial').value = item.material || item.name || '';
    $('inventoryCategory').value = item.category || '';
    $('inventoryStock').value = item.stock ?? '';
    $('inventoryUnit').value = item.unit || '';
    $('inventorySafetyStock').value = item.safetyStock ?? '';
    $('inventoryNote').value = item.note || '';
  });
}
