import { bindLinePush } from './line-push.js?v=20261203-code-improvements-4';
import { readApiJson, writeApiJson } from './api-read.js?v=20261203-code-improvements-4';
import { createLogPages } from './log-pages.js?v=20261203-code-improvements-4';
import { createBusyAction } from './busy-action.js?v=20261203-code-improvements-4';
import { $, formatBusinessTimestamp, downloadCsv, escapeHtml } from './shared.js?v=20261203-code-improvements-4';

import { customerPicker } from './customer-directory.js?v=20261203-code-improvements-4';

const LINE_OFFICIAL_ACCOUNT_ID = '@971smwet';
const LINE_OFFICIAL_ACCOUNT_LINK = `https://line.me/R/ti/p/${LINE_OFFICIAL_ACCOUNT_ID}`;
let lineTasks = [];
let lineTaskToken = null;
let lineTaskLoad = null;
let lineTaskAgain = false;
let lineTaskTimer = null;
let lineTaskPage = 1;
let lineTaskPages = 0;
let lineTaskRenderKey = '';
let lineTaskCursors = new Map();
let lineTaskNextCursor;
const historyCursors = new WeakMap();

function setCursor(params, cursor) {
  if (!cursor) return;
  params.set('afterTick', cursor[0]);
  params.set('afterId', cursor[1]);
}

function renderLineTaskPager() {
  const pager = $('lineTaskPager');
  if (!pager) return;
  pager.hidden = lineTaskPages <= 1 && lineTaskPage <= 1 && !lineTaskNextCursor;
  $('lineTaskPage').textContent = `第 ${lineTaskPage} / ${Math.max(lineTaskPage, lineTaskPages)} 頁`;
  $('lineTaskPrevious').disabled = lineTaskPage <= 1;
  $('lineTaskNext').disabled = !lineTaskNextCursor && lineTaskPage >= lineTaskPages;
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
    const latest = escapeHtml(formatBusinessTimestamp(task.lastAt));
    const resolved = task.taskStatus === 'done' ? `<p class="sub">已處理：${escapeHtml(task.resolvedBy || '員工')}｜${escapeHtml(formatBusinessTimestamp(task.resolvedAt))}</p>` : '';
    const history = task.historyCount ? `<details data-line-task-history="${escapeHtml(task.id)}">
      <summary>先前處理紀錄（${Number(task.historyCount)}）</summary><div aria-live="polite"></div>
    </details>` : '';
    return `<article class="card line-task-card"><strong>${label}</strong><p class="sub">${group}｜詢問 ${count} 次｜最近 ${latest}</p>${resolved}${history}${task.taskStatus === 'pending' ? `<button type="button" class="btn small primary" data-resolve-line-task="${escapeHtml(task.id)}">標記已處理</button>` : ''}</article>`;
  }).join('');
}

async function loadLineTaskHistory(state, details, page) {
  const token = state.authToken;
  const target = details.querySelector('div');
  target.textContent = '載入中…';
  const current = () => token === state.authToken && details.isConnected;
  try {
    const params = new URLSearchParams({ id: details.dataset.lineTaskHistory, page });
    const cursors = historyCursors.get(details) || new Map();
    setCursor(params, cursors.get(page));
    const data = await readApiJson(`/api/line/task-history?${params}`, token);
    if (!current()) return;
    const pages = Math.max(page, Number(data.pages) || 1);
    cursors.set(page + 1, data.nextCursor);
    historyCursors.set(details, cursors);
    const rows = data.items.map(item => `<li>${escapeHtml(formatBusinessTimestamp(item.resolvedAt))}｜${escapeHtml(item.resolvedBy || '員工')}｜${Number(item.count || 1)} 次詢問</li>`).join('');
    target.innerHTML = `<ul>${rows}</ul>${pages > 1 ? `<div class="filter-row">
      <button class="btn small" type="button" data-history-page="${page - 1}" ${page <= 1 ? 'disabled' : ''}>上一頁</button>
      <span>第 ${page} / ${pages} 頁</span>
      <button class="btn small" type="button" data-history-page="${page + 1}" ${!data.nextCursor && page >= pages ? 'disabled' : ''}>下一頁</button>
    </div>` : ''}`;
    details.dataset.loaded = 'true';
  } catch (error) {
    if (!current()) return;
    target.innerHTML = `<p class="sub">${escapeHtml(error.message)}</p><button class="btn small" type="button" data-history-page="${page}">重試</button>`;
  }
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
      const params = new URLSearchParams({ page, status });
      setCursor(params, lineTaskCursors.get(page));
      const data = await readApiJson(`/api/line/tasks?${params}`, token);
      if (!current()) return;
      lineTaskPages = Number(data.pages || 0);
      if (page > 1 && !data.items.length) {
        lineTaskPage = Math.min(page - 1, Math.max(1, lineTaskPages));
        lineTaskAgain = true;
        return;
      }
      lineTaskNextCursor = data.nextCursor;
      lineTasks = data.items || [];
      renderLineTaskPager();
      const renderKey = JSON.stringify([status, page, lineTasks]);
      if (renderKey !== lineTaskRenderKey) renderLineTasks();
      lineTaskRenderKey = renderKey;
    } catch (error) {
      if (current() && $('lineTaskList')) {
        lineTaskRenderKey = '';
        $('lineTaskList').textContent = `LINE 待辦載入失敗：${error.message}`;
      }
    }
  })();
  try { await lineTaskLoad; } finally {
    lineTaskLoad = null;
    if (lineTaskAgain) { lineTaskAgain = false; scheduleLineTaskRefresh(state, true); }
  }
}

let scheduledLineTaskRevision;
function scheduleLineTaskRefresh(state, force = false) {
  if (!$('lineTaskList')) return;
  if (lineTaskToken !== state.authToken) {
    lineTaskToken = state.authToken;
    lineTasks = [];
    lineTaskRenderKey = '';
    lineTaskPage = 1;
    lineTaskPages = 0;
    lineTaskCursors = new Map();
    lineTaskNextCursor = null;
    scheduledLineTaskRevision = undefined;
    $('lineTaskList').textContent = '載入中…';
    renderLineTaskPager();
  }
  if (!force && scheduledLineTaskRevision === (state.lineTaskRevision ?? 0)) return;
  scheduledLineTaskRevision = state.lineTaskRevision ?? 0;
  clearTimeout(lineTaskTimer);
  lineTaskTimer = setTimeout(() => refreshLineTasks(state), 250);
}

function noticeFilters() {
  return { level: $('noticeTypeFilter').value, start: $('noticeDateFrom').value,
    end: $('noticeDateTo').value, keyword: $('noticeKeyword').value.trim() };
}

function drawNotices(data) {
  const summary = data?.summary;
  $('noticeTotalCount').textContent = summary?.total ?? '—';
  $('noticeWarningCount').textContent = summary?.warning ?? '—';
  $('noticeInfoCount').textContent = summary?.info ?? '—';
  $('noticeLatestAt').textContent = summary ? formatBusinessTimestamp(summary.latestAt) || '尚無資料' : '—';
  $('notificationsList').innerHTML = data?.items.length
    ? data.items.map(event => `<li class="${event.readAt ? 'notice-read' : 'notice-unread'}"><strong>[${escapeHtml(event.level || 'info')}]</strong> ${escapeHtml(event.message || '-')}｜${escapeHtml(event.user || '-')}｜${escapeHtml(formatBusinessTimestamp(event.at) || '-')}${event.readAt ? `｜已讀 ${escapeHtml(formatBusinessTimestamp(event.readAt))}` : ''}</li>`).join('')
    : (data ? '<li>目前沒有符合條件的通知事件。</li>' : '');
}

const noticePages = createLogPages('events', 'notice', noticeFilters, drawNotices);

export function renderNotifications(state) {
  scheduleLineTaskRefresh(state);
  if ($('lineWebhookUrl')) $('lineWebhookUrl').value = `${location.origin}/api/line/webhook`;
  if ($('lineOfficialAccountLink')) $('lineOfficialAccountLink').href = LINE_OFFICIAL_ACCOUNT_LINK;
  if ($('notificationsList')) return noticePages.load(state);
}

function customerOptions(customers, destination) {
  const rows = (customers || []).filter(row => row.id && row.name?.trim() && row.active !== false)
    .sort((a, b) => a.name.localeCompare(b.name, 'zh-Hant'));
  const selected = destination.customerId || '';
  const missing = destination.customerName && !rows.some(row => row.id === selected);
  return [
    `<option value="">${missing ? escapeHtml(`${destination.customerName}（請重新選擇）`) : '請選擇客戶'}</option>`,
    ...rows.map(row => `<option value="${escapeHtml(row.id)}"${row.id === selected ? ' selected' : ''}>${escapeHtml(row.name)}${row.taxId ? `｜${escapeHtml(row.taxId)}` : ''}</option>`),
  ].join('');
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
    const disabled = canEdit ? '' : ' disabled';
    return `<div class="card line-destination-row" data-line-version="${Number(destination.version)}" data-line-destination="${escapeHtml(destination.id || '')}">
      <div><strong>${escapeHtml(destination.label || 'LINE 聊天室')}</strong><span class="sub">${escapeHtml(destination.type || 'user')}</span></div>
      <label>權限模式<select data-line-mode${disabled}>
        <option value="customer"${mode === 'customer' ? ' selected' : ''}>客戶查詢</option>
        <option value="internal"${mode === 'internal' ? ' selected' : ''}>內部完整查詢</option>
      </select></label>
      <label>指定客戶<select data-line-customer${mode === 'internal' ? ' disabled' : ''}${disabled}>${customerOptions(customers, destination)}</select></label>
      ${canEdit ? '<button class="btn primary" type="button" data-save-line-destination>儲存權限</button>' : '<span class="sub">僅管理員可修改</span>'}
    </div>`;
  }).join('');

  const attachPicker = select => customerPicker(select, state, {lazy: true, activeOnly: true});
  if (canEdit) root.querySelectorAll('[data-line-customer]').forEach(attachPicker);
  root.querySelectorAll('[data-line-mode]').forEach((select) => {
    select.addEventListener('change', () => {
      const row = select.closest('[data-line-destination]');
      const customer = row?.querySelector('[data-line-customer]');
      if (customer && canEdit) { customer.disabled = select.value === 'internal'; attachPicker(customer); }
    });
  });
  root.querySelectorAll('[data-save-line-destination]').forEach((button) => {
    button.addEventListener('click', async () => {
      const row = button.closest('[data-line-destination]');
      const accessMode = row?.querySelector('[data-line-mode]')?.value || 'customer';
      const customerId = row?.querySelector('[data-line-customer]')?.value || '';
      if (accessMode === 'customer' && !customerId) return alert('客戶查詢模式必須指定一家公司。');
      if (button.disabled) return;
      const label = button.textContent;
      const token = state.authToken;
      button.disabled = true;
      button.textContent = '處理中…';
      try {
        const result = await writeApiJson('/api/line/destinations/configure', token, {
          id: row?.dataset.lineDestination || '', accessMode, customerId,
          expectedVersion: Number(row.dataset.lineVersion),
        });
        if (state.authToken === token) {
          if (result.destination?.version) row.dataset.lineVersion = String(result.destination.version);
          else await refreshLineStatus(state, true);
        }
      } catch (error) {
        if (state.authToken !== token) return;
        if (error.httpStatus === 409) await refreshLineStatus(state, true);
        alert(`LINE 權限儲存失敗：${error.message}`);
      } finally {
        button.disabled = false;
        button.textContent = label;
      }
    });
  });
}

let statusRead;
export function refreshLineStatus(state, force = false) {
  const token = state.authToken;
  if (!force && statusRead?.token === token) return statusRead.promise;
  const entry = {token};
  statusRead = entry;
  entry.promise = loadLineStatus(state, entry).finally(() => {
    if (statusRead === entry) statusRead = null;
  });
  return entry.promise;
}

async function loadLineStatus(state, entry) {
  if (!$('lineConfiguredStatus')) return;
  $('lineConfiguredStatus').textContent = '檢查中...';
  const token = state.authToken;
  try {
    const data = await readApiJson('/api/line/status', token);
    if (entry !== statusRead) return;
    if (token !== state.authToken) return;
    $('lineConfiguredStatus').textContent = data.configured ? '已設定' : '未設定';
    if ($('lineDestinationCount')) $('lineDestinationCount').textContent = String(data.destinationCount || 0);
    if (token !== state.authToken) return;
    const customers = (data.destinations || []).filter(row => row.customerId && row.customerName)
      .map(row => ({id: row.customerId, name: row.customerName}));
    const unique = [...new Map(customers.map(row => [row.id, row])).values()];
    if (token !== state.authToken) return;
    renderLineDestinationSettings(state, data.destinations || [], unique);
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
    if (entry !== statusRead) return;
    const status = $('lineConfiguredStatus');
    if (status) status.textContent = '檢查失敗';
    if ($('lineStatusDetail')) $('lineStatusDetail').textContent = `LINE 狀態檢查失敗：${err.message}`;
  }
}

export function bindNotificationEvents(state) {
  const selectPage = page => {
    lineTaskPage = page;
    lineTasks = [];
    lineTaskRenderKey = '';
    $('lineTaskList').textContent = '載入中…';
    renderLineTaskPager();
    return refreshLineTasks(state);
  };
  $('lineTaskFilter')?.addEventListener('change', () => {
    lineTaskPages = 0;
    lineTaskCursors.clear();
    lineTaskNextCursor = null;
    return selectPage(1);
  });
  $('lineTaskPrevious')?.addEventListener('click', () => lineTaskPage > 1 && selectPage(lineTaskPage - 1));
  $('lineTaskNext')?.addEventListener('click', () => {
    if (!lineTaskNextCursor && lineTaskPage >= lineTaskPages) return;
    const nextPage = lineTaskPage + 1;
    lineTaskCursors.set(nextPage, lineTaskNextCursor);
    lineTaskNextCursor = null;
    return selectPage(nextPage);
  });
  const taskList = $('lineTaskList');
  taskList?.addEventListener('toggle', event => {
    const details = event.target;
    if (details.dataset?.lineTaskHistory && details.open && !details.dataset.loaded) void loadLineTaskHistory(state, details, 1);
  }, true);
  taskList?.addEventListener('click', async event => {
    const historyButton = event.target.closest('button[data-history-page]');
    if (historyButton?.dataset.historyPage) {
      const details = historyButton.closest('[data-line-task-history]');
      if (!historyButton.disabled && details) await loadLineTaskHistory(state, details, Number(historyButton.dataset.historyPage));
      return;
    }
    const button = event.target.closest('[data-resolve-line-task]');
    if (!button || button.disabled) return;
    const task = lineTasks.find(row => row.id === button.dataset.resolveLineTask);
    if (!task || task.taskStatus !== 'pending') return;
    button.disabled = true;
    button.textContent = '處理中…';
    const token = state.authToken;
    try {
      await writeApiJson('/api/line/tasks/resolve', token, { id: task.id, expectedVersion: task._updatedAt || 0 });
      if (token === state.authToken) {
        lineTasks = lineTasks.filter(item => item !== task);
        renderLineTasks();
        void refreshLineTasks(state);
      }
    } catch (error) {
      if (token === state.authToken) {
        const message = error.httpStatus === 409 ? '提醒已更新，請確認最新內容後再處理。' : error.message;
        alert(`標記失敗：${message}`);
        await refreshLineTasks(state);
      }
    } finally {
      button.disabled = false;
      button.textContent = '標記已處理';
    }
  });
  noticePages.bind(state, ['noticeTypeFilter', 'noticeDateFrom', 'noticeDateTo', 'noticeKeyword']);
  const markRead = createBusyAction();
  $('markNoticeReadBtn')?.addEventListener('click', e => markRead({ button: e.currentTarget, task: async () => {
    const token = state.authToken;
    try {
      const unread = [...($('notificationsList')?.querySelectorAll?.('.notice-unread') || [])];
      for (const el of unread) el.classList.replace('notice-unread', 'notice-read');
      try {
        await writeApiJson('/api/logs/events/read', token, noticeFilters());
      } catch (error) {
        for (const el of unread) el.classList.replace('notice-read', 'notice-unread');
        throw error;
      }
      if (token === state.authToken) void noticePages.load(state, true);
    } catch (error) {
      if (token === state.authToken) alert('標記通知失敗：' + error.message);
    }
  }}));
  const exportNotices = createBusyAction();
  $('exportNoticeBtn')?.addEventListener('click', e => exportNotices({ button: e.currentTarget, task: async () => {
    const token = state.authToken;
    try {
      const events = await noticePages.exportRows(state);
      if (state.authToken !== token) return;
      const rows = events.map(event => [event.at ?? '', event.level || 'info', event.message ?? '', event.user ?? '', event.readAt ?? '']);
      downloadCsv('notifications-log.csv', [['時間', '等級', '訊息', '使用者', '已讀時間'], ...rows]);
    } catch (error) {
      if (token === state.authToken) alert('通知匯出失敗：' + error.message);
    }
  }}));

  const refreshStatus = createBusyAction();
  const refreshButton = $('refreshLineStatusBtn');
  refreshButton?.addEventListener('click', () => refreshStatus({
    button: refreshButton, task: () => refreshLineStatus(state),
  }));
  bindLinePush($('sendLineTestBtn'), state,
    () => `三青系統 LINE 測試通知\n時間：${formatBusinessTimestamp(Date.now())}`,
    () => refreshLineStatus(state));
}
