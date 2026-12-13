import { $, money, downloadCsv, escapeHtml, formatBusinessTimestamp } from './shared.js?v=20261203-code-improvements-4';

import { createBusyAction } from './busy-action.js?v=20261023-busy-actions-1';
import { parseInventoryCsv } from './csv.js?v=20261015-audit-fixes-1';
import { requestApiJson } from './api-read.js?v=20261203-code-improvements-5';

function parseConversions(text, base) {
  const entries = [];
  const seen = new Set();
  for (const line of String(text || '').split(/\r?\n/)) {
    if (!line.trim()) continue;
    const parts = line.split('=');
    const name = parts[0].trim(), factor = parts[1]?.trim();
    if (parts.length !== 2 || !name || name === base || seen.has(name) || !factor
        || !Number.isFinite(Number(factor)) || Number(factor) <= 0) throw new Error('換算格式錯誤，請輸入例如「箱=12」，不得重複基本單位。');
    seen.add(name);
    entries.push([name, factor]);
  }
  return Object.fromEntries(entries);
}

function buildItem(state) {
  return {
    id: $('inventoryItemId').value || crypto.randomUUID(),
    material: $('inventoryMaterial').value.trim(),
    category: $('inventoryCategory').value.trim(),
    stock: Number($('inventoryStock').value || 0),
    unit: $('inventoryUnit').value.trim() || 'kg',
    unitConversions: parseConversions($('inventoryConversions')?.value, $('inventoryUnit').value.trim() || 'kg'),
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
    return `<tr>
      <td><span class="${danger ? 'stock-danger' : low ? 'stock-warning' : ''}">${escapeHtml(item.material || item.name || '-')}</span></td>
      <td>${escapeHtml(item.category || '-')}</td>
      <td>${money(item.stock)} ${escapeHtml(item.unit || '')}</td>
      <td>${money(item.safetyStock)} ${escapeHtml(item.unit || '')}</td>
      <td><span class="tag ${danger ? 'danger' : low ? 'warn' : ''}">${danger ? '危險' : low ? '偏低' : '正常'}</span></td>
      <td>${escapeHtml(item.note || '-')}</td>
      <td>${escapeHtml(formatBusinessTimestamp(item.updatedAt) || '-')}</td>
      <td>${byId.has(item.id) ? escapeHtml(byId.get(item.id).status) : `<button class="btn" data-edit-inventory="${escapeHtml(item.id)}">編輯</button> <button class="btn" data-move-inventory="${escapeHtml(item.id)}">異動</button> <button class="btn" data-history-inventory="${escapeHtml(item.id)}">紀錄</button>`}</td>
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
    let item;
    try { item = buildItem(state); } catch (error) { status.textContent = error.message; return; }
    if (!item.material) return alert('請輸入材料名稱。');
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
        if (file.size > 4_490_000) throw new Error('檔案過大，請分批匯入。');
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

  function openInventoryDialog(title, current) {
    const dialog = document.createElement('dialog');
    dialog.className = 'order-actions-dialog';
    dialog.style.width = 'min(650px, calc(100% - 32px))';
    dialog.style.maxHeight = '80vh';
    dialog.style.overflow = 'auto';
    dialog.setAttribute('aria-label', title);
    const heading = document.createElement('h3'); heading.textContent = title;
    const body = document.createElement('div');
    const close = document.createElement('button');
    close.type = 'button'; close.className = 'btn'; close.textContent = '關閉';
    close.addEventListener('click', () => dialog.close());
    const auth = () => { if (!current()) dialog.close(); };
    window.addEventListener('app:auth-changed', auth);
    dialog.addEventListener('close', () => {
      window.removeEventListener('app:auth-changed', auth);
      dialog.remove();
    }, {once:true});
    dialog.append(heading, body, close);
    document.body.append(dialog);
    dialog.showModal();
    return {dialog, body, close};
  }

  function showMovement(item) {
    const token = state.authToken;
    const current = () => token === state.authToken;
    const {dialog, body, close} = openInventoryDialog('庫存異動', current);
    const form = document.createElement('form'); form.className='form-grid compact';
    const summary = document.createElement('p');
    summary.textContent = (item.material || item.name) + '｜目前 ' + item.stock + ' ' + (item.unit || 'kg');
    const action = document.createElement('select'); action.setAttribute('aria-label','異動類型');
    for (const [value,label] of [['receive','進料（增加）'],['issue','領料（減少）'],['count','盤點（輸入實際結餘）'],['adjust','調整（輸入新結餘）']]) action.append(new Option(label,value));
    const amount = document.createElement('input'); amount.type='number'; amount.step='any'; amount.min='0'; amount.required=true; amount.setAttribute('aria-label','異動數量');
    const unit = document.createElement('select'); unit.setAttribute('aria-label','異動單位');
    const base = item.unit || 'kg';
    unit.append(new Option(base,base));
    for (const [name,factor] of Object.entries(item.unitConversions || {})) unit.append(new Option(name+'（1 = '+factor+' '+base+'）',name));
    const reason = document.createElement('input'); reason.required=true; reason.maxLength=500; reason.placeholder='異動原因'; reason.setAttribute('aria-label','異動原因');
    const submit = document.createElement('button'); submit.type='submit'; submit.className='btn primary'; submit.textContent='確認異動';
    const message = document.createElement('p'); message.setAttribute('role','status');
    form.append(summary,action,amount,unit,reason,submit,message); body.append(form);
    const movementBusy = createBusyAction();
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!current()) return;
      void movementBusy({button:submit,controls:[action,amount,unit,reason,close],task:async()=>{
        try {
          const data = await requestApiJson('/api/inventory/movement',{
            method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
            body:JSON.stringify({id:item.id,expectedVersion:item._updatedAt,action:action.value,quantity:amount.value,unit:unit.value,reason:reason.value}),
            requireOk:true,timeout:25000
          });
          if (!current()) return;
          status.textContent = '異動已確認，最新庫存 ' + data.stock + ' ' + base;
          dialog.close();
          refreshList(current);
        } catch(error) {
          if (!current()) return;
          message.textContent = '未確認異動：'+error.message+'。請關閉視窗核對最新庫存後再試。';
          // Keep input for inspection, but never resend an uncertain delta.
          refreshList(current);
          queueMicrotask(()=>{submit.disabled=true;});
        }
      }});
    });
  }

  function showHistory(item) {
    const token=state.authToken;
    const current=()=>token===state.authToken;
    const {dialog,body}=openInventoryDialog('庫存異動紀錄',current);
    const entries=document.createElement('ul');
    const message=document.createElement('p');message.setAttribute('role','status');
    const more=document.createElement('button');more.type='button';more.className='btn';more.textContent='載入較早紀錄';more.hidden=true;
    body.append(entries,message,more);
    let cursor, pending=false;
    const labels={create:'新增',update:'修改',import:'匯入',delete:'刪除',receive:'進料',issue:'領料',count:'盤點',adjust:'調整'};
    async function load() {
      if(pending||!current()||!dialog.open)return;
      pending=true;more.disabled=true;message.textContent='讀取中…';
      try {
        const query=new URLSearchParams({id:item.id});
        if(cursor){query.set('afterTick',cursor[0]);query.set('afterId',cursor[1]);}
        const data=await request('/api/inventory/history?'+query,token);
        if(!current()||!dialog.open)return;
        for(const row of data.items){
          const li=document.createElement('li');
          li.textContent=[formatBusinessTimestamp(row.changedAt),labels[row.action]||row.action,row.before+' → '+row.after,row.reason,row.user].filter(Boolean).join('｜');
          entries.append(li);
        }
        cursor=data.nextCursor;more.hidden=!cursor;
        message.textContent=entries.children.length?'':'尚無異動紀錄；不補造舊資料。';
      } catch(error){if(current()&&dialog.open){message.textContent=error.message;more.hidden=false;}}
      finally{pending=false;more.disabled=false;}
    }
    more.addEventListener('click',()=>void load());
    void load();
  }

  $('inventoryTbody')?.addEventListener('click', event => {
    if (working) return;
    const move=event.target.closest('button[data-move-inventory]');
    const history=event.target.closest('button[data-history-inventory]');
    if(move||history){
      const id=move?.dataset.moveInventory||history?.dataset.historyInventory;
      const row=state.inventoryItems.find(item=>item.id===id);
      if(row){
        if(move)showMovement(row);
        else showHistory(row);
      }
      return;
    }
    const btn = event.target.closest('button[data-edit-inventory]');
    const item = state.inventoryItems.find(row => row.id === btn?.dataset.editInventory);
    if (!item) return;
    $('inventoryItemId').value = item.id;
    editVersion = item._updatedAt;
    $('inventoryMaterial').value = item.material || item.name || '';
    $('inventoryCategory').value = item.category || '';
    $('inventoryStock').value = item.stock ?? '';
    $('inventoryUnit').value = item.unit || '';
    if ($('inventoryConversions')) $('inventoryConversions').value = Object.entries(item.unitConversions || {}).map(([unit,factor]) => unit + '=' + factor).join('\n');
    $('inventorySafetyStock').value = item.safetyStock ?? '';
    $('inventoryNote').value = item.note || '';
  });
}
