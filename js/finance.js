import { subtractMoney, sumMoney } from './money.js?v=20261203-code-improvements-4';
import { readApiJson, writeApiJson } from './api-read.js?v=20261203-code-improvements-4';
import { createBusyAction } from './busy-action.js';
import { bindLinePush } from './line-push.js?v=20261203-code-improvements-4';
import { $, COMPANY_INFO, money, downloadCsv, getTodayText, businessDateText, formatBusinessTimestamp, escapeHtml } from './shared.js?v=20261203-code-improvements-4';
import { isRecordDirty, loadFinanceOverview, saveRecordConfirmed } from './store.js?v=20261203-code-improvements-4';
import { toTaiInch } from './pricing.js?v=20261203-code-improvements-4';
import { customerPicker } from './customer-directory.js?v=20261203-code-improvements-4';
import { buildMonthlyStatement, statementTableHtml, statementPrintHtml } from './monthly-statement.js?v=20261203-code-improvements-4';

export function reportState(state) {
  if (!state.financeRecords) return state;
  const full = { ...state, financeRecords: null };
  for (const entity of ['orders', 'customers', 'receivables', 'payables', 'audits']) {
    if (['receivables', 'payables'].includes(entity)) continue;
    const rows = new Map((state.financeRecords[entity] || []).map(row => [row.id, row]));
    for (const row of state[entity] || []) {
      const saved = rows.get(row.id);
      const knownVersion = saved?._updatedAt ?? state.financeSnapshotCursor ?? 0;
      if (isRecordDirty(entity, row) || Number(row._updatedAt || 0) > Number(knownVersion)) rows.set(row.id, row);
    }
    full[entity] = [...rows.values()];
  }
  return full;
}


let monthlyPreview = null;
let monthlyToken = null;
let monthlyGeneration = 0;
let monthlyRevision;
let monthlyReviewRequired = false;

function clearMonthlyPreview(message) {
  monthlyGeneration++;
  monthlyPreview = null;
  monthlyReviewRequired = false;
  $('monthlyPreview')?.replaceChildren();
  for (const id of ['monthlyCustomerDetails', 'monthlyWarnings']) {
    if ($(id)) $(id).textContent = '';
  }
  if ($('monthlySummary')) $('monthlySummary').textContent = message;
}

function renderMonthlyCustomerOptions(state) {
  if (monthlyToken !== state.authToken) {
    for (const id of ['monthlyCustomer', 'statementCustomer']) {
      customerPicker($(id), null);
    }
    monthlyToken = state.authToken;
    clearMonthlyPreview('請選擇客戶與月份，再產生預覽。');
  } else if (monthlyPreview && !monthlyReviewRequired && monthlyRevision !== state.financeInvoiceRevision) {
    // A late sync must not replace the specific output-review warning.
    $('monthlySummary').textContent = '工單或客戶資料有更新，請重新預覽。輸出前也會核對最新資料。';
  }
  if (['billing', 'workspace'].includes(state.financeScreen) && Date.now() < state.financeUntil) {
    customerPicker($('monthlyCustomer'), state);
    customerPicker($('statementCustomer'), state);
  }
  if ($('monthlyMonth') && !$('monthlyMonth').value) $('monthlyMonth').value = currentMonthText();
}

function displayMonthlyStatement(report) {
  monthlyPreview = report;
  monthlyReviewRequired = false;
  $('monthlySummary').textContent = `${report.customer.name}｜${report.month}｜${report.rows.length} 筆｜總合 ${money(report.subtotal)}｜稅額 ${money(report.tax)}｜應付 ${money(report.total)}`;
  $('monthlyPreview').innerHTML = statementTableHtml(report);
  $('monthlyCustomerDetails').textContent = `電話：${report.customer.phone || '-'}｜傳真：${report.customer.fax || '-'}｜統編：${report.customer.taxId || '-'}｜地址：${report.customer.address || '-'}`;
  $('monthlyWarnings').textContent = report.warnings.length ? `請先確認：${report.warnings.join('；')}` : '';
}

async function refreshMonthlyStatement(state, action) {
  const token = state.authToken;
  const options = { customerId: $('monthlyCustomer').value, month: $('monthlyMonth').value,
    taxRate: $('monthlyTaxRate').value, includePending: $('monthlyIncludePending').checked };
  const previous = monthlyPreview;
  if (!options.customerId) return clearMonthlyPreview('請先選擇客戶。');
  if (action !== 'preview' && (!previous?.rows.length || monthlyToken !== token)) {
    return alert('請先產生有明細的月帳單預覽。');
  }
  const printWindow = action === 'print' ? window.open('', '_blank', 'width=980,height=760') : null;
  if (action === 'print' && !printWindow) return alert('請允許瀏覽器開啟彈出視窗。');
  const generation = ++monthlyGeneration;
  const revision = state.financeInvoiceRevision;
  const current = () => token === state.authToken && generation === monthlyGeneration && Date.now() < state.financeUntil;
  $('monthlySummary').textContent = '正在核對客戶與本月工單…';
  let printed = false;
  try {
    const params = new URLSearchParams({ customerId: options.customerId, month: options.month, includePending: options.includePending ? '1' : '0' });
    const data = await readApiJson(`/api/finance/statement-orders?${params}`, token);
    if (!current()) return;
    const report = buildMonthlyStatement({ customers: [data.customer], orders: data.items }, options);
    displayMonthlyStatement(report);
    monthlyRevision = revision;
    if (action === 'preview') return;
    if (revision !== state.financeInvoiceRevision || JSON.stringify(previous) !== JSON.stringify(report)) {
      monthlyReviewRequired = true;
      $('monthlySummary').textContent += '｜資料已更新，請核對最新預覽後再輸出。';
      return;
    }
    if (report.warnings.length && !window.confirm('部分工單缺少品名、單價或金額，確定仍要輸出帳單嗎？')) return;
    outputMonthlyStatement(state, report, printWindow);
    printed = Boolean(printWindow);
  } catch (error) {
    if (current()) clearMonthlyPreview(`無法核對月帳單，請重新產生預覽。${error.message}`);
  } finally {
    if (printWindow && !printed) printWindow.close();
  }
}

function outputMonthlyStatement(state, report, win) {
  if (!win) return downloadCsv(`月帳單-${report.customer.name}-${report.month}.csv`, [
    ['客戶名稱', report.customer.name], ['計費期間', report.month], ['電話', report.customer.phone || ''], ['傳真', report.customer.fax || ''], ['地址', report.customer.address || ''], ['統一編號', report.customer.taxId || ''], [],
    ['日期', '工單單號', '品名', '加工', '天', '地', '尺寸單位', '數量', '數量說明', '單價', '計價單位', '估價', '送貨地點', '送貨地址'],
    ...report.rows.map(row => [row.date, row.orderNumber, row.itemName, row.processing, row.length, row.width, row.sizeUnit, row.quantity, row.quantityNote, row.unitPrice ?? '', row.priceUnit, row.amount, row.destination, row.address]),
    [], ['工作筆數', report.rows.length], ['總合', report.subtotal], ['稅率%', report.taxRate], ['稅額', report.tax], ['應付金額', report.total],
  ]);
  win.document.write(statementPrintHtml(report, { name: state.settings.companyName || COMPANY_INFO.name, address: state.settings.companyAddress ?? COMPANY_INFO.address, phone: $('monthlyCompanyPhone').value, fax: $('monthlyCompanyFax').value }));
  win.document.close();
}

const selectedInvoiceOrderIds = new Set();
const detailScreens = new Set(['concerns']);
let refreshFinanceReports = () => {};
let financeConcerns;
let financeScreenLoad;
let financeScreenError;

function financeOverviewKey(state) {
  return JSON.stringify([state.reportRange.start, state.reportRange.end, state.financeRevision, getTodayText(),
    state.settings.receivableOverdueDays, state.settings.payableWarningDays]);
}

function queueFinanceScreenLoad(state, details) {
  const token = state.authToken;
  const kind = details ? 'details' : 'overview';
  const key = financeOverviewKey(state);
  const sameRequest = entry => entry?.token === token && entry.kind === kind && entry.key === key;
  const message = details ? '正在讀取財務明細…' : '正在讀取財務摘要…';
  if (sameRequest(financeScreenLoad)) {
    setFinanceLoadStatus(message);
    return;
  }
  if (sameRequest(financeScreenError)) {
    setFinanceLoadStatus(financeScreenError.message, true);
    return;
  }
  const entry = { token, kind, key };
  financeScreenLoad = entry;
  setFinanceLoadStatus(message);
  const current = () => financeScreenLoad === entry && state.authToken === token && Date.now() < state.financeUntil;
  const { start, end } = state.reportRange;
  const params = new URLSearchParams({ start, end });
  const request = details ? readApiJson(`/api/finance/concerns?${params}`, token) : loadFinanceOverview(start, end);
  void request.then(summary => {
    if (!current()) return;
    financeScreenLoad = null;
    if (details) financeConcerns = { key, token, data: summary };
    else if (summary) state.financeOverview = { key, summary };
    renderFinance(state);
  }).catch(error => {
    if (!current()) return;
    financeScreenLoad = null;
    financeScreenError = { ...entry, message: `財務資料載入失敗。\n${error.message}` };
    renderFinance(state);
  });
}

function setFinanceLoadStatus(message = '', failed = false) {
  const area = $('financeLoadStatus');
  if (!area) return;
  area.classList.toggle('hidden', !message);
  area.querySelector('[role=status]').textContent = message;
  $('retryFinanceData')?.classList.toggle('hidden', !failed);
}

function renderFinanceKpis(summary = {}) {
  for (const [id, key] of Object.entries({
    kpiReceivable: 'receivable', kpiPayable: 'payable', kpiIncome: 'income',
    kpiExpense: 'expense', kpiNet: 'net', financeConcernCount: 'concerns',
  })) {
    const element = $(id);
    if (element) element.textContent = summary[key] == null ? '—' : money(summary[key]);
  }
  let warning = $('financeDuplicateWarning');
  const parent = $('kpiReceivable')?.closest('.kpi-grid');
  if (!warning && parent) {
    warning = document.createElement('p');
    warning.id = 'financeDuplicateWarning';
    warning.setAttribute('role', 'status');
    parent.after(warning);
  }
  if (warning) warning.textContent = summary.duplicateReceivables
    ? `有 ${summary.duplicateReceivables} 筆應收資料的工單關聯待核對，已暫不計入金額。請到「疑慮待辦」核對。` : '';
}

// escapeHtml(value) is imported from shared.js so finance output uses one sanitizer.

function inRange(state, dateText) {
  const { start, end } = state.reportRange;
  const date = businessDateText(dateText);
  if (!date) return true;
  if (start && date < start) return false;
  if (end && date > end) return false;
  return true;
}

export function getInvoiceEligibleOrders(state) {
  state = reportState(state);
  return state.orders.filter((o) => ['已完成', '已送出'].includes(o.status));
}

function getSelectedInvoiceOrders(state) {
  state = reportState(state);
  const idSet = new Set(getInvoiceEligibleOrders(state).map((o) => o.id));
  [...selectedInvoiceOrderIds].forEach((id) => {
    if (!idSet.has(id)) selectedInvoiceOrderIds.delete(id);
  });
  return state.orders.filter((o) => selectedInvoiceOrderIds.has(o.id));
}

function getInvoiceMeta() {
  return {
    date: $('invoiceDate')?.value || getTodayText(),
    number: $('invoiceNumber')?.value.trim() || '',
    buyerName: $('invoiceBuyerName')?.value.trim() || '',
    buyerTaxId: $('invoiceBuyerTaxId')?.value.trim() || '',
    buyerAddress: $('invoiceBuyerAddress')?.value.trim() || '',
    note: $('invoiceNote')?.value.trim() || '',
  };
}


const entryLabels = { recvCustomer: '客戶', recvAmount: '應收金額', recvReceived: '已收金額', recvDate: '日期' };

function renderEntrySuggestion({ order, receivable, suggestions = [] }, editedFields) {
  const hint = $('financeSmartHint');
  if (!hint) return;
  $('receivableOrderOptions')?.replaceChildren(...suggestions.map(number => new Option(number, number)));
  hint.textContent = receivable ? '已帶入既有應收資料，請核對已收金額後儲存。' : order ? `已找到工單 ${order.orderNumber}，可自動帶入應收款資料。`
    : suggestions.length ? '請選擇完整且唯一的工單編號。' : '';
  const fields = {
    recvCustomer: receivable?.customer ?? (order ? invoiceBuyer(order) : ''),
    recvAmount: receivable?.amount ?? (order ? Number(order.totalPrice || 0) : ''),
    recvReceived: String(receivable?.received ?? 0),
    recvDate: receivable?.date || (order ? order.orderDate || getTodayText() : ''),
  };
  for (const [id, value] of Object.entries(fields)) {
    if (!editedFields.has(id) && $(id)) $(id).value = value;
  }
  return fields;
}

function readEntry(number, token, signal) {
  const params = new URLSearchParams({ number });
  return readApiJson(`/api/finance/entry?${params}`, token, { signal });
}

function invoiceBuyer(order) {
  return (order.billingCustomer || order.upstream || '').trim();
}

function invoiceBuyerLookup(customers) {
  const byId = new Map();
  const byName = new Map();
  for (const customer of customers) {
    const name = String(customer.name || '').trim();
    byId.set(customer.id, customer);
    byName.set(name, byName.has(name) ? null : customer);
  }
  return order => {
    const name = invoiceBuyer(order);
    const id = order.billingCustomerId;
    const customer = id ? byId.get(id) : byName.get(name);
    const ambiguous = !id && !!name && customer === null;
    const customerId = id || customer?.id;
    return { name: customer?.name?.trim() || name, customer, ambiguous,
      key: customerId ? `id:${customerId}` : name && !ambiguous ? `name:${name}` : '' };
  };
}

function applyInvoiceBuyerBySelection(state) {
  state = reportState(state);
  const selected = getSelectedInvoiceOrders(state);
  const primary = selected[0];
  const { customer, name = '', key = '' } = primary ? invoiceBuyerLookup(state.customers)(primary) : {};
  const buyer = $('invoiceBuyerName');
  if (key && buyer.dataset.selectedBuyer === key) return;
  buyer.value = name;
  buyer.dataset.selectedBuyer = key;
  $('invoiceBuyerTaxId').value = customer?.taxId || '';
  $('invoiceBuyerAddress').value = customer?.address || '';
}

function renderInvoiceMeta(meta) {
  return `<div class="meta">
    <div>發票日期：${escapeHtml(meta.date || '-')}</div>
    <div>發票號碼：${escapeHtml(meta.number || '-')}</div>
    <div>買方名稱：${escapeHtml(meta.buyerName || '-')}</div>
    <div>買方統編：${escapeHtml(meta.buyerTaxId || '-')}</div>
    <div style="grid-column:1 / -1;">買方地址：${escapeHtml(meta.buyerAddress || '-')}</div>
    <div style="grid-column:1 / -1;">備註：${escapeHtml(meta.note || '-')}</div>
  </div>`;
}

function renderInvoicePicker(state) {
  const wrap = $('invoiceOrdersList');
  const summary = $('invoiceSelectSummary');
  if (!wrap || !summary) return;
  state = reportState(state);
  wrap.innerHTML = '';

  const orders = getInvoiceEligibleOrders(state).filter(order => !state.visibleInvoiceIds || state.visibleInvoiceIds.has(order.id));
  if (!orders.length) {
    wrap.innerHTML = '<p class="sub">目前沒有可開發票的工單。</p>';
    summary.textContent = '已選 0 筆，總價 0 元';
    return;
  }

  const lookup = invoiceBuyerLookup(state.customers);
  const primary = getSelectedInvoiceOrders(state)[0];
  const selectedBuyer = primary && lookup(primary).key;
  orders.forEach((order) => {
    const { key, ambiguous } = lookup(order);
    const checked = selectedInvoiceOrderIds.has(order.id);
    const row = document.createElement('label');
    row.className = 'invoice-order-item';
    row.innerHTML = `
      <input type="checkbox" data-invoice-order-id="${escapeHtml(order.id)}" ${!checked && (!key || (selectedBuyer && key !== selectedBuyer)) ? 'disabled' : ''} ${checked ? 'checked' : ''} />
      <strong>${escapeHtml(order.orderNumber || '未命名工單')}</strong>
      <span>${escapeHtml(invoiceBuyer(order) || '-')}${ambiguous ? '（請先確認工單客戶）' : ''}</span>
      <span>${escapeHtml(order.orderDate || '-')}</span>
      <span>NT$ ${money(order.totalPrice || 0)}</span>`;
    wrap.append(row);
  });

  const selected = getSelectedInvoiceOrders(state);
  const total = sumMoney(selected, row => row.totalPrice);
  summary.textContent = `已選 ${selected.length} 筆，總價 ${money(total)} 元`;
}

function openInvoiceWindow(state) {
  state = reportState(state);
  const selected = getSelectedInvoiceOrders(state);
  if (!selected.length) {
    alert('請先選擇要開發票的工單。');
    return;
  }
  const meta = getInvoiceMeta();
  const lookup = invoiceBuyerLookup(state.customers);
  const { key, name } = lookup(selected[0]);
  if (!meta.buyerName || !key || meta.buyerName !== name || selected.some(order => lookup(order).key !== key)) {
    return alert('請確認買方名稱與每張工單的客戶一致，再匯出發票。');
  }
  const total = sumMoney(selected, row => row.totalPrice);
  const rows = selected
    .map((o, i) => `<tr><td>${i + 1}</td><td>${escapeHtml(o.orderNumber || '-')}</td><td>${escapeHtml(invoiceBuyer(o) || '-')}</td><td>${escapeHtml(o.orderDate || '-')}</td><td style="text-align:right;">${money(o.totalPrice || 0)}</td></tr>`)
    .join('');

  const html = `<!doctype html><html lang="zh-Hant"><head><meta charset="UTF-8" /><title>發票預覽</title>
  <style>body{font-family:"Noto Sans TC",sans-serif;padding:16px}.copy{border:2px solid #555;padding:12px;margin-bottom:12px}table{width:100%;border-collapse:collapse}th,td{border:1px solid #777;padding:6px}.meta{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-bottom:8px}.sum{font-weight:700;text-align:right}</style></head><body>
  <div class="copy"><h2>${escapeHtml(COMPANY_INFO.name)} 發票</h2><p>${escapeHtml(COMPANY_INFO.address)}</p>${renderInvoiceMeta(meta)}<table><thead><tr><th>#</th><th>工單</th><th>客人</th><th>日期</th><th>金額</th></tr></thead><tbody>${rows}</tbody></table><div class="sum">總計：NT$ ${money(total)}</div></div>
  <script>window.print();</script></body></html>`;

  const win = window.open('', '_blank', 'width=980,height=760');
  if (!win) return alert('請允許瀏覽器開啟彈出視窗。');
  win.document.write(html);
  win.document.close();
}

export function getReportBData(state) {
  state = reportState(state);
  return state.orders.filter((o) => inRange(state, o.orderDate)).map((o) => {
    const revenue = Number(o.totalPrice || 0);
    const value = o.actualCost;
    const cost = value == null || value === '' || !Number.isFinite(Number(value)) || Number(value) < 0 ? null : Number(value);
    return { orderNumber: o.orderNumber, customer: invoiceBuyer(o), revenue, cost, gross: cost == null ? null : subtractMoney(revenue, cost) };
  });
}

function currentMonthText() {
  return getTodayText().slice(0, 7);
}

function renderMonthClose(data) {
  if ($('financeMonthSummary')) {
    $('financeMonthSummary').textContent = `${data.month} 月結：已收 ${money(data.receivedTotal)}，已付 ${money(data.paidTotal)}，現金淨額 ${money(data.cashNet)}，未收 ${money(data.receivableUnpaid)}，未付 ${money(data.payableUnpaid)}，溢收 ${money(data.receivedExcess)}，溢付 ${money(data.paidExcess)}${data.duplicateReceivables ? `。${data.duplicateReceivables} 筆重複關聯應收待核對，暫未計入。` : ''}`;
  }
  if ($('financeMonthCloseTbody')) {
    $('financeMonthCloseTbody').innerHTML = `
      <tr>
        <td>${escapeHtml(data.month)}</td>
        <td>${money(data.receivableTotal)}</td>
        <td>${money(data.receivedTotal)}</td>
        <td>${money(data.payableTotal)}</td>
        <td>${money(data.paidTotal)}</td>
        <td>${money(data.cashNet)}</td>
      </tr>`;
  }
  return data;
}

function exportMonthClose(data, receivables, payables) {
  if (data.duplicateReceivables) return alert('本月有重複關聯的應收紀錄，請先在疑慮待辦核對，再匯出月結。');
  const rows = [
    ['月份', '應收', '已收', '未收', '應付', '已付', '未付', '現金淨額', '溢收', '溢付'],
    [data.month, data.receivableTotal, data.receivedTotal, data.receivableUnpaid, data.payableTotal, data.paidTotal, data.payableUnpaid, data.cashNet, data.receivedExcess, data.paidExcess],
    [],
    ['應收客戶', '工單', '日期', '應收', '已收', '未收'],
    ...receivables.filter((r) => r.remain > 0).map((r) => [r.customer, r.orderNumber, r.date, r.amount, r.received, r.remain]),
    [],
    ['應付廠商', '項目', '日期', '應付', '已付', '未付'],
    ...payables.filter((p) => p.unpaid > 0).map((p) => [p.vendor, p.item, p.date, p.amount, p.paid, p.unpaid]),
  ];
  downloadCsv(`month-close-${data.month}.csv`, rows);
}

function exportCustomerStatement(statement) {
  if (!statement.customer) return alert('請先選擇對帳客戶。');
  if (!statement.rows.length) return alert('這個月份沒有符合條件的對帳資料。');
  const totals = {
    amount: sumMoney(statement.rows, row => row.amount),
    received: sumMoney(statement.rows, row => row.received),
    remain: sumMoney(statement.rows, row => row.remain),
  };
  downloadCsv(`statement-${statement.customer}-${statement.month}.csv`, [
    ['客人', statement.customer],
    ['月份', statement.month],
    ['應收總額', totals.amount],
    ['已收總額', totals.received],
    ['未收總額', totals.remain],
    [],
    ['日期', '工單', '應收', '已收', '未收'],
    ...statement.rows.map((r) => [r.date, r.orderNumber, r.amount, r.received, r.remain]),
  ]);
}

function printCustomerStatement(statement, win) {
  if (!statement.rows.length) {
    win.close();
    return alert('這個月份沒有符合條件的對帳資料。');
  }
  const totals = {
    amount: sumMoney(statement.rows, row => row.amount),
    received: sumMoney(statement.rows, row => row.received),
    remain: sumMoney(statement.rows, row => row.remain),
  };
  const rows = statement.rows.map((r) => `<tr><td>${escapeHtml(r.date || '-')}</td><td>${escapeHtml(r.orderNumber || '-')}</td><td>${money(r.amount)}</td><td>${money(r.received)}</td><td>${money(r.remain)}</td></tr>`).join('');
  const html = `<!doctype html><html lang="zh-Hant"><head><meta charset="UTF-8" /><title>客戶對帳單</title>
  <style>body{font-family:"Noto Sans TC",sans-serif;padding:18px;color:#111}table{width:100%;border-collapse:collapse;margin-top:12px}th,td{border:1px solid #777;padding:7px;text-align:left}.sum{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:12px;font-weight:700}</style></head><body>
  <h2>${escapeHtml(COMPANY_INFO.name)} 客戶對帳單</h2>
  <p>客人：${escapeHtml(statement.customer)}　月份：${escapeHtml(statement.month)}</p>
  <div class="sum"><span>應收：${money(totals.amount)}</span><span>已收：${money(totals.received)}</span><span>未收：${money(totals.remain)}</span></div>
  <table><thead><tr><th>日期</th><th>工單</th><th>應收</th><th>已收</th><th>未收</th></tr></thead><tbody>${rows}</tbody></table>
  <script>window.print();</script></body></html>`;
  win.document.write(html);
  win.document.close();
}

function renderFinanceInsights(data) {
  $('financeRecvSummary').textContent = `${money(data.received)} / ${money(data.remaining)}`;

  const recent = data.audits;
  const recentWrap = $('financeRecentChanges');
  recentWrap.innerHTML = recent.length
    ? recent.map((a) => `<li>${escapeHtml(a.changedAt || '-')}｜${escapeHtml(a.orderNumber || '-')}｜${escapeHtml(a.field || '-')}：${escapeHtml(a.before)} → ${escapeHtml(a.after)}</li>`).join('')
    : '<li>目前沒有修改紀錄。</li>';

  const overdue = $('financeOverdueList');
  if (overdue) overdue.innerHTML = data.overdue?.length
    ? data.overdue.map(r => `<li>${escapeHtml(r.customer)}｜${escapeHtml(r.orderNumber)}｜未收 ${money(r.remain)}</li>`).join('')
    : '<li>目前沒有逾期應收款。</li>';
  const dueSoon = data.dueSoon;
  $('financeDueSoonCount').textContent = String(data.dueCount);
  const dueWrap = $('financeDueSoonList');
  dueWrap.innerHTML = dueSoon.length
    ? dueSoon.map((r) => `<li>${escapeHtml(r.date)}｜${escapeHtml(r.customer)}｜${escapeHtml(r.orderNumber)}｜未收 ${money(r.remain)}</li>`).join('')
    : '<li>7 天內沒有到期帳款。</li>';
}

function renderFinanceChartAndAnalysis(data) {
  const wrap = $('financeChartBars');
  const analysis = $('financeAnalysisList');
  if (!wrap || !analysis) return;
  const recent = [...data.cashflow].reverse();
  const maxNet = Math.max(1, ...recent.map((row) => Math.abs(Number(row.net || 0))));
  wrap.innerHTML = recent.length
    ? recent.map((row) => {
      const net = Number(row.net || 0);
      const width = Math.round((Math.abs(net) / maxNet) * 100);
      return `<div class="chart-bar-row"><span>${escapeHtml(row.month)}</span><div class="chart-bar-track"><div class="chart-bar-fill ${net < 0 ? 'neg' : ''}" style="width:${width}%"></div></div><strong>${money(net)}</strong></div>`;
    }).join('')
    : '<p class="sub">目前沒有現金流資料。</p>';

  const collectionRate = data.amount > 0 ? (data.received / data.amount) * 100 : 0;
  const avgNet = recent.length ? sumMoney(recent, row => row.net) / recent.length : 0;
  $('financeCollectionRate').textContent = `${collectionRate.toFixed(1)}%`;
  $('financeAvgNet6m').textContent = money(Math.round(avgNet));

  const insights = [];
  if (avgNet < 0) insights.push('近 6 個月平均淨額為負，建議檢查成本與應付款。');
  if (collectionRate < 70) insights.push(`收款率 ${collectionRate.toFixed(1)}% 偏低，建議優先追蹤未收款。`);
  const topOverdue = data.receivables.slice(0, 3);
  if (topOverdue.length) insights.push(`未收金額最高 3 筆：${topOverdue.map((r) => `${r.customer}/${money(r.remain)}`).join('、')}`);
  analysis.innerHTML = (insights.length ? insights : ['目前財務狀況正常，請持續追蹤收付款。']).map((line) => `<li>${escapeHtml(line)}</li>`).join('');
}


function renderFinanceQuickActions(data) {
  const receivableWrap = $('financeReceivableActions');
  const payableWrap = $('financePayableActions');
  if (receivableWrap) {
    const choices = new Map();
    for (const select of receivableWrap.querySelectorAll('select[data-receipt-id]')) {
      const option = select.selectedOptions[0];
      if (option?.value) choices.set(select.dataset.receiptId, {
        receiptVersion: select.dataset.version, orderId: option.value, orderVersion: option.dataset.version,
      });
    }
    const rows = [...(data.reviewReceivables || []), ...data.receivables];
    receivableWrap.innerHTML = rows.length ? rows.map((r) => `
      <tr>
        <td>${escapeHtml(r.customer || '-')}</td>
        <td>${escapeHtml(r.orderNumber || '-')}${r.needsReview ? '（重複關聯，請核對）' : ''}</td>
        <td>${money(r.remain)}</td>
        <td class="table-actions">
          ${r.candidateOrders?.length ? `<select aria-label="選擇要關聯的工單" data-receipt-id="${escapeHtml(r.receivableId)}" data-version="${escapeHtml(r._updatedAt)}"><option value="">請選擇工單</option>${r.candidateOrders.map(order => {
            const choice = choices.get(r.receivableId);
            const selected = choice?.orderId === order.id && choice.receiptVersion === String(r._updatedAt)
              && choice.orderVersion === String(order._updatedAt);
            return `<option value="${escapeHtml(order.id)}" data-version="${escapeHtml(order._updatedAt)}"${selected ? ' selected' : ''}>${escapeHtml([order.orderNumber, order.date, order.customer, order.itemName, order.status, money(order.amount), order.id].filter(Boolean).join('｜'))}</option>`;
          }).join('')}</select><button type="button" class="btn small" data-finance-receivable-link="${escapeHtml(r.key)}">確認關聯</button>` : ''}
          <button class="btn small" type="button" data-finance-receivable-done="${escapeHtml(r.key)}" ${r.needsReview ? 'disabled' : ''}>收款</button>
          <button class="btn small ghost" type="button" data-finance-receivable-delete="${escapeHtml(r.key)}" ${r.receivableId ? '' : 'disabled'}>刪除</button>
        </td>
      </tr>`).join('') : '<tr><td colspan="4">目前沒有待收款資料。</td></tr>';
  }
  if (payableWrap) {
    const rows = data.payables;
    payableWrap.innerHTML = rows.length ? rows.map((p) => `
      <tr>
        <td>${escapeHtml(p.vendor || '-')}</td>
        <td>${escapeHtml(p.item || '-')}</td>
        <td>${money(p.unpaid)}</td>
        <td class="table-actions">
          <button class="btn small" type="button" data-finance-payable-done="${escapeHtml(p.id)}">付款</button>
          <button class="btn small ghost" type="button" data-finance-payable-delete="${escapeHtml(p.id)}">刪除</button>
        </td>
      </tr>`).join('') : '<tr><td colspan="4">目前沒有待付款資料。</td></tr>';
  }
}


function renderTodayAlerts(data) {
  const today = getTodayText();
  const alerts = data.payablesToday.map(p => `待付款：${p.vendor || '-'} / ${p.item || '-'} / 未付 ${money(p.unpaid)}`);
  data.receivablesToday.forEach(row => alerts.push(`帳款到期：${row.customer} / ${row.orderNumber} / 未收 ${money(row.remain)}`));
  const todayAudits = data.audits.filter(row => businessDateText(row.changedAt) === today).slice(0, 3);
  todayAudits.forEach(row => alerts.push(`今日修改：${row.orderNumber || '-'} ${row.field || '-'} ${row.before} → ${row.after}`));
  const wrap = $('financeTodayAlerts');
  if (wrap) wrap.innerHTML = (alerts.length ? alerts : ['今日沒有待辦提醒。']).map(line => `<li>${escapeHtml(line)}</li>`).join('');
}

function buildFinanceLineReminder({ critical: dueCritical, soon: dueSoon, unpaid }) {
  const lines = [];
  lines.push(`${COMPANY_INFO.name} 財經提醒`);
  lines.push(`時間：${formatBusinessTimestamp(Date.now())}`);
  lines.push('');

  if (dueCritical.length) {
    lines.push('已逾期應收款');
    dueCritical.forEach((r) => lines.push(`- ${r.customer} / ${r.orderNumber} / 未收 ${money(r.remain)} / ${r.age} 天`));
    lines.push('');
  }

  if (dueSoon.length) {
    lines.push('未來 7 天內到期應收款');
    dueSoon.forEach((r) => lines.push(`- ${r.customer} / ${r.orderNumber} / 未收 ${money(r.remain)} / ${r.age} 天`));
    lines.push('');
  }

  if (unpaid.length) {
    lines.push('未付款項');
    unpaid.forEach((p) => lines.push(`- ${p.vendor || '-'} / ${p.item || '-'} / 未付 ${money(p.unpaid)}`));
    lines.push('');
  }

  if (!dueCritical.length && !dueSoon.length && !unpaid.length) {
    lines.push('目前沒有需要特別提醒的財務項目。');
  }

  return lines.join('\n');
}

function ensureFinanceOverview(state) {
  const main = $('financeMainScreen');
  if (!main) return;
  const heading = main.querySelector(':scope > h3');
  if (heading) heading.textContent = state.financeScreen === 'concerns' ? '疑慮待辦' : '財經重點';

  if (!$('financeOverviewIntro')) {
    const intro = document.createElement('div');
    intro.id = 'financeOverviewIntro';
    intro.className = 'finance-overview-intro';
    intro.innerHTML = `
      <div>
        <strong>先看重點，再查看明細</strong>
        <p class="sub">收付款、疑慮與報表分開查看，讓財務資訊更清楚。</p>
      </div>
      <div class="finance-overview-actions">
        <button class="finance-action-card" type="button" data-finance-screen="billing"><strong>客戶月帳單</strong><span>按客戶與月份彙整加工明細，預覽、列印與匯出</span></button>
        <button class="finance-action-card" type="button" data-finance-screen="concerns"><strong>疑慮待辦</strong><span>追蹤未收、未付與異常紀錄</span></button>
        <button class="finance-action-card" type="button" data-finance-screen="entry"><strong>新增收付款</strong><span>登記應收與應付款</span></button>
        <button class="finance-action-card" type="button" data-finance-screen="workspace"><strong>發票與報表</strong><span>開立發票、月結與客戶對帳</span></button>
      </div>`;
    heading?.after(intro);

    const kpiGrid = $('kpiReceivable')?.closest('.kpi-grid');
    if (kpiGrid) {
      const concern = document.createElement('div');
      concern.className = 'kpi finance-concern-kpi';
      concern.innerHTML = '<span>需要關注</span><strong id="financeConcernCount">0</strong>';
      kpiGrid.append(concern);
    }
  }

}

function applyFinanceScreen(state, detailsReady) {
  const active = state.financeScreen || 'main';
  const main = $('financeMainScreen');
  const workspace = $('financeWorkspaceScreen');
  const entry = $('receivableForm')?.closest('.split.finance-split');
  if (entry) entry.id = 'financeEntryScreen';

  main?.classList.toggle('hidden', !['main', 'concerns'].includes(active));
  workspace?.classList.toggle('hidden', active !== 'workspace');
  entry?.classList.toggle('hidden', active !== 'entry');
  $('financeBillingScreen')?.classList.toggle('hidden', active !== 'billing');

  const detailNodes = [
    $('financeRecvSummary')?.closest('.kpi-grid'),
    $('sendLineReminderBtn')?.closest('.filter-row'),
    $('financeTodayAlerts')?.closest('.split.finance-split'),
    $('financeChartBars')?.closest('article.card'),
    $('financeReceivableActions')?.closest('.split.finance-split'),
  ].filter(Boolean);
  detailNodes.forEach((node) => node.classList.toggle('hidden', active !== 'concerns' || !detailsReady));
  $('financeOverviewIntro')?.classList.toggle('finance-concerns-open', active === 'concerns');
}



export function renderFinance(state) {
  renderMonthlyCustomerOptions(state);
  if ($('monthlyCompanyPhone') && !$('monthlyCompanyPhone').value) $('monthlyCompanyPhone').value = state.settings.companyPhone || '';
  const screen = state.financeScreen || 'main';
  const details = detailScreens.has(screen);
  const concernData = financeConcerns?.token === state.authToken && financeConcerns.key === financeOverviewKey(state)
    ? financeConcerns.data : null;
  const detailsReady = !!concernData;
  ensureFinanceOverview(state);
  applyFinanceScreen(state, detailsReady);
  document.querySelectorAll('[data-finance-screen]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.financeScreen === screen);
  });
  setFinanceLoadStatus();
  if (screen === 'billing' || screen === 'entry') return;
  if (screen === 'workspace') {
    refreshFinanceReports();
    return;
  }
  if (!details || !detailsReady) {
    const cached = state.financeOverview;
    renderFinanceKpis(cached?.summary);
    if (details || cached?.key !== financeOverviewKey(state)) queueFinanceScreenLoad(state, details);
    return;
  }

  renderFinanceKpis(concernData.summary);
  renderFinanceInsights(concernData);
  renderTodayAlerts(concernData);
  renderFinanceChartAndAnalysis(concernData);
  renderFinanceQuickActions(concernData);
}

// Search actual saved accounts, including fully settled rows, rather than only the
// eight unpaid records shown in the concerns overview.
function openPaymentHistory(state, onChanged) {
  const token=state.authToken, owner=state.accountId;
  if (!token || Date.now() >= state.financeUntil) return;
  const dialog=document.createElement('dialog');
  dialog.className='order-actions-dialog';dialog.style.width='min(780px, calc(100% - 32px))';
  dialog.style.maxHeight='85vh';dialog.style.overflow='auto';
  dialog.setAttribute('aria-label','收付款流水帳');
  const current=()=>dialog.open && token===state.authToken && owner===state.accountId && Date.now()<state.financeUntil;
  const make=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
  const button=(text)=>{const el=make('button',text);el.type='button';el.className='btn';return el;};
  const heading=make('h3','收付款流水帳');
  const intro=make('p','查詢已儲存款項（含已結清）。舊帳只顯示原有累計金額，不補造歷史收款日期。');
  const searchForm=make('form');searchForm.className='filter-row';
  const kind=make('select');kind.setAttribute('aria-label','款項類型');
  kind.append(new Option('應收款','receivables'),new Option('應付款','payables'));
  const keyword=make('input');keyword.placeholder='客戶／供應商／工單／項目';keyword.setAttribute('aria-label','款項搜尋');
  const search=button('查詢');search.type='submit';searchForm.append(kind,keyword,search);
  const status=make('p');status.setAttribute('role','status');
  const list=make('div');list.className='stack-list';
  const more=button('下一頁');more.hidden=true;
  const detail=make('div');
  const close=button('關閉');
  dialog.append(heading,intro,searchForm,status,list,more,detail,close);
  document.body.append(dialog);
  let generation=0, selected=null, loading=false, cursor=null, selectionGeneration=0;
  let applied=null, writing=false, uncertain=false;
  const onAuth=()=>{if(!current())dialog.close();};
  window.addEventListener('app:auth-changed',onAuth);
  window.addEventListener('app:finance-locked',onAuth);
  dialog.addEventListener('close',()=>{
    generation++;selectionGeneration++;
    window.removeEventListener('app:auth-changed',onAuth);
    window.removeEventListener('app:finance-locked',onAuth);
    dialog.remove();
  },{once:true});
  close.addEventListener('click',()=>dialog.close());
  const run=createBusyAction();
  const reset=()=>{selected=null;selectionGeneration++;detail.replaceChildren();};
  async function load(append=false) {
    if(!current()||writing||(append&&loading))return;
    if(!append){generation++;cursor=null;list.replaceChildren();reset();applied={entity:kind.value,q:keyword.value.trim()};}
    if(!applied)return;
    const id=generation, filter=applied;
    loading=true;more.disabled=true;status.textContent='讀取款項…';
    try {
      const args=new URLSearchParams({q:filter.q,pageSize:'50'});
      if(append&&cursor){args.set('afterTick',cursor[0]);args.set('afterId',cursor[1]);}
      const data=await readApiJson('/api/data/'+filter.entity+'?'+args,token);
      if(!current()||id!==generation)return;
      for(const row of data.items||[]){
        const choose=button([row.customer||row.vendor,row.orderNumber||row.item,'帳款 '+money(row.amount),'累計 '+money(row.received??row.paid)].filter(Boolean).join('｜'));
        choose.addEventListener('click',()=>{if(!writing)void show(filter.entity,row);});
        list.append(choose);
      }
      cursor=data.nextCursor;more.hidden=!cursor;
      status.textContent=list.children.length?'請選擇款項。':'找不到款項。';
    }catch(error){if(current()&&id===generation)status.textContent=error.message;}
    finally{if(id===generation){loading=false;more.disabled=false;}}
  }
  async function show(entity,row) {
    if(!current()||writing)return;
    const selection=++selectionGeneration;
    selected={entity,row};uncertain=false;
    detail.replaceChildren();
    const total=make('p','帳款 '+money(row.amount)+'｜目前累計 '+money(row.received??row.paid));
    const form=make('form');form.className='form-grid compact';
    const action=make('select');action.setAttribute('aria-label','收付款操作');
    action.append(new Option(entity==='receivables'?'本次收款':'本次付款','payment'),new Option('退款／退回款項','refund'));
    const amount=make('input');amount.type='number';amount.min='0.01';amount.step='0.01';amount.required=true;amount.setAttribute('aria-label','本次金額');
    const reason=make('input');reason.required=true;reason.maxLength=500;reason.placeholder='原因／匯款參考';reason.setAttribute('aria-label','收付款原因');
    const submit=button('確認收付款');submit.type='submit';
    form.append(action,amount,reason,submit);
    const feedback=make('p');feedback.setAttribute('role','status');
    const history=make('ul');const earlier=button('載入較早紀錄');earlier.hidden=true;
    detail.append(make('h4',row.customer||row.vendor||row.id),total,form,feedback,history,earlier);
    let historyCursor=null, reading=false, reversing=null;
    const reverseHint=make('p');form.prepend(reverseHint);
    const cancelReverse=button('取消沖銷');cancelReverse.hidden=true;form.append(cancelReverse);
    cancelReverse.addEventListener('click',()=>{reversing=null;action.disabled=false;amount.disabled=false;amount.value='';reverseHint.textContent='';cancelReverse.hidden=true;submit.textContent='確認收付款';});
    const same=()=>current()&&selection===selectionGeneration;
    async function readHistory(){
      if(reading||!same())return;
      reading=true;earlier.disabled=true;
      try{
        const args=new URLSearchParams({entity,id:row.id});
        if(historyCursor){args.set('afterTick',historyCursor[0]);args.set('afterId',historyCursor[1]);}
        const data=await readApiJson('/api/finance/movements?'+args,token);
        if(!same())return;
        const labels={payment:'分次收付款',refund:'退款',complete:'結清',adjustment:'累計調整',legacyCorrection:'舊帳更正',link:'關聯',reverse:'沖銷'};
        for(const entry of data.items||[]){
          const line=make('li',[formatBusinessTimestamp(entry.recordedAt),labels[entry.action]||entry.action,(entry.before??'待核對')+' → '+entry.after,entry.reason,entry.user].filter(Boolean).join('｜'));
          if(['payment','refund','complete'].includes(entry.action)&&Number(entry.delta)!==0){
            const reverse=button('沖銷此筆');
            reverse.addEventListener('click',()=>{
              if(!same()||writing||uncertain)return;
              reversing=entry;
              action.disabled=true;amount.disabled=true;amount.value=String(Math.abs(Number(entry.delta)));
              reverseHint.textContent='沖銷交易：'+entry.delta+'｜'+(entry.reason||labels[entry.action])+'（不代表實際退款）';
              cancelReverse.hidden=false;submit.textContent='確認沖銷';reason.focus();
            });
            line.append(reverse);
          }
          history.append(line);
        }
        historyCursor=data.nextCursor;earlier.hidden=!historyCursor;
        if(!history.children.length)feedback.textContent='尚無新流水紀錄；舊帳不補造交易明細。';
      }catch(error){if(same()){feedback.textContent=error.message;earlier.hidden=false;}}
      finally{reading=false;earlier.disabled=false;}
    }
    earlier.addEventListener('click',()=>void readHistory());void readHistory();
    form.addEventListener('submit',event=>{
      event.preventDefault();
      if(!same()||writing||uncertain)return;
      const paid=Number(row.received??row.paid??0),value=Number(amount.value);
      if(!Number.isFinite(value)||value<=0)return;
      if(reversing&&!window.confirm('確認沖銷原交易？此操作只更正帳款紀錄，不會實際轉帳。'))return;
      if(!reversing&&action.value==='payment'&&paid+value>Number(row.amount)&&!window.confirm('本次將造成溢收或溢付，是否確認？'))return;
      writing=true;
      void run({button:submit,controls:[action,amount,reason,search,kind,keyword,more],task:async()=>{
        try{
          const result=await writeApiJson('/api/finance/action',token,{entity,id:row.id,expectedVersion:row._updatedAt,action:reversing?'reverse':action.value,amount:amount.value,reason:reason.value,...(reversing&&{movementId:reversing.id})});
          if(!same())return;
          feedback.textContent=(reversing?'已確認沖銷。':'已確認收付款。')+(result.warnings||[]).join('；');
          onChanged?.();
          uncertain=true;
        }catch(error){if(same()){feedback.textContent='未確認結果：'+error.message+'。請重新查詢最新款項再操作。';uncertain=true;}}
      }}).finally(()=>{
        writing=false;
        if(same()&&uncertain){submit.disabled=true;cancelReverse.disabled=true;}
      });
    });
  }
  searchForm.addEventListener('submit',event=>{event.preventDefault();void load();});
  more.addEventListener('click',()=>void load(true));
  dialog.showModal();void load();
}

export function bindFinanceEvents(state) {
  $('financePaymentHistoryBtn')?.addEventListener('click',()=>openPaymentHistory(state,()=>{
    financeConcerns=null;
    renderFinance(state);
  }));
  const saveFinanceForm = createBusyAction();
  let formOwner = state.accountId;
  let invoiceRecords;
  let invoiceRevision;
  let invoiceCursor;
  const visibleInvoiceIds = new Set();
  const invoiceContext = () => ({
    ...state, orders: invoiceRecords?.orders || [], customers: invoiceRecords?.customers || [],
    financeRecords: null, visibleInvoiceIds,
  });
  const invoiceLoad = createBusyAction();
  const invoiceButton = $('loadInvoiceOrdersBtn');
  const invoiceMore = $('loadMoreInvoiceOrdersBtn');
  const mergeInvoiceRows = (oldRows, newRows) => {
    const rows = new Map(oldRows.map(row => [row.id, row]));
    newRows.forEach(row => rows.set(row.id, row));
    return [...rows.values()];
  };
  const readInvoiceOrders = async (button, append = false) => {
    await invoiceLoad({ button, controls: [invoiceButton, invoiceMore].filter(Boolean), task: async () => {
      const token = state.authToken;
      const revision = state.financeInvoiceRevision;
      const params = new URLSearchParams();
      if (append && invoiceRevision === revision && invoiceCursor) {
        params.set('afterTick', invoiceCursor[0]);
        params.set('afterId', invoiceCursor[1]);
      }
      try {
        const query = params.size ? `?${params}` : '';
        const data = await readApiJson(`/api/finance/invoice${query}`, token);
        if (state.authToken !== token || Date.now() >= state.financeUntil) return;
        if (params.size && invoiceRecords) {
          for (const key of ['orders', 'customers']) invoiceRecords[key] = mergeInvoiceRows(invoiceRecords[key], data[key]);
        } else {
          invoiceRecords = data;
          visibleInvoiceIds.clear();
          selectedInvoiceOrderIds.clear();
          applyInvoiceBuyerBySelection(invoiceContext());
        }
        data.orders.forEach(row => visibleInvoiceIds.add(row.id));
        invoiceCursor = data.nextCursor;
        invoiceMore?.classList.toggle('hidden', !invoiceCursor);
        invoiceRevision = revision;
        renderInvoicePicker(invoiceContext());
      } catch (error) {
        if (state.authToken === token) alert(error.message);
      }
    } });
  };
  invoiceButton?.addEventListener('click', () => readInvoiceOrders(invoiceButton));
  invoiceMore?.addEventListener('click', () => readInvoiceOrders(invoiceMore, true));
  let entryLookup, previewRead;
  let shownReceipt;
  let shownNumber = '';
  let changedServerFields = {};
  const editedFields = new Set();
  for (const id of Object.keys(entryLabels)) {
    const markEdited = () => editedFields.add(id);
    $(id)?.addEventListener('input', markEdited);
    $(id)?.addEventListener('change', markEdited);
  }
  function resetEntry() {
    shownReceipt = null;
    shownNumber = '';
    changedServerFields = {};
    editedFields.clear();
    renderEntrySuggestion({}, editedFields);
  }
  function showEntry(result) {
    const receipt = result.receivable;
    const number = $('recvOrderNumber').value.trim().toLowerCase();
    if (shownNumber !== number) changedServerFields = {};
    const changed = receipt?.id !== shownReceipt?.id || receipt?._updatedAt !== shownReceipt?._updatedAt;
    const fields = renderEntrySuggestion(result, editedFields);
    if (changed) {
      changedServerFields = Object.fromEntries(Object.entries(fields).filter(([id, value]) =>
        editedFields.has(id) && $(id).value !== String(value)));
    }
    if (Object.keys(changedServerFields).length) {
      $('financeSmartHint').textContent = '表單已保留手動輸入。' + entryDifferences();
    }
    shownReceipt = receipt;
    shownNumber = number;
    return changed;
  }
  function entryDifferences() {
    return Object.entries(changedServerFields)
      .filter(([id, value]) => $(id).value !== String(value))
      .map(([id, value]) => `${entryLabels[id]}：系統「${value}」，表單「${$(id).value}」。`).join(' ');
  }
  let suggestionTimer;
  const resetFinanceForms = () => {
    entryLookup?.abort();
    resetEntry();
    financeConcerns = null;
    $('financeReceivableActions')?.replaceChildren();
    $('financePayableActions')?.replaceChildren();
    clearTimeout(suggestionTimer);
    invoiceRecords = null;
    invoiceRevision = null;
    invoiceCursor = null;
    visibleInvoiceIds.clear();
    invoiceMore?.classList.add('hidden');
    selectedInvoiceOrderIds.clear();
    $('invoiceOrdersList')?.replaceChildren();
    if ($('invoiceSelectSummary')) $('invoiceSelectSummary').textContent = '已選 0 筆，合計 0 元';
    if ($('invoiceBuyerName')) delete $('invoiceBuyerName').dataset.selectedBuyer;
    for (const id of ['monthlyCustomer', 'statementCustomer']) {
      customerPicker($(id), null);
    }
    clearMonthlyPreview('請選擇客戶與月份，再產生預覽。');
    for (const id of ['receivableForm', 'payableForm', 'invoiceMetaForm']) $(id)?.reset();
    if ($('statementCustomer')) $('statementCustomer').value = '';
    const initialMonth = getTodayText();
    state.reportRange.start = initialMonth.slice(0, 8) + '01';
    state.reportRange.end = initialMonth;
  };
  window.addEventListener('app:auth-changed', () => {
    if (formOwner === state.accountId) return;
    formOwner = state.accountId;
    resetFinanceForms();
  });
  window.addEventListener('app:finance-locked', resetFinanceForms);
  $('retryFinanceData')?.addEventListener('click', () => {
    financeScreenError = null;
    renderFinance(state);
  });
  const saveEntry = async (form, entity, item, version, onSaved) => {
    const button = form.querySelector('button[type="submit"]');
    const token = state.authToken;
    await saveFinanceForm({ button, controls: [...form.elements], task: async () => {
      try {
        if (!await saveRecordConfirmed(entity, item, version)) return;
        form.reset();
        onSaved?.();
      } catch (error) {
        if (state.authToken === token) alert(error.message);
      }
    } });
  };
  const monthlyAction = createBusyAction();
  const monthlyButtons = { monthlyGenerateBtn: 'preview', monthlyPrintBtn: 'print', monthlyExportBtn: 'export' };
  for (const [id, action] of Object.entries(monthlyButtons)) {
    const button = $(id);
    button?.addEventListener('click', () => monthlyAction({ button, controls: Object.keys(monthlyButtons).map($),
      task: () => refreshMonthlyStatement(state, action) }));
  }
  for (const id of ['monthlyCustomer', 'monthlyMonth', 'monthlyTaxRate', 'monthlyIncludePending']) {
    $(id)?.addEventListener('input', () => clearMonthlyPreview('條件已變更，請重新產生預覽。'));
  }
  $('receivableForm')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const button = form.querySelector('button[type=submit]');
    const token = state.authToken;
    const number = $('recvOrderNumber').value.trim();
    clearTimeout(suggestionTimer);
    const pending = previewRead?.number === number && previewRead.token === token && !previewRead.controller.signal.aborted
      ? previewRead : null;
    if (pending) pending.claimed = true;
    else entryLookup?.abort();
    return saveFinanceForm({ button, controls: [...form.elements], task: async () => {
      try {
        const { order, receivable, suggestions, ambiguousReceivable } = await (pending?.promise ?? readEntry(number, token));
        if (token !== state.authToken || Date.now() >= state.financeUntil) return;
        if ((!order && suggestions.length) || ambiguousReceivable) {
          alert('請確認工單編號和應收紀錄唯一，再儲存應收資料。');
          return;
        }
        if (showEntry({ order, receivable, suggestions })) {
          alert('帳款資料已更新，已保留手動輸入。請核對畫面後再儲存。');
          return;
        }
        const differences = entryDifferences();
        if (differences && !window.confirm(`帳款資料有差異。
${differences}
確定採用表單內容嗎？`)) return;
        const customer = $('recvCustomer').value.trim();
        const amount = Number($('recvAmount').value || 0);
        const changedTerms = !receivable || customer !== receivable.customer || amount !== Number(receivable.amount);
        if (changedTerms && order && (customer !== invoiceBuyer(order) || amount !== Number(order.totalPrice || 0))
            && !window.confirm('填寫的客戶或金額與工單不同，確定保留手動填寫的資料？')) return;
        const record = {
          ...receivable, id: receivable?.id || (order ? `auto-order-${order.id}` : crypto.randomUUID()), date: $('recvDate').value || getTodayText(),
          customer, orderNumber: order?.orderNumber || number, amount, received: Number($('recvReceived').value || 0),
          ...(order && { orderId: order.id, ...(!receivable && { source: 'auto-order' }) }),
        };
        if (!await saveRecordConfirmed('receivables', record, receivable?._updatedAt || 0)) return;
        form.reset();
        resetEntry();
      } catch (error) {
        if (state.authToken === token) alert(error.message);
      }
    } });
  });

  // Keep the identity of an unconfirmed payment. A lost response must
  // not turn the next click into a second payable.
  let payableDraftId;
  $('payableForm')?.addEventListener('reset', () => { payableDraftId = null; });
  $('payableForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    if (form.querySelector('button[type=submit]').disabled) return;
    const item = {
      id: payableDraftId ??= crypto.randomUUID(), date: $('payDate').value,
      vendor: $('payVendor').value.trim(), item: $('payItem').value.trim(),
      amount: Number($('payAmount').value), paid: Number($('payPaid').value),
    };
    await saveEntry(form, 'payables', item, 0);
  });

  const reportPages = { a: 1, b: 1, c: 1 };
  let reportRequest;
  let reportKey = '';
  let reportToken;
  const reportStatus = document.createElement('p');
  reportStatus.className = 'sub';
  reportStatus.setAttribute('role', 'status');
  $('financeReportsScreen')?.querySelector('h3')?.after(reportStatus);
  const tables = {
    a: ['reportATbody', row => [row.customer, `${row.orderNumber}${row.needsReview ? '（重複關聯，請核對）' : ''}`, money(row.amount), money(row.received), money(row.remain), row.age]],
    b: ['reportBTbody', row => [row.orderNumber, row.customer, money(row.revenue), row.cost == null ? '尚未填成本' : money(row.cost), row.gross == null ? '無法計算' : money(row.gross)]],
    c: ['reportCTbody', row => [row.month, money(row.income), money(row.expense), money(row.net)]],
  };
  const pagers = {};
  for (const [type, [bodyId]] of Object.entries(tables)) {
    const pager = document.createElement('div');
    pager.className = 'filter-row data-pager';
    const previous = document.createElement('button');
    const next = document.createElement('button');
    const page = document.createElement('span');
    for (const [button, label, step] of [[previous, '上一頁', -1], [next, '下一頁', 1]]) {
      button.type = 'button';
      button.className = 'btn';
      button.textContent = label;
      button.disabled = true;
      button.addEventListener('click', () => { reportPages[type] += step; refreshFinanceReports(); });
    }
    pager.append(previous, page, next);
    $(bodyId)?.closest('.table-wrap')?.after(pager);
    pagers[type] = { previous, page, next };
  }
  const reportParams = () => new URLSearchParams({
    start: state.reportRange.start, end: state.reportRange.end, month: $('financeCloseMonth').value || currentMonthText(),
    pageA: reportPages.a, pageB: reportPages.b, pageC: reportPages.c,
  });
  refreshFinanceReports = () => {
    if (state.financeScreen !== 'workspace' || !state.authToken || Date.now() >= state.financeUntil) return;
    const token = state.authToken;
    if (reportToken !== token) {
      reportToken = token;
      reportPages.a = reportPages.b = reportPages.c = 1;
      $('reportStart').value = state.reportRange.start;
      $('reportEnd').value = state.reportRange.end;
      $('financeCloseMonth').value = currentMonthText();
      for (const [id] of Object.values(tables)) $(id).replaceChildren();
    }
    const params = reportParams();
    const key = JSON.stringify([token, String(params), state.financeRevision]);
    if (reportKey === key) return;
    reportKey = key;
    reportRequest?.abort();
    const controller = reportRequest = new AbortController();
    const current = () => !controller.signal.aborted && token === state.authToken && Date.now() < state.financeUntil;
    reportStatus.textContent = '正在更新報表…';
    for (const { previous, next } of Object.values(pagers)) previous.disabled = next.disabled = true;
    void readApiJson(`/api/finance/reports?${params}`, token, { signal: controller.signal }).then(data => {
      if (!current()) return;
      for (const [type, [bodyId, cells]] of Object.entries(tables)) {
        const { items, total, pageSize } = data[type];
        const pages = Math.max(1, Math.ceil(total / pageSize));
        if (reportPages[type] > pages) {
          reportPages[type] = pages;
          refreshFinanceReports();
          return;
        }
        $(bodyId).innerHTML = items.map(row => `<tr>${cells(row).map(text => `<td>${escapeHtml(text)}</td>`).join('')}</tr>`).join('');
        const { previous, page, next } = pagers[type];
        previous.disabled = reportPages[type] <= 1;
        next.disabled = reportPages[type] >= pages;
        page.textContent = `第 ${reportPages[type]} / ${pages} 頁，共 ${total} 筆`;
      }
      renderMonthClose(data.summary);
      reportStatus.textContent = '';
    }).catch(error => {
      if (!current()) return;
      reportKey = '';
      reportStatus.textContent = error.message;
    });
  };
  $('applyReportRangeBtn')?.addEventListener('click', () => {
    state.reportRange.start = $('reportStart').value;
    state.reportRange.end = $('reportEnd').value;
    reportPages.a = reportPages.b = reportPages.c = 1;
    refreshFinanceReports();
  });
  $('financeCloseMonth')?.addEventListener('change', refreshFinanceReports);
  const reportExport = createBusyAction();
  const bindExport = (id, type, output, printing = false) => {
    const button = $(id);
    button?.addEventListener('click', () => reportExport({ button, task: async () => {
      const token = state.authToken;
      const customerId = $('statementCustomer').value;
      const customer = customerId && $('statementCustomer').selectedOptions[0].text;
      if (type === 'statement' && !customer) return alert('請先選擇對帳客戶。');
      const printWindow = printing ? window.open('', '_blank', 'width=980,height=760') : null;
      if (printing && !printWindow) return alert('請允許瀏覽器開啟彈出視窗。');
      const params = reportParams();
      params.set('export', type);
      params.set('customerId', customerId);
      try {
        const data = await readApiJson(`/api/finance/reports?${params}`, token, { timeout: 60000 });
        if (state.authToken !== token || Date.now() >= state.financeUntil) { printWindow?.close(); return; }
        output(data, { customer, month: params.get('month'), rows: data.items }, printWindow);
      } catch (error) {
        printWindow?.close();
        if (state.authToken === token) alert(error.message);
      }
    } }));
  };
  bindExport('exportReportABtn', 'a', data => downloadCsv('report-A-receivables.csv', [
    ['客戶', '工單', '應收', '已收', '未收', '帳齡(天)', '核對狀態'], ...data.items.map(r => [r.customer, r.orderNumber, r.amount, r.received, r.remain, r.age, r.needsReview ? '重複關聯，請核對' : '']),
  ]));
  bindExport('exportReportBBtn', 'b', data => downloadCsv('report-B-margin.csv', [
    ['工單', '客戶', '收入', '實際成本', '毛利'], ...data.items.map(r => [r.orderNumber, r.customer, r.revenue, r.cost ?? '尚未填成本', r.gross ?? '無法計算']),
  ]));
  bindExport('exportReportCBtn', 'c', data => downloadCsv('report-C-cashflow.csv', [
    ['月份', '收入', '支出', '淨額'], ...data.items.map(r => [r.month, r.income, r.expense, r.net]),
  ]));
  bindExport('exportMonthCloseBtn', 'month', data => exportMonthClose(data.summary, data.receivables, data.payables));
  bindExport('exportCustomerStatementBtn', 'statement', (_, statement) => exportCustomerStatement(statement));
  bindExport('printCustomerStatementBtn', 'statement', (_, statement, window) => printCustomerStatement(statement, window), true);

  $('invoiceOrdersList')?.addEventListener('change', (e) => {
    const box = e.target.closest('input[data-invoice-order-id]');
    if (!box) return;
    if (box.checked) selectedInvoiceOrderIds.add(box.dataset.invoiceOrderId);
    else selectedInvoiceOrderIds.delete(box.dataset.invoiceOrderId);
    applyInvoiceBuyerBySelection(invoiceContext());
    renderInvoicePicker(invoiceContext());
  });
  $('invoiceSelectAllBtn')?.addEventListener('click', (event) => {
    const button = event.currentTarget;
    return invoiceLoad({ button, task: async () => {
      const token = state.authToken;
      const revision = state.financeInvoiceRevision;
      if (!invoiceRecords || invoiceRevision !== revision) return alert('請先重新載入工單。');
      const primary = getSelectedInvoiceOrders(invoiceContext())[0];
      const name = $('invoiceBuyerName').value.trim();
      try {
        const data = await readApiJson('/api/finance/invoice?all=1', token, { timeout: 60000 });
        if (state.authToken !== token || Date.now() >= state.financeUntil || state.financeInvoiceRevision !== revision) return;
        const eligible = data.orders;
        const lookup = invoiceBuyerLookup(data.customers);
        const candidate = primary && eligible.find(order => order.id === primary.id);
        if (primary && !candidate) return alert('已選工單有變更，請重新載入工單。');
        const candidates = candidate ? [candidate] : eligible.filter(order => !name || lookup(order).name === name);
        const buyers = new Set(candidates.map(order => lookup(order).key).filter(Boolean));
        if (buyers.size !== 1) return alert('請先勾選這位買方的一張工單，再全選同一買方的工單。');
        const [buyer] = buyers;
        invoiceRecords = data;
        selectedInvoiceOrderIds.clear();
        eligible.filter(order => lookup(order).key === buyer)
          .forEach(order => selectedInvoiceOrderIds.add(order.id));
        applyInvoiceBuyerBySelection(invoiceContext());
        renderInvoicePicker(invoiceContext());
      } catch (error) {
        if (state.authToken === token) alert(error.message);
      }
    } });
  });
  $('invoiceClearSelectBtn')?.addEventListener('click', () => {
    selectedInvoiceOrderIds.clear();
    applyInvoiceBuyerBySelection(invoiceContext());
    renderInvoicePicker(invoiceContext());
  });
  $('exportInvoiceBtn')?.addEventListener('click', () => {
    if (!invoiceRecords || invoiceRevision !== state.financeInvoiceRevision) return alert('工單已更新，請先重新載入並核對選取的工單。');
    openInvoiceWindow(invoiceContext());
  });
  bindLinePush($('sendLineReminderBtn'), state, () => {
    if (financeConcerns?.token !== state.authToken || financeConcerns.key !== financeOverviewKey(state)) {
      throw new Error('請等候財務資料更新。');
    }
    if (financeConcerns.data.reviewReceivables?.length) throw new Error('有重複關聯的應收紀錄，請先核對後再傳送提醒。');
    return buildFinanceLineReminder(financeConcerns.data);
  });

  const confirmFinanceAction = createBusyAction();
  for (const [list, entity, recordKey] of [
    ['financeReceivableActions', 'receivables', 'receivable'],
    ['financePayableActions', 'payables', 'payable'],
  ]) {
    $(list)?.addEventListener('click', event => {
      const done = event.target.closest(`[data-finance-${recordKey}-done]`);
      const remove = event.target.closest(`[data-finance-${recordKey}-delete]`);
      const link = entity === 'receivables' ? event.target.closest('[data-finance-receivable-link]') : null;
      const button = done || remove || link;
      const action = done ? 'complete' : link ? 'link' : 'delete';
      const token = state.authToken;
      const id = button?.getAttribute(`data-finance-${recordKey}-${done ? 'done' : action}`);
      if (!id || financeConcerns?.token !== token || financeConcerns.key !== financeOverviewKey(state)) return;
      const records = entity === 'receivables'
        ? [...(financeConcerns.data.reviewReceivables || []), ...financeConcerns.data.receivables]
        : financeConcerns.data[entity];
      const row = records.find(value => (value.key || value.id) === id);
      if (!row) return;
      const select = link ? link.parentElement.querySelector('select') : null;
      const candidate = select && row.candidateOrders?.find(order => order.id === select.value);
      if (link && !candidate) return alert('請先選擇要關聯的工單。');
      if (remove && !window.confirm(`確定要刪除這筆${recordKey === 'receivable' ? '應收' : '應付'}款資料嗎？`)) return;
      return confirmFinanceAction({ button, task: async () => {
        try {
          await writeApiJson('/api/finance/action', token, {
            entity, action, id: recordKey === 'receivable' ? row.receivableId : row.id,
            orderId: candidate?.id || row.orderId, expectedVersion: row._updatedAt,
            ...(candidate && { expectedOrderVersion: candidate._updatedAt }),
          });
          if (token === state.authToken) {
            financeConcerns = null;
            renderFinance(state);
          }
        } catch (error) {
          if (token === state.authToken) alert(error.message);
        }
      } });
    });
  }

  const lookupEntry = () => {
    clearTimeout(suggestionTimer);
    entryLookup?.abort();
    const token = state.authToken;
    const number = $('recvOrderNumber').value.trim();
    if (!number) { showEntry({}); return; }
    const controller = new AbortController();
    entryLookup = controller;
    const current = () => !controller.signal.aborted && token === state.authToken
      && Date.now() < state.financeUntil && state.financeScreen === 'entry';
    suggestionTimer = setTimeout(async () => {
      const read = {number, token, controller, promise:readEntry(number, token, controller.signal)};
      previewRead = read;
      try {
        const result = await read.promise;
        if (current() && !read.claimed) showEntry(result);
      } catch (error) {
        if (current() && !read.claimed) $('financeSmartHint').textContent = error.message;
      } finally {
        if (previewRead === read) previewRead = null;
      }
    }, 180);
  };
  $('recvOrderNumber')?.addEventListener('input', lookupEntry);

  $('financeView')?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-finance-screen]');
    if (!btn) return;
    state.financeScreen = btn.dataset.financeScreen;
    renderFinance(state);
    if (state.financeScreen === 'entry') lookupEntry();
  });
}
