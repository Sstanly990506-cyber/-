import { $, downloadCsv, formatBusinessTimestamp, escapeHtml } from './shared.js?v=20261203-code-improvements-4';

import { createLogPages } from './log-pages.js?v=20261203-code-improvements-4';
import { createBusyAction } from './busy-action.js?v=20261203-code-improvements-4';
import { readApiJson, writeApiJson } from './api-read.js?v=20261203-code-improvements-4';

export function parseAuditCsv(text) {
  const rows = [];
  let row = [], cell = '', quoted = false;
  const source = String(text).replace(/^\uFEFF/, '');
  for (let i = 0; i < source.length; i += 1) {
    const char = source[i];
    if (char === '"') {
      if (quoted && source[i + 1] === '"') { cell += '"'; i += 1; }
      else quoted = !quoted;
    } else if (!quoted && char === ',') {
      row.push(cell); cell = '';
    } else if (!quoted && (char === '\n' || char === '\r')) {
      if (char === '\r' && source[i + 1] === '\n') i += 1;
      row.push(cell); rows.push(row); row = []; cell = '';
    } else cell += char;
  }
  if (quoted) throw new Error('CSV 引號未閉合，請確認匯入檔案。');
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows.filter((cells) => cells.some((value) => value !== ''));
}

const columns = ['orderNumber', 'field', 'before', 'after', 'changedAt', 'user', 'device'];
const header = ['工單', '欄位', '修改前', '修改後', '時間', '使用者', '裝置/IP'];

function filters() {
  return { start: $('auditStart').value, end: $('auditEnd').value, field: $('auditFieldFilter').value,
    user: $('auditUserFilter').value.trim(), keyword: $('auditKeyword').value.trim(),
    anomaly: $('auditAnomalyOnly').value === 'only' ? '1' : '' };
}

function draw(data) {
  const body = $('auditTbody');
  body.replaceChildren();
  const select = $('auditFieldFilter');
  const current = select.value;
  const fields = data?.fields || [];
  select.innerHTML = '<option value="">全部欄位</option>' + fields.map(field => '<option value="' + escapeHtml(field) + '">' + escapeHtml(field) + '</option>').join('');
  select.value = fields.includes(current) ? current : '';

  for (const row of data?.items || []) {
    const tr = document.createElement('tr');
    for (const column of columns) {
      const td = document.createElement('td');
      td.textContent = column === 'changedAt' ? formatBusinessTimestamp(row[column]) : row[column] ?? '';
      tr.append(td);
    }
    body.append(tr);
  }
  const trend = data?.trend || [];
  const maximum = Math.max(1, ...trend.map(([, count]) => count));
  $('auditTrendBars').innerHTML = trend.length ? trend.map(([date, count]) =>
    '<div class="chart-bar-row"><span>' + escapeHtml(date) + '</span><div class="chart-bar-track"><div class="chart-bar-fill" style="width:' +
    Math.round(100 * count / maximum) + '%"></div></div><strong>' + count + '</strong></div>').join('') : '<p class="sub">目前沒有稽核紀錄。</p>';
  const anomalies = data?.anomalies || [];
  $('auditAnomalyList').innerHTML = anomalies.length ? anomalies.map(row => '<li>' + escapeHtml(formatBusinessTimestamp(row.changedAt)) +
    '｜' + escapeHtml(row.orderNumber) + '｜' + escapeHtml(row.field) + '：' + escapeHtml(row.before) + ' → ' + escapeHtml(row.after) + '</li>').join('')
    : '<li>目前沒有異常紀錄。</li>';
}

const pages = createLogPages('audits', 'audit', filters, draw);
export function renderAudits(state) {
  if ($('auditTbody')) return pages.load(state);
}

export function bindAuditEvents(state) {
  pages.bind(state, ['auditStart', 'auditEnd', 'auditKeyword', 'auditFieldFilter', 'auditUserFilter', 'auditAnomalyOnly']);
  $('applyAuditFilterBtn')?.addEventListener('click', () => pages.reset(state));
  const exportAction = createBusyAction();
  $('exportAuditBtn')?.addEventListener('click', e => exportAction({ button: e.currentTarget, task: async () => {
    const token = state.authToken;
    try {
      const records = await pages.exportRows(state);
      if (token === state.authToken) downloadCsv('audit-log.csv', [header, ...records.map(record => columns.map(key => record[key] ?? ''))]);
    } catch (error) {
      if (token === state.authToken) alert('稽核匯出失敗：' + error.message);
    }
  }}));

  const input = $('auditImportFile');
  input?.addEventListener('change', async () => {
    const file = input.files?.[0];
    if (!file || input.disabled) return;
    input.disabled = true;
    const token = state.authToken;
    try {
      const [titles, ...rows] = parseAuditCsv(await file.text());
      if (token !== state.authToken) return;
      if (!titles || titles.length !== columns.length || !rows.length) throw new Error('請使用含七個欄位標題及資料的稽核 CSV。');
      const result = await writeApiJson('/api/logs/audits/import', token, { rows }, { timeout: 60000 });
      if (token !== state.authToken) return;
      void pages.reset(state);
      if (token === state.authToken) alert('稽核匯入完成，共 ' + rows.length + ' 筆，新增 ' + result.imported + ' 筆，先前已匯入 ' + result.existing + ' 筆。');
    } catch (error) {
      if (token === state.authToken) alert('稽核匯入未確認：' + error.message + '。可重新選取同一份檔案核對。');
    } finally {
      input.value = '';
      input.disabled = false;
    }
  });
  if (input) input.disabled = state.userRole !== 'admin';
  const anchor = $('exportAuditBtn');
  if (anchor && ['admin','audit'].includes(state.userRole) && !$('exportSecurityAuditBtn')) {
    const button=document.createElement('button');
    button.id='exportSecurityAuditBtn';
    button.className=anchor.className;
    button.type='button';
    button.textContent='伺服器稽核（最近 100 筆）';
    anchor.after(button);
    button.addEventListener('click', async () => {
      const token=state.authToken;
      try {
        const data=await readApiJson('/api/logs/security-audit',token);
        if (token!==state.authToken) return;
        downloadCsv('security-audit.csv', [['時間','操作帳號 ID','角色','操作','資料類別','資料識別','修改前','修改後','結果'],
          ...data.items.map(row=>[new Date(row.changedAt).toISOString(),row.actorId,row.actorRole,row.operation,row.entity,row.recordRef||'',JSON.stringify(row.before??null),JSON.stringify(row.after??null),row.outcome||''])]);
      } catch(error) { if(token===state.authToken) alert('伺服器稽核讀取失敗：'+error.message); }
    });
  }
}
