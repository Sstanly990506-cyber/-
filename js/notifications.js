import { bindLinePush } from './line-push.js?v=20261203-code-improvements-2';
import { $, formatTs, downloadCsv, escapeHtml } from './shared.js';

import { readCustomerDirectory } from './customer-directory.js?v=20261203-code-improvements-2';

const LINE_OFFICIAL_ACCOUNT_ID = '@971smwet';
const LINE_OFFICIAL_ACCOUNT_LINK = `https://line.me/R/ti/p/${LINE_OFFICIAL_ACCOUNT_ID}`;
const noticeBusinessDay = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit' });

function eventBusinessDate(value) {
  const text = String(value || '');
  const instant = Date.parse(text);
  if (Number.isFinite(instant) && /(?:Z|[+-]\d{2}:\d{2})$/.test(text)) return noticeBusinessDay.format(instant);
  return text.slice(0, 10);
}

let lineTasks = [];
let lineTaskToken = null;
let lineTaskLoad = null;
let lineTaskAgain = false;
let lineTaskTimer = null;
let lineTaskPage = 1;
let lineTaskPages = 0;

function renderLineTaskPager() {
  const pager = $('lineTaskPager');
  if (!pager) return;
  pager.hidden = lineTaskPages <= 1;
  $('lineTaskPage').textContent = `第 ${lineTaskPage} / ${lineTaskPages} 頁`;
  $('lineTaskPrevious').disabled = lineTaskPage <= 1;
  $('lineTaskNext').disabled = lineTaskPage >= lineTaskPages;
}

function renderLineTasks() {
  const root = $('lineTaskList');
  if (!root) return;
  const filter = $('lineTaskFilter')?.value || 'pending';
  const tasks = lineTasks.filter(task => task.taskStatus === filter);
  if (!tasks.length) {
    root.innerHTML = `<p class="sub">${filter === 'pending' ? '目前沒有待處理的 LINE 查詢。' : '目前沒有已處理的 LINE 查詢。'}</p>`;
    return;
  }
  root.innerHTML = tasks.map(task => {
    const label = escapeHtml(task.message || 'LINE 客戶查詢');
    const group = escapeHtml(task.groupLabel || '');
    const count = Number(task.count || 1);
    const latest = escapeHtml(task.lastAt ? new Date(task.lastAt).toLocaleString() : '');
    const resolved = task.taskStatus === 'done' ? `<p class="sub">已處理：${escapeHtml(task.resolvedBy || '員工')}｜${escapeHtml(task.resolvedAt ? new Date(task.resolvedAt).toLocaleString() : '')}</p>` : '';
    const history = (task.history || []).map(item => `<li>${escapeHtml(item.resolvedAt ? new Date(item.resolvedAt).toLocaleString() : '')}｜${escapeHtml(item.resolvedBy || '員工')}｜${Number(item.count || 1)} 次詢問</li>`).join('');
    return `<article class="card line-task-card"><strong>${label}</strong><p class="sub">${group}｜詢問 ${count} 次｜最近 ${latest}</p>${resolved}${history ? `<details><summary>先前處理紀錄</summary><ul>${history}</ul></details>` : ''}${task.taskStatus === 'pending' ? `<button type="button" class="btn small primary" data-resolve-line-task="${escapeHtml(task.id)}">標記已處理</button>` : ''}</article>`;
  }).join('');
}

async function refreshLineTasks(state) {
  if (!$('lineTaskList') || !state.authToken) return;
  if (lineTaskLoad) { lineTaskAgain = true; return lineTaskLoad; }
  const token = state.authToken;
  const status = $('lineTaskFilter')?.value || 'pending';
  const page = lineTaskPage;
  const current = () => state.authToken === token && page === lineTaskPage
    && status === ($('lineTaskFilter')?.value || 'pending');
  lineTaskLoad = (async () => {
    try {
      const response = await fetch(`/api/line/tasks?page=${page}&status=${encodeURIComponent(status)}`, { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store' });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      if (!current()) return;
      lineTaskPages = Number(data.pages || 0);
      if (page > Math.max(1, lineTaskPages)) {
        lineTaskPage = Math.max(1, lineTaskPages);
        lineTaskAgain = true;
        return;
      }
      lineTasks = data.items || [];
      renderLineTaskPager();
      renderLineTasks();
    } catch (error) {
      if (current() && $('lineTaskList')) $('lineTaskList').textContent = `LINE 待辦載入失敗：${error.message}`;
    }
  })();
  try { await lineTaskLoad; } finally {
    lineTaskLoad = null;
    if (lineTaskAgain) { lineTaskAgain = false; scheduleLineTaskRefresh(state); }
  }
}

function scheduleLineTaskRefresh(state) {
  if (!$('lineTaskList')) return;
  if (lineTaskToken !== state.authToken) {
    lineTaskToken = state.authToken;
    lineTasks = [];
    lineTaskPage = 1;
    lineTaskPages = 0;
    $('lineTaskList').textContent = '載入中…';
    renderLineTaskPager();
  }
  clearTimeout(lineTaskTimer);
  lineTaskTimer = setTimeout(() => refreshLineTasks(state), 250);
}

function getFilteredEvents(state) {
  const events = state.systemEvents || [];
  const type = $('noticeTypeFilter')?.value || 'all';
  const from = $('noticeDateFrom')?.value || '';
  const to = $('noticeDateTo')?.value || '';
  const keyword = ($('noticeKeyword')?.value || '').trim().toLowerCase();
  return events.filter((event) => {
    if (type !== 'all' && event.level !== type) return false;
    const dateText = eventBusinessDate(event.at);
    if (from && dateText && dateText < from) return false;
    if (to && dateText && dateText > to) return false;
    if (!keyword) return true;
    return [event.message, event.user, event.level].join(' ').toLowerCase().includes(keyword);
  });
}

export function renderNotifications(state) {
  scheduleLineTaskRefresh(state);
  const events = state.systemEvents || [];
  const filtered = getFilteredEvents(state);
  const warningCount = events.filter((event) => event.level === 'warning').length;
  const infoCount = events.filter((event) => event.level === 'info').length;
  const latest = events[0]?.at ? formatTs(new Date(events[0].at).getTime()) : '尚無資料';

  if ($('noticeTotalCount')) $('noticeTotalCount').textContent = String(events.length);
  if ($('noticeWarningCount')) $('noticeWarningCount').textContent = String(warningCount);
  if ($('noticeInfoCount')) $('noticeInfoCount').textContent = String(infoCount);
  if ($('noticeLatestAt')) $('noticeLatestAt').textContent = latest;

  if ($('notificationsList')) {
    $('notificationsList').innerHTML = filtered.length
      ? filtered.slice(0, 40).map((event) => `<li class="${event.readAt ? 'notice-read' : 'notice-unread'}"><strong>[${escapeHtml(event.level || 'info')}]</strong> ${escapeHtml(event.message || '-')}｜${escapeHtml(event.user || '-')}｜${escapeHtml(event.at || '-')}${event.readAt ? `｜已讀 ${escapeHtml(event.readAt)}` : ''}</li>`).join('')
      : '<li>目前沒有通知事件。</li>';
  }

  if ($('lineWebhookUrl')) $('lineWebhookUrl').value = `${location.origin}/api/line/webhook`;
  if ($('lineOfficialAccountLink')) $('lineOfficialAccountLink').href = LINE_OFFICIAL_ACCOUNT_LINK;
}

function customerOptions(customers, selected) {
  const names = [...new Set((customers || [])
    .filter(row => row.active !== false).map((row) => String(row.name || '').trim()).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, 'zh-Hant'));
  if (selected && !names.includes(selected)) names.unshift(selected);
  return ['<option value="">請選擇客戶</option>', ...names.map((name) => `<option value="${escapeHtml(name)}"${name === selected ? ' selected' : ''}>${escapeHtml(name)}</option>`)].join('');
}

function renderLineDestinationSettings(state, destinations, customers) {
  const root = $('lineDestinationSettings');
  if (!root) return;
  if (!destinations.length) {
    root.innerHTML = '<p class="sub">目前沒有已綁定聊天室。</p>';
    return;
  }
  const canEdit = state.userRole === 'admin';
  root.innerHTML = destinations.map((destination) => {
    const mode = destination.accessMode === 'internal' ? 'internal' : 'customer';
    const customer = String(destination.customerName || '');
    const disabled = canEdit ? '' : ' disabled';
    return `<div class="card line-destination-row" data-line-version="${Number(destination.version)}" data-line-destination="${escapeHtml(destination.id || '')}">
      <div><strong>${escapeHtml(destination.label || 'LINE 聊天室')}</strong><span class="sub">${escapeHtml(destination.type || 'user')}</span></div>
      <label>權限模式<select data-line-mode${disabled}>
        <option value="customer"${mode === 'customer' ? ' selected' : ''}>客戶查詢</option>
        <option value="internal"${mode === 'internal' ? ' selected' : ''}>內部完整查詢</option>
      </select></label>
      <label>指定客戶<select data-line-customer${mode === 'internal' ? ' disabled' : ''}${disabled}>${customerOptions(customers, customer)}</select></label>
      ${canEdit ? '<button class="btn primary" type="button" data-save-line-destination>儲存權限</button>' : '<span class="sub">僅管理員可修改</span>'}
    </div>`;
  }).join('');

  root.querySelectorAll('[data-line-mode]').forEach((select) => {
    select.addEventListener('change', () => {
      const row = select.closest('[data-line-destination]');
      const customer = row?.querySelector('[data-line-customer]');
      if (customer) customer.disabled = select.value === 'internal';
    });
  });
  root.querySelectorAll('[data-save-line-destination]').forEach((button) => {
    button.addEventListener('click', async () => {
      const row = button.closest('[data-line-destination]');
      const accessMode = row?.querySelector('[data-line-mode]')?.value || 'customer';
      const customerName = row?.querySelector('[data-line-customer]')?.value || '';
      if (accessMode === 'customer' && !customerName) return alert('客戶查詢模式必須指定一家公司。');
      if (button.disabled) return;
      const label = button.textContent;
      button.disabled = true;
      button.textContent = '處理中…';
      try {
        const response = await fetch('/api/line/destinations/configure', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.authToken || ''}` },
          body: JSON.stringify({ id: row?.dataset.lineDestination || '', accessMode, customerName, expectedVersion: Number(row.dataset.lineVersion) }),
        });
        const data = await response.json().catch(() => ({}));
        if (response.status === 409) await refreshLineStatus(state);
        if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
        await refreshLineStatus(state);
      } catch (err) {
        alert(`LINE 權限儲存失敗：${err.message}`);
      } finally {
        button.disabled = false;
        button.textContent = label;
      }
    });
  });
}

export async function refreshLineStatus(state) {
  if (!$('lineConfiguredStatus')) return;
  $('lineConfiguredStatus').textContent = '檢查中...';
  const token = state.authToken;
  try {
    const response = await fetch('/api/line/status', {
      headers: { Authorization: `Bearer ${state.authToken || ''}` },
    });
    const data = await response.json().catch(() => ({}));
    if (token !== state.authToken) return;
    if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
    $('lineConfiguredStatus').textContent = data.configured ? '已設定' : '未設定';
    if ($('lineDestinationCount')) $('lineDestinationCount').textContent = String(data.destinationCount || 0);
    if (token !== state.authToken) return;
    const customers = state.userRole === 'admin' && data.destinations?.length ? await readCustomerDirectory(state) : state.customers;
    if (token !== state.authToken) return;
    renderLineDestinationSettings(state, data.destinations || [], customers);
    if ($('lineStatusDetail')) {
      if (!data.configured) {
        $('lineStatusDetail').textContent = '尚未設定 LINE_CHANNEL_SECRET / LINE_CHANNEL_ACCESS_TOKEN，請到 Vercel 環境變數設定。';
      } else if (!data.destinationCount) {
        $('lineStatusDetail').textContent = `LINE 已設定，但尚未綁定接收者。請在 LINE 傳「綁定」給官方帳號 ${LINE_OFFICIAL_ACCOUNT_ID}。`;
      } else {
        $('lineStatusDetail').textContent = `Webhook URL：${location.origin}/api/line/webhook。已綁定 ${data.destinationCount} 個接收者。`;
      }
    }
  } catch (err) {
    if (token !== state.authToken) return;
    const status = $('lineConfiguredStatus');
    if (status) status.textContent = '檢查失敗';
    if ($('lineStatusDetail')) $('lineStatusDetail').textContent = `LINE 狀態檢查失敗：${err.message}`;
  }
}

export function bindNotificationEvents(state, saveState, renderAll) {
  const selectPage = page => {
    lineTaskPage = page;
    lineTasks = [];
    $('lineTaskList').textContent = '載入中…';
    renderLineTaskPager();
    return refreshLineTasks(state);
  };
  $('lineTaskFilter')?.addEventListener('change', () => {
    lineTaskPages = 0;
    return selectPage(1);
  });
  $('lineTaskPrevious')?.addEventListener('click', () => lineTaskPage > 1 && selectPage(lineTaskPage - 1));
  $('lineTaskNext')?.addEventListener('click', () => lineTaskPage < lineTaskPages && selectPage(lineTaskPage + 1));
  $('lineTaskList')?.addEventListener('click', async event => {
    const button = event.target.closest('[data-resolve-line-task]');
    if (!button || button.disabled) return;
    const task = lineTasks.find(row => row.id === button.dataset.resolveLineTask);
    if (!task || task.taskStatus !== 'pending') return;
    button.disabled = true;
    button.textContent = '處理中…';
    try {
      const { _updatedAt, ...rest } = task;
      const response = await fetch(`/api/data/events/${encodeURIComponent(task.id)}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.authToken || ''}` },
        body: JSON.stringify({ ...rest, taskStatus: 'done', resolvedAt: new Date().toISOString(), resolvedBy: state.user || '員工', _expectedVersion: _updatedAt || 0 }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(response.status === 409 ? '提醒已更新，請確認最新內容後再處理。' : data.error || `HTTP ${response.status}`);
      await refreshLineTasks(state);
    } catch (error) {
      alert(`標記失敗：${error.message}`);
      await refreshLineTasks(state);
    } finally {
      button.disabled = false;
      button.textContent = '標記已處理';
    }
  });
  ['noticeTypeFilter', 'noticeDateFrom', 'noticeDateTo', 'noticeKeyword'].forEach((id) => {
    $(id)?.addEventListener('input', () => renderNotifications(state));
    $(id)?.addEventListener('change', () => renderNotifications(state));
  });

  $('markNoticeReadBtn')?.addEventListener('click', () => {
    const now = new Date().toLocaleString();
    getFilteredEvents(state).forEach((event) => {
      if (!event.readAt) event.readAt = now;
    });
    saveState();
    renderAll();
  });

  $('exportNoticeBtn')?.addEventListener('click', () => {
    const rows = [['時間', '等級', '訊息', '使用者', '已讀時間']];
    getFilteredEvents(state).forEach((event) => rows.push([event.at || '', event.level || 'info', event.message || '', event.user || '', event.readAt || '']));
    downloadCsv('notifications-log.csv', rows);
  });

  $('refreshLineStatusBtn')?.addEventListener('click', () => refreshLineStatus(state));
  bindLinePush($('sendLineTestBtn'), state,
    () => `三青系統 LINE 測試通知\n時間：${new Date().toLocaleString()}`,
    () => refreshLineStatus(state));
}
