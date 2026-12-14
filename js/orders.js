import { createBusyAction } from './busy-action.js';
import {
  fillPriceMatrixFromCustomer,
  clearPriceRuleForm,
  populatePriceRuleFromOrder,
  updatePriceRuleFormulaPreview,
  buildPriceRulesFromForm,
  renderPriceRules,
  renderPriceRuleCustomerMatches,
} from './orders-price-rule-form.js?v=20261203-code-improvements-4';
import { readCustomerDirectory } from './customer-directory.js?v=20261203-code-improvements-4';
import { requestApiJson, writeApiJson } from './api-read.js?v=20261203-code-improvements-6';
import {
  bindOrderPersistence, canLeaveOrderForm, hasOrderDraft, notifyOrderDraftChange, openOrderFormVersion,
  orderFormFingerprint, orderFormGeneration, resetOrderFormProtection, updateOrderSaveStatus,
} from './order-persistence.js';
export { prepareOrderLogout } from './order-persistence.js';
import { buildOrderFromForm as readOrderForm, fillOrderForm } from './order-form.js';
import { bindOrderRowInteractions } from './order-row-interactions.js?v=20261203-code-improvements-4';
import { $, getTodayText } from './shared.js?v=20261203-code-improvements-4';
import { removeCorrectionRow, renderAiCorrectionCenter, loadAiCorrections, exportAiCorrections } from './orders-ai-corrections.js?v=20261114-ai-corrections-1';
import { loadEntityPage, saveOrderConfirmed, moveOrder, saveRecordConfirmed, pullServerState } from './store.js?v=20261203-code-improvements-4';
import { calculateOrderQuote, classifyOrderPricingTier, toTaiInch, coatingTypeCode } from './pricing.js?v=20261203-code-improvements-4';
import { applySizeNotation } from './size-notation.js?v=20261016-concise-ui-1';
import { isCustomerPricingConfigRule, isCustomerTierPriceRule, pricingTierLabel } from './orders-pricing.js';
import { openOrderExportWindow as openOrderExportWindowFromModule } from './orders-export.js?v=20261203-code-improvements-4';
import { AI_RECOGNITION_FIELDS, bindPhotoFieldReview, clearAiRecognitionReview, prepareOrderImage, refreshPhotoFieldReview, renderAiRecognitionReview, resetPhotoFieldReview } from './orders-ai.js?v=20261203-code-improvements-4';
import { clearRecognition, getPendingRecognition, requestOrderRecognition } from './orders-ai-request.js?v=20261203-code-improvements-4';
import { bindMissingCustomerEvents, hideMissingCustomerPrompt } from './orders-customers.js?v=20261203-code-improvements-4';
import { preserveReviewedFields } from './order-review.js?v=20261126-workflow-1';

function buildOrderFromForm(state) {
  return readOrderForm(state, {
    machineType: getSelectedPricingTier(state), defaultStatus: getEnabledOrderStatuses(state)[0],
  });
}

function currentOrderFields(state) {
  const reviewed = $('orderForm').dataset.reviewedFields;
  return preserveReviewedFields(buildOrderFromForm(state), reviewed ? JSON.parse(reviewed) : null);
}

let lastRecognizedOrder = null;
let lastAutoPrice = 0;
let highlightedOrderId = null;
let pendingOrderMove = null;
// Always clear the shared DOM at an account boundary. Detached encrypted drafts
// belong to the previous account and remain available only to that account.
export function resetOrderFormForAccountChange() {
  resetOrderFormProtection();
  clearOrderForm();
}
const ORDER_ENTRY_FIELD_IDS = [
  'orderNumber',
  'orderDate',
  'billingCustomerInput',
  'upstreamInput',
  'downstreamInput',
  'orderAddress',
  'orderItemName',
  'sheetCountText',
  'sheetCount',
  'sizeNotation',
  'sizeLength',
  'sizeWidth', 'sizeUnit', 'machineType',
  'glossType',
  'totalPrice',
  'orderStatus',
];

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[char]));
}

function updateTaiInchPreview() {
  const unit = $('sizeUnit').value || 'mm';
  const l = toTaiInch($('sizeLength').value, unit);
  const w = toTaiInch($('sizeWidth').value, unit);
  $('sizeTaiInch').value = l && w ? `天 ${l.toFixed(2)} × 地 ${w.toFixed(2)} 台吋` : '';
}

function bindOrderEnterNavigation() {
  const controls = Array.from($('orderForm').querySelectorAll('fieldset input, fieldset select'))
    .filter(control => control.id && !control.readOnly);
  controls.forEach((control, index) => {
    control.enterKeyHint = index === controls.length - 1 ? 'done' : 'next';
    control.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      const next = controls.slice(index + 1).find(el => !el.disabled && el.getClientRects().length) || $('saveOrderBtn');
      next?.focus();
    });
  });
}
function findCustomerByName(state, keyword) {
  const key = (keyword || '').trim().toLowerCase();
  if (!key) return null;
  const matches = state.customers.filter(c => c.active !== false && (c.name || '').trim().toLowerCase() === key);
  return matches.length === 1 ? matches[0] : null;
}
function syncAddressFromDownstream(state) {
  const downstream = $('downstreamInput')?.value || '';
  const customer = findCustomerByName(state, downstream);
  if (!customer?.address || $('orderAddress')?.value.trim()) return false;
  $('downstreamInput').value = customer.name || downstream;
  $('orderAddress').value = customer.address;
  return true;
}

function sortedOrders(state) {
  return state.orders
    .map((order, index) => ({ order, index }))
    .sort((a, b) => {
      const aOrder = Number.isFinite(a.order.sortOrder) ? a.order.sortOrder : a.index;
      const bOrder = Number.isFinite(b.order.sortOrder) ? b.order.sortOrder : b.index;
      return aOrder - bOrder || a.index - b.index;
    })
    .map(({ order }) => order);
}

function normalizeOrderPositions(state) {
  sortedOrders(state).forEach((order, index) => {
    order.sortOrder = index;
  });
}

function moveOrderByStep(state, orderId, direction) {
  if (!orderId || !Number.isInteger(direction) || !direction) return false;
  const ordered = sortedOrders(state);
  const currentIndex = ordered.findIndex((order) => order.id === orderId);
  const targetIndex = currentIndex + direction;
  if (currentIndex < 0 || targetIndex < 0 || targetIndex >= ordered.length) return false;
  const displacedId = ordered[targetIndex].id;
  [ordered[currentIndex], ordered[targetIndex]] = [ordered[targetIndex], ordered[currentIndex]];
  ordered.forEach((order, index) => { order.sortOrder = index; });
  return { movedId: orderId, displacedId, direction };
}

function findSmartPriceSuggestion(state, editingId = '') {
  const billingCustomer = $('billingCustomerInput')?.value.trim() || '';
  const glossType = $('glossType').value || '';
  const sheetCount = Number($('sheetCount').value || 0);
  const unit = $('sizeUnit').value || 'mm';
  const area = toTaiInch($('sizeLength').value, unit) * toTaiInch($('sizeWidth').value, unit);

  const formulaQuote = calculateOrderQuote(state, {
    billingCustomer,
    glossType,
    sizeLength: $('sizeLength').value,
    sizeWidth: $('sizeWidth').value,
    sizeUnit: $('sizeUnit').value || 'mm',
    machineType: getSelectedPricingTier(state),
    sheetCount,
  });
  if (formulaQuote) return { ...formulaQuote, estimated: formulaQuote.finalPrice };

  // An estimate from history is only meaningful for a known customer,
  // coating and similar dimensions in the loaded work orders.
  if (!billingCustomer || !glossType || !area || sheetCount <= 0) return null;
  const length = toTaiInch($('sizeLength').value, unit);
  const width = toTaiInch($('sizeWidth').value, unit);
  const candidates = state.orders.filter((o) => {
    if (editingId && o.id === editingId) return false;
    if (Number(o.totalPrice || 0) <= 0 || Number(o.sheetCount || 0) <= 0) return false;
    if (o.glossType !== glossType || (o.billingCustomer || '').trim() !== billingCustomer) return false;
    const previousLength = toTaiInch(o.sizeLength, o.sizeUnit || 'tai-inch');
    const previousWidth = toTaiInch(o.sizeWidth, o.sizeUnit || 'tai-inch');
    const matches = (a, b) => Math.abs(a - b) <= 0.15;
    return previousLength > 0 && previousWidth > 0 &&
      ((matches(length, previousLength) && matches(width, previousWidth)) ||
       (matches(length, previousWidth) && matches(width, previousLength)));
  });

  if (!candidates.length) return null;

  const avgPerSheet = candidates.reduce((sum, o) => sum + Number(o.totalPrice || 0) / Number(o.sheetCount || 1), 0) / candidates.length;
  const estBySheet = sheetCount > 0 ? Math.round(avgPerSheet * sheetCount) : null;
  const areas = candidates.map(order => {
    const unit = order.sizeUnit || 'tai-inch';
    return toTaiInch(order.sizeLength, unit) * toTaiInch(order.sizeWidth, unit);
  }).filter(value => value > 0);
  const avgArea = areas.length ? areas.reduce((sum, value) => sum + value, 0) / areas.length : 0;
  const areaFactor = avgArea > 0 && area > 0 ? area / avgArea : 1;
  const estimated = estBySheet ? Math.max(0, Math.round(estBySheet * areaFactor)) : null;

  return { estimated, source: 'history', candidates: candidates.length, avgPerSheet: Math.round(avgPerSheet) };
}

function getSelectedPricingTier(state) {
  const manual = $('machineType')?.value || '';
  if (manual) return manual;
  return classifyOrderPricingTier(state, {
    billingCustomer: $('billingCustomerInput')?.value.trim() || $('priceRuleCustomer')?.value.trim() || '',
    sizeLength: $('sizeLength')?.value,
    sizeWidth: $('sizeWidth')?.value,
    sizeUnit: $('sizeUnit')?.value || 'tai-inch',
  });
}

function updateOrderSmartHint(state) {
  const hint = $('orderSmartHint');
  if (!hint) return;
  const suggestion = findSmartPriceSuggestion(state, $('orderId').value);
  if (!suggestion || !suggestion.estimated || suggestion.source === 'history') {
    if (lastAutoPrice && Number($('totalPrice').value) === lastAutoPrice) {
      $('totalPrice').value = '';
      lastAutoPrice = 0;
    }
  }
  if (!suggestion || !suggestion.estimated) {
    const glossType = $('glossType').value;
    hint.textContent = glossType && !coatingTypeCode(glossType)
      ? '沒有符合客戶、上光種類和尺寸的已載入歷史工單，請人工核價。' : '';
    return;
  }
  if (suggestion.source !== 'history') {
    const tierLabel = pricingTierLabel(suggestion.pricingTier);
    const unitLabel = suggestion.pricingMode === 'sheet' ? '單張價' : '元／令';
    const source = suggestion.customerRule ? `客人專屬${unitLabel} ${suggestion.unitPrice.toLocaleString()}` : `預設${unitLabel} ${suggestion.unitPrice.toLocaleString()}`;
    const adjustments = [
      suggestion.minimumApplied ? '已套用最低收費' : '',
    ].filter(Boolean).join('、');
    hint.textContent = `公式報價：${tierLabel}，${source}，計算價 NT$ ${suggestion.calculatedPrice.toLocaleString()}，最終報價 NT$ ${suggestion.finalPrice.toLocaleString()}${adjustments ? `（${adjustments}）` : ''}。`;
  } else {
    hint.textContent = `歷史估價：根據目前載入的 ${suggestion.candidates} 筆同客戶、同上光及相近尺寸工單，預估總價約 NT$ ${suggestion.estimated.toLocaleString()}。請人工核價並輸入總價。`;
  }
  const currentPrice = Number($('totalPrice').value || 0);
  if (suggestion.source !== 'history' && !$('orderId').value && !$('orderForm').dataset.reviewedFields && (!currentPrice || currentPrice === lastAutoPrice)) {
    $('totalPrice').value = String(suggestion.estimated);
    lastAutoPrice = suggestion.estimated;
  }
}

export function renderOrderScreen(state) {
  const listScreen = $('ordersListScreen');
  const formScreen = $('ordersFormScreen');
  const pricingScreen = $('ordersPricingScreen');
  const activeScreen = state.orderScreen || 'list';
  listScreen.classList.toggle('hidden', activeScreen !== 'list');
  formScreen.classList.toggle('hidden', activeScreen !== 'form');
  pricingScreen?.classList.toggle('hidden', activeScreen !== 'pricing');

  updateOrderSmartHint(state);
  renderPriceRules(state);
  renderPriceRuleCustomerMatches(state);
  updatePriceRuleFormulaPreview(state);
  const orderSettings = getOrderModuleSettings(state);
  $('exportOrderBtn')?.classList.toggle('hidden', orderSettings.showExport === false);
  $('aiOrderRecognizer')?.classList.toggle('hidden', orderSettings.showAiTools === false);
  $('aiCorrectionCenter')?.classList.toggle('hidden', orderSettings.showAiTools === false);

  const hasForm = !!$('orderId').value || hasOrderDraft();
  $('resumeOrderForm').textContent = hasForm ? '繼續編輯' : '新增工單';
  $('startBlankOrder').hidden = !hasForm;
  $('orderFormHeading').textContent = $('orderId').value && Number($('orderForm').dataset.expectedVersion) > 0
    ? `編輯工單 ${$('orderNumber').value}` : '新增工單';
  document.querySelectorAll('[data-order-screen]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.orderScreen === activeScreen);
  });
}

function getOrderModuleSettings(state) {
  return state.settings?.moduleInternals?.orders || { statuses: { '未完成': true, '已送出': true, '已完成': true }, quickActions: { '已送出': true, '已完成': true }, showFilters: true, showExport: true, showAiTools: true };
}

function getEnabledOrderStatuses(state) {
  const settings = getOrderModuleSettings(state);
  const statuses = ['未完成', '已送出', '已完成'].filter((status) => settings.statuses?.[status] !== false);
  return statuses.length ? statuses : ['未完成'];
}

function renderOrderStatusOptions(state) {
  const select = $('orderStatus');
  if (!select) return;
  const statuses = getEnabledOrderStatuses(state);
  const current = select.value;
  select.innerHTML = statuses.map((status) => `<option value="${status}">${status}</option>`).join('');
  select.value = statuses.includes(current) ? current : statuses[0];
}

function renderOrderFilters(state) {
  const wrap = $('orderStatusFilters');
  if (!wrap) return;
  const settings = getOrderModuleSettings(state);
  wrap.classList.toggle('hidden', settings.showFilters === false);
  const statuses = getEnabledOrderStatuses(state);
  const items = ['全部', ...statuses];
  if (!items.includes(state.orderStatusFilter)) state.orderStatusFilter = '全部';
  wrap.innerHTML = items.map((status) => `<button class="btn filter-btn ${state.orderStatusFilter === status ? 'active' : ''}" data-status-filter="${status}" type="button">${status}</button>`).join('');
}

function getOrderSearchKeyword() {
  return ($('orderSearch')?.value || '').trim().toLowerCase();
}

function matchesOrderSearch(order, keyword) {
  if (!keyword) return true;
  const values = [
    order.orderNumber,
    order.itemName,
    order.orderDate,
    order.billingCustomer,
    order.upstream,
    order.downstream,
    order.address,
    order.status,
    order.updatedAt,
  ];
  return keyword.split(/\s+/).every(term => values.some(value => String(value || '').toLowerCase().includes(term)));
}

function renderGlossOptions(state) {
  const savedOrderOptions = (state.orders || []).map((order) => order.glossType);
  const savedRuleOptions = (state.priceRules || []).map((rule) => rule.glossType);
  const options = [...new Set([...(state.glossOptions || []), ...savedOrderOptions, ...savedRuleOptions, '其他'].filter(Boolean))];
  state.glossOptions = options;
  ['glossType'].forEach((id) => {
    const select = $(id);
    if (!select) return;
    const current = select.value;
    select.innerHTML = '';
    options.forEach((opt) => {
      const o = document.createElement('option');
      o.value = opt;
      o.textContent = opt;
      select.append(o);
    });
    if (options.includes(current)) select.value = current;
  });
}

const rowSignatures = new WeakMap();
export function renderOrders(state, renderCustomerOptions) {
  if (document.documentElement?.classList.contains('is-order-dragging')) return;
  renderGlossOptions(state);
  renderCustomerOptions(state);
  renderOrderStatusOptions(state);
  renderOrderFilters(state);
  const settings = getOrderModuleSettings(state);
  const aiEnabled = settings.showAiTools !== false;
  $('aiOrderRecognizer')?.classList.toggle('hidden', !aiEnabled);
  $('aiCorrectionCenter')?.classList.toggle('hidden', !aiEnabled);
  if (aiEnabled) renderAiCorrectionCenter();
  const body = $('ordersTbody');
  const today = getTodayText();
  const tomorrow = new Date(Date.parse(today) + 86400000).toISOString().slice(0,10);
  const prior = new Map(Array.from(body.children, tr => [tr.dataset.edit, tr]));
  const move = pendingOrderMove; body.closest('table')?.classList.toggle('is-reordering', !!move); pendingOrderMove = null;

  const summary = $('ordersListSummary');
  if (state.orderPageStatus) {
    const failed = state.orderPageStatus === 'error';
    if (summary) summary.textContent = failed ? '工單清單尚未載入完成' : '正在載入工單清單…';
    body.innerHTML = failed
      ? '<tr class="orders-empty-row"><td colspan="5"><button type="button" class="btn" id="retryOrderPage">重新載入工單</button></td></tr>'
      : '<tr class="orders-empty-row"><td colspan="5" role="status">正在核對工單資料…</td></tr>';
    if (failed) $('retryOrderPage').onclick = () =>
      loadEntityPage('orders', 1, getOrderSearchKeyword()).catch(error => alert(error.message));
    return;
  }
  const visibleStatuses = new Set(getEnabledOrderStatuses(state));
  const keyword = getOrderSearchKeyword();
  const pending = state.outbox?.list('orders') || [];
  const pendingById = new Map(pending.map(job => [job.row.id, job]));
  const filtered = [...pending.map(job => job.row), ...sortedOrders(state).filter(row => !pendingById.has(row.id))]
    .filter((order) => visibleStatuses.has(order.status || '未完成'))
    .filter((order) => (state.orderStatusFilter === '全部' ? true : (order.status || '未完成') === state.orderStatusFilter))
    .filter((order) => matchesOrderSearch(order, keyword));

  if (summary) summary.textContent = `本頁顯示 ${filtered.length} 筆，共 ${state.pagination?.orders?.total ?? state.orders.length} 筆工單`;

  if (summary && pending.length) summary.textContent = `本頁顯示 ${filtered.length} 筆，待確認共 ${pending.length} 筆`;
  if (!filtered.length) {
    body.innerHTML = '<tr class="orders-empty-row"><td colspan="5">目前沒有符合條件的工單。</td></tr>';
    return;
  }

  filtered.forEach((order, index) => {
    const status = order.status || '未完成';
    const sent = status === '已送出';
    const completed = status === '已完成';
    const showSentAction = settings.quickActions?.['已送出'] !== false;
    const showDoneAction = settings.quickActions?.['已完成'] !== false;
    const due = status === '未完成' && order.orderDate && order.orderDate <= tomorrow
      ? order.orderDate < today ? '逾期' : order.orderDate === today ? '今天交貨' : '明天交貨' : '';
    const signature = JSON.stringify([due,order.orderNumber, order.itemName, order.billingCustomer, order.downstream,
      order.upstream, order.orderDate, status, showSentAction, showDoneAction, highlightedOrderId === order.id]);
    const old = prior.get(order.id);
    if (!move && old && rowSignatures.get(old) === signature && !pendingById.has(order.id)) {
      old.firstElementChild.textContent = String(index + 1);
      if (old !== body.children[index]) body.insertBefore(old, body.children[index] || null);
      return;
    }
    const tr = document.createElement('tr');
    if (!move) rowSignatures.set(tr, signature);
    const quickActions = [
      showSentAction
        ? `<button class="btn small order-sent-action" type="button" data-quick-status="已送出" data-id="${escapeHtml(order.id)}" ${sent ? 'disabled' : ''}>送出</button>`
        : '',
      showDoneAction
        ? `<button class="btn primary small" type="button" data-quick-status="已完成" data-id="${escapeHtml(order.id)}" ${completed || sent ? 'disabled' : ''}>${completed ? '已完成' : '完成'}</button>`
        : '',
    ].filter(Boolean).join('');
    const moveClass = move?.movedId === order.id ? (move.direction < 0 ? ' order-moving-up' : ' order-moving-down') : move?.displacedId === order.id ? (move.direction < 0 ? ' order-shifting-down' : ' order-shifting-up') : '';
    tr.className = `order-preview-row${moveClass}${highlightedOrderId === order.id ? ' is-just-completed' : ''}`;
    tr.dataset.edit = order.id;
    tr.title = "點一下編輯，連點兩下複製，第二下按住拖曳排序；長按 3 秒開啟刪除選項";
    tr.style.setProperty('--row-index', String(Math.min(index, 12)));
    tr.innerHTML = `
      <td data-label="序號" class="order-sequence">${index + 1}</td>
      <td data-label="工單單號" class="order-number-copy"><strong>${escapeHtml(order.orderNumber || '-')}</strong>${order.itemName ? `<div>${escapeHtml(order.itemName)}</div>` : ''}<div class="sub">${escapeHtml(order.billingCustomer || order.downstream || order.upstream || '-')}</div></td>
      <td data-label="交貨日期" class="order-preview-date"><strong>${escapeHtml(order.orderDate || '-')}</strong>${due ? `<div class="due-label" data-due="${due}">${due}</div>` : ''}</td>
      <td data-label="狀態" class="order-preview-status"><span class="order-status-badge" data-status="${escapeHtml(status)}">${escapeHtml(status)}</span></td>
      <td data-label="操作" class="order-row-actions">
        <div class="order-action-group">${quickActions}<button class="btn small ghost order-drag-handle" type="button" data-drag-order="${escapeHtml(order.id)}" aria-label="按住拖移工單">移動</button><button class="btn small ghost" type="button" data-order-menu="${escapeHtml(order.id)}" aria-label="工單選項">更多</button></div>
      </td>`;
    const job = pendingById.get(order.id);
    if (!job) {
      const select = document.createElement('input');
      select.type = 'checkbox';
      select.className = 'batch-select';
      select.setAttribute('aria-label', '選取工單 ' + (order.orderNumber || order.id));
      tr.querySelector('.order-number-copy').prepend(select);
    }
    if (job) {
      delete tr.dataset.edit;
      tr.dataset.pendingOrder = order.id;
      tr.title = '本機暫存，確認前無法操作';
      const check = document.createElement('button');
      check.type = 'button';
      check.className = 'btn small';
      check.textContent = job.status;
      check.onclick = () => state.outbox.open();
      tr.lastElementChild.replaceChildren(check);
    }
    body.insertBefore(tr, body.children[index] || null);
  });
  while (body.children?.length > filtered.length) body.lastElementChild.remove();

  if (highlightedOrderId) {
    const currentId = highlightedOrderId;
    window.setTimeout(() => {
      Array.from(document.querySelectorAll('tr[data-edit]'))
        .find((row) => row.dataset.edit === currentId)
        ?.classList.remove('is-just-completed');
      if (highlightedOrderId === currentId) highlightedOrderId = null;
    }, 1100);
  }
}

export function clearOrderForm() {
  if (!canLeaveOrderForm()) return false;
  openOrderFormVersion();
  resetPhotoFieldReview();
  $('orderForm').reset();
  $('orderId').value = '';
  $('orderUnitPrice').value = '';
  $('originalOrderMachine').value = '';
  $('originalPricingMode').value = '';
  $('actualCost').value = '';
  $('orderDate').value = getTodayText();
  $('sizeUnit').value = 'tai-inch';
  $('sizeNotation').value = '';
  $('machineType').value = '';
  $('sizeTaiInch').value = '';
  lastAutoPrice = 0;
  lastRecognizedOrder = null;
  $('reportAiCorrectionBtn')?.classList.add('hidden');
  document.querySelectorAll('.ai-review-required').forEach((input) => input.classList.remove('ai-review-required'));
  clearAiRecognitionReview();
  hideMissingCustomerPrompt();
  updateOrderSaveStatus();
  return true;
}

export function openOrderForEdit(state, orderId) {
  if (state.outbox?.has('orders', orderId)) { state.outbox.open(); return false; }
  const order = state.orders.find((o) => o.id === orderId);
  if (!order) return false;
  if (!canLeaveOrderForm()) return false;
  openOrderFormVersion(Number(order._updatedAt) || 0);
  resetPhotoFieldReview();
  clearAiRecognitionReview();
  lastRecognizedOrder = null;
  $('reportAiCorrectionBtn')?.classList.add('hidden');
  updateOrderSaveStatus();
  fillOrderForm(order);
  state.orderScreen = 'form';
  renderOrderScreen(state);
  updateOrderSmartHint(state);
  $('exportOrderBtn')?.classList.toggle('hidden', getOrderModuleSettings(state).showExport === false);
  return true;
}

function copyOrderAsNew(state, orderId) {
  const order = state.orders.find((item) => item.id === orderId);
  if (!order) return false;
  if (!clearOrderForm()) return false;
  $('orderNumber').value = '';
  $('orderItemName').value = order.itemName || '';
  $('orderUnitPrice').value = order.unitPrice ?? '';
  $('originalOrderMachine').value = order.machineType || 'BIG';
  $('originalPricingMode').value = order.pricingMode || '';
  $('orderDate').value = order.orderDate || getTodayText();
  $('billingCustomerInput').value = order.billingCustomer || '';
  $('upstreamInput').value = order.upstream || '';
  $('downstreamInput').value = order.downstream || '';
  $('orderAddress').value = order.address || '';
  $('sheetCountText').value = order.sheetCountText || (order.sheetCount ? String(order.sheetCount) : '');
  $('sheetCount').value = order.sheetCount || '';
  $('sizeNotation').value = order.sizeNotation || '';
  $('sizeLength').value = order.sizeLength || '';
  $('sizeWidth').value = order.sizeWidth || '';
  $('sizeUnit').value = order.sizeUnit || 'tai-inch';
  $('machineType').value = order.machineType || 'BIG';
  $('glossType').value = order.glossType || '';
  $('totalPrice').value = order.totalPrice || '';
  $('actualCost').value = '';
  $('orderStatus').value = '未完成';
  state.orderScreen = 'form';
  renderOrderScreen(state);
  updateTaiInchPreview();
  updateOrderSmartHint(state);
  $('orderNumber')?.focus();
  notifyOrderDraftChange();
  return true;
}

function applyRecognizedOrder(state, order, edited = new Map()) {
  const billingCustomer = order.billingCustomer || order.upstream || '';
  const fields = {
    orderNumber: order.orderNumber, orderItemName: order.itemName, orderDate: order.orderDate, billingCustomerInput: billingCustomer, upstreamInput: order.upstream,
    downstreamInput: order.downstream, orderAddress: order.address, sheetCountText: order.sheetCountText, sheetCount: order.sheetCount,
    sizeNotation: order.sizeNotation, sizeLength: order.sizeLength, sizeWidth: order.sizeWidth, sizeUnit: order.sizeUnit, machineType: order.machineType, totalPrice: order.totalPrice,
  };
  Object.entries(fields).forEach(([id, value]) => {
    if (value === '' || value === null || value === undefined || value === 0) return;
    const input = $(id);
    if (input && !edited.has(id)) input.value = String(value);
  });
  if (order.glossType && !edited.has('glossType')) {
    if (!state.glossOptions.includes(order.glossType)) state.glossOptions.push(order.glossType);
    renderGlossOptions(state);
    $('glossType').value = order.glossType;
  }
  resetPhotoFieldReview();
  const data = $('orderForm').dataset;
  const imageAddress = String(order.address || '').trim();
  const masterAddress = String(order.customerAddress || '').trim();
  if (imageAddress && masterAddress && imageAddress !== masterAddress) {
    data.photoAddress = imageAddress;
    data.masterAddress = masterAddress;
  }
  if (order.unrecognizedOrderDate && !edited.has('orderDate')) {
    data.invalidPhotoDate = order.unrecognizedOrderDate;
    if (!$('orderId').value && $('orderDate').value === getTodayText()) $('orderDate').value = '';
  }
  refreshPhotoFieldReview();
  const addressFilledFromCustomer = !edited.has('orderAddress') && syncAddressFromDownstream(state);
  updateTaiInchPreview();
  updateOrderSmartHint(state);
  lastRecognizedOrder = { ...order, orderDate: order.unrecognizedOrderDate || order.orderDate, address: $('orderAddress')?.value.trim() || '' };
  $('reportAiCorrectionBtn')?.classList.remove('hidden');
  document.querySelectorAll('.ai-review-required').forEach((input) => input.classList.remove('ai-review-required'));
  const fieldConfidence = order.fieldConfidence && typeof order.fieldConfidence === 'object' ? order.fieldConfidence : {};
  const reviewFields = new Set(Array.isArray(order.reviewFields) ? order.reviewFields : []);
  Object.entries(AI_RECOGNITION_FIELDS).forEach(([field, meta]) => {
    if (reviewFields.has(field) || Number(fieldConfidence[field] || 1) < 0.85) $(meta.input)?.classList.add('ai-review-required');
  });
  if (!reviewFields.size && Number(order.confidence || 0) < 0.8) {
    Object.values(AI_RECOGNITION_FIELDS).forEach(({ input }) => $(input)?.classList.add('ai-review-required'));
  }
  for (const [id, value] of edited) $(id).value = value;
  updateTaiInchPreview();
  renderAiRecognitionReview(order);
  notifyOrderDraftChange();
  return addressFilledFromCustomer;
}

function buildAiCorrections(state) {
  if (!lastRecognizedOrder) return {};
  const current = buildOrderFromForm(state);
  const changes = {};
  Object.keys(current).filter((key) => key !== 'status').forEach((key) => {
    const wrong = lastRecognizedOrder[key] ?? '';
    const correct = current[key] ?? '';
    if (String(wrong) !== String(correct)) changes[key] = { wrong, correct };
  });
  return changes;
}

async function reportAiCorrection(state) {
  const changes = buildAiCorrections(state);
  if (!Object.keys(changes).length) return alert('目前沒有發現你修改過的 AI 欄位。');
  const token = state.authToken;
  const generation = orderFormGeneration;
  const { confidence, documentLayout } = lastRecognizedOrder;
  const submitted = buildOrderFromForm(state);
  const current = () => token === state.authToken && generation === orderFormGeneration;
  try {
    const data = await writeApiJson('/api/orders/recognize/corrections', token, {
      changes, customerHint: $('billingCustomerInput')?.value.trim(), confidence, documentLayout,
    });
    if (!current()) return;
    lastRecognizedOrder = { ...submitted, confidence, documentLayout };
    $('reportAiCorrectionBtn')?.classList.toggle('hidden', !Object.keys(buildAiCorrections(state)).length);
    loadAiCorrections(state).catch(() => {});
    alert(`已記錄 ${data.savedFields} 個修正欄位，之後 AI 會參考這些案例。`);
  } catch (error) {
    if (current()) alert(`回報失敗：${error.message}`);
  }
}

let recognitionController;

function updateRecognitionResume(state) {
  $('resumeRecognitionBtn')?.classList.toggle('hidden', !getPendingRecognition(state));
}

async function recognizeOrderFromImage(state, resume = false) {
  const job = resume ? getPendingRecognition(state) : null;
  const file = $('aiOrderImage')?.files?.[0];
  if (resume && !job) { updateRecognitionResume(state); return alert('找不到可繼續的辨識工作，請重新選擇照片。'); }
  if (!resume && !file) return alert('請先拍照或選擇工單圖片。');
  const button = $('recognizeOrderBtn');
  const status = $('aiOrderStatus');
  const startedAt = performance.now();
  recognitionController?.abort();
  const controller = recognitionController = new AbortController();
  const generation = orderFormGeneration;
  const before = new Map(ORDER_ENTRY_FIELD_IDS.map(id => [id, $(id)?.value]));
  const customerHint = $('billingCustomerInput')?.value.trim();
  button.disabled = true;
  status.textContent = '正在提升文字對比並分區辨識，通常需要 15 至 40 秒…';
  clearAiRecognitionReview();
  try {
    const image = resume ? null : await prepareOrderImage(file);
    controller.signal.throwIfAborted();
    const order = await requestOrderRecognition(state, image, (message) => {
      if (generation === orderFormGeneration) status.textContent = message;
    }, controller.signal, customerHint, job ? { pending: true, recognitionId: job.recognitionId } : null);
    if (generation !== orderFormGeneration) return;
    controller.signal.throwIfAborted();
    const edited = new Map([...before].filter(([id, value]) => $(id) && $(id).value !== value)
      .map(([id]) => [id, $(id).value]));
    for (const group of [['sheetCountText','sheetCount'], ['sizeLength','sizeWidth','sizeUnit','sizeNotation','machineType'],
      ['downstreamInput','orderAddress'], ['billingCustomerInput','upstreamInput']]) {
      if (group.some(id => edited.has(id))) for (const id of group) if ($(id)) edited.set(id, $(id).value);
    }
    const pendingJob = getPendingRecognition(state);
    const addressFilledLocally = applyRecognizedOrder(state, order || {}, edited);
    if (pendingJob) clearRecognition(state, pendingJob.recognitionId);
    const addressFilledFromCustomer = order?.addressSource === 'customer-system' || addressFilledLocally;
    const confidence = Math.round(Number(order?.confidence || 0) * 100);
    const elapsedSeconds = ((performance.now() - startedAt) / 1000).toFixed(1);
    const notes = (order?.notes || []).filter(Boolean).join('；');
    const needsReview = Array.isArray(order?.reviewFields) && order.reviewFields.length;
    status.textContent = `識別完成，耗時 ${elapsedSeconds} 秒，信心度 ${confidence}%${addressFilledFromCustomer ? '。送貨地址已使用下游客戶系統地址。' : ''}${needsReview ? ' 已標示需要確認的欄位。' : ' 請確認表單後再儲存。'}${notes ? ` ${notes}` : ''}`;
    if (edited.size) status.textContent += ' 已保留辨識期間手動修改的欄位，請核對尺寸與金額。';
  } catch (err) {
    if (err.name === 'AbortError' || generation !== orderFormGeneration) return;
    status.textContent = `識別失敗：${err.message}`;
    alert(`AI 識別工單失敗：${err.message}`);
  } finally {
    button.disabled = false;
    updateRecognitionResume(state);
  }
}

export function cancelOrderRecognition() {
  recognitionController?.abort();
}

export function bindOrderEvents(state, saveState, renderAll) {
  bindOrderPersistence(state, {
    currentOrderFields, buildOrderFromForm, clearOrderForm, renderAll, updateTaiInchPreview,
    refreshForm() { updateTaiInchPreview(); updateOrderSmartHint(state); },
    resetPrice() { lastAutoPrice = 0; },
  });
  bindPhotoFieldReview();
  window.addEventListener('app:auth-changed', () => recognitionController?.abort());
  $('recognizeOrderBtn')?.addEventListener('click', () => recognizeOrderFromImage(state));
  $('resumeRecognitionBtn')?.addEventListener('click', () => recognizeOrderFromImage(state, true));
  window.addEventListener('app:auth-changed', () => updateRecognitionResume(state));
  updateRecognitionResume(state);
  $('reportAiCorrectionBtn')?.addEventListener('click', () => reportAiCorrection(state));
  $('aiRecognitionReview')?.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-ai-candidate-field]');
    if (!button) return;
    const meta = AI_RECOGNITION_FIELDS[button.dataset.aiCandidateField];
    const input = meta ? $(meta.input) : null;
    if (!input) return;
    input.value = button.dataset.aiCandidateValue || '';
    input.classList.remove('ai-review-required');
    updateOrderSmartHint(state);
    notifyOrderDraftChange();
    if (button.dataset.aiCandidateField !== 'downstream') return;
    const selected = input.value;
    const generation = orderFormGeneration;
    const address = $('orderAddress').value;
    try {
      const customers = await readCustomerDirectory(state, selected, {limit:2, exactName:true});
      if (orderFormGeneration !== generation || input.value !== selected || $('orderAddress').value !== address) return;
      const masterAddress = findCustomerByName({ customers }, selected)?.address;
      if (masterAddress && address && address !== masterAddress && address === lastRecognizedOrder?.address) {
        const data = $('orderForm').dataset;
        data.photoAddress = address;
        data.masterAddress = masterAddress;
        refreshPhotoFieldReview();
        notifyOrderDraftChange();
      } else if (syncAddressFromDownstream({ customers })) {
        updateOrderSmartHint(state);
        notifyOrderDraftChange();
      }
    } catch (error) {
      if (orderFormGeneration === generation && input.value === selected) alert(error.message);
    }
  });
  $('refreshAiCorrectionsBtn')?.addEventListener('click', () => loadAiCorrections(state).catch((err) => alert(`載入 AI 修正紀錄失敗：${err.message}`)));
  $('exportAiCorrectionsBtn')?.addEventListener('click', () => exportAiCorrections());
  const removeCorrection = createBusyAction();
  $('aiCorrectionsTbody')?.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-delete-ai-correction]');
    if (!btn) return;
    if (btn.disabled || !window.confirm('確定要刪除這筆 AI 修正紀錄嗎？')) return;
    return removeCorrection({ button: btn, task: async () => {
      const token = state.authToken;
      try {
        await requestApiJson(`/api/data/aiCorrections/${encodeURIComponent(btn.dataset.deleteAiCorrection)}`, {
          method: 'DELETE', requireOk: true, headers: { Authorization: `Bearer ${token || ''}` },
        });
        if (token === state.authToken) removeCorrectionRow(btn.dataset.deleteAiCorrection);
      } catch (error) {
        if (token === state.authToken) alert(`刪除失敗：${error.message}`);
      }
    } });
  });
  if (getOrderModuleSettings(state).showAiTools !== false) {
    loadAiCorrections(state).catch(() => renderAiCorrectionCenter());
  }
  bindOrderRowInteractions($('ordersTbody'), {
    orderById: id => state.orders.find(order => order.id === id),
    openOrder: id => openOrderForEdit(state, id),
    copyOrder: id => copyOrderAsNew(state, id),
    moveOrder,
    renderAll,
    removeOrder(id) {
      if (state.outbox?.has('orders', id)) return state.outbox.open();
      const index = state.orders.findIndex(order => order.id === id);
      if (index < 0) return;
      state.orders.splice(index, 1);
      saveState();
      renderAll();
    },
    async quickStatus(quickBtn) {
      if (state.outbox?.has('orders', quickBtn.dataset.id)) return state.outbox.open();
      const order = state.orders.find(row => row.id === quickBtn.dataset.id);
      if (!order || order.status === '已送出') return;
      const shouldPrint = quickBtn.dataset.quickStatus === '已完成' && order.status !== '已完成';
      const status = quickBtn.dataset.quickStatus;
      const win = shouldPrint ? window.open('', '_blank', 'width=900,height=760') : null;
      if (win) win.document.body.textContent = '正在確認完工，確認後自動列印…';
      // The reusable list row must be rebuilt on a failed write too.
      rowSignatures.delete(quickBtn.closest('tr'));
      quickBtn.disabled = true;
      quickBtn.textContent = '儲存中…';
      try {
        const result = await saveOrderConfirmed({ ...order, status, updatedAt: new Date().toISOString() }, order._updatedAt);
        highlightedOrderId = order.id;
        if (shouldPrint) openOrderExportWindowFromModule(result.order, win);
      } catch (error) {
        win?.close();
        alert(error.uncertain ? '儲存結果待確認，請重新查詢工單狀態。' : error.message);
      } finally {
        renderAll();
      }
    },
  });

  $('clearOrderBtn')?.addEventListener('click', () => { clearOrderForm(); updateTaiInchPreview(); updateOrderSmartHint(state); });
  bindOrderEnterNavigation();
  const batch = $('batchMode'), run = $('batchRun'), action = $('batchAction'), report = $('batchResult');
  function setBatch(enabled) {
    $('ordersTbody')?.classList.toggle('selecting', enabled);
    for (const el of document.querySelectorAll('.batch-select')) el.checked = false;
    batch.textContent = enabled ? '取消選取' : '批次選取';
    action.hidden = run.hidden = !enabled;
    report.textContent = '';
  }
  batch.onclick = () => setBatch(run.hidden);
  window.addEventListener('app:auth-changed', () => setBatch(false));
  run.onclick = async () => {
    if (run.disabled) return;
    const rows = [...document.querySelectorAll('#ordersTbody.selecting .batch-select:checked')]
      .map(el => state.orders.find(r => r.id === el.closest('tr').dataset.edit)).filter(Boolean);
    if (!rows.length) return alert('請先勾選工單。');
    const status = action.value;
    const settings = getOrderModuleSettings(state);
    if (status === '列印') {
      if (settings.showExport === false) return alert('目前停用列印。');
      return openOrderExportWindowFromModule(rows);
    }
    if (settings.quickActions?.[status] === false || !getEnabledOrderStatuses(state).includes(status)) return alert('目前停用這項操作。');
    if (rows.some(row=> row.status === '已送出' || row.status === status || state.outbox?.has('orders',row.id)))
      return alert('選取的工單包含已送出、狀態相同或等待儲存的工單，請重新選取。');
    if (!confirm('將以下 ' + rows.length + ' 張工單改為「' + status + '」？\n' + rows.map(r=>r.orderNumber).join('、'))) return;
    if (rows.length > 200) return alert('一次最多更新 200 張工單。');
    if (rows.some(row => !Number.isSafeInteger(row._updatedAt) || row._updatedAt <= 0))
      return alert('工單版本不完整，請重新載入。');
    const token = state.authToken;
    run.disabled = batch.disabled = action.disabled = true;
    report.textContent = '正在確認整批交易…';
    try {
      const result = await writeApiJson('/api/orders/batch-status', token, {
        orderIds: rows.map(row => row.id),
        expectedVersions: Object.fromEntries(rows.map(row => [row.id, row._updatedAt])),
        status,
      }, { timeout: 60000 });
      if (token !== state.authToken) return;
      if (result.updated !== rows.length) throw new Error('批次結果不完整，請重新核對工單。');
      report.textContent = '已確認整批 ' + result.updated + ' 筆。';
      await pullServerState();
      if (token === state.authToken) {
        await loadEntityPage('orders', 1, state.pagination?.orders?.query || '');
      }
    } catch (error) {
      if (token === state.authToken) {
        report.textContent = error.httpStatus && error.httpStatus < 500
          ? '批次未更新：' + error.message
          : '批次結果或清單同步待確認，請重新核對工單，勿直接重試。';
        await pullServerState();
      }
    } finally { run.disabled = batch.disabled = action.disabled = false; }
  };
  $('orderHelpers').onclick = () => { $('entryHelpers').hidden = !$('entryHelpers').hidden; };
  const templates = new Map();
  const templateList = $('templateList'), helpers = $('entryHelpers'), helperResult = $('helperResult');
  const templateFields = ['billingCustomerInput','upstreamInput','downstreamInput','orderAddress','sizeLength','sizeWidth','sizeUnit','glossType'];
  $('saveTemplate').onclick = () => {
    const name = prompt('範本名稱')?.trim();
    if (!name) return;
    if (templates.has(name) && !confirm('更新同名範本？')) return;
    if (!templates.has(name)) $('templateList').add(new Option(name, name));
    templates.set(name, templateFields.map(id => [id,$(id).value]));
    $('templateList').value = name;
  };
  $('useTemplate').onclick = () => {
    const values = templates.get($('templateList').value);
    if (!values || $('orderId').value || !confirm('取代目前客戶、地址、尺寸和上光種類？')) return;
    for (const [id,value] of values) $(id).value = value;
    $('machineType').value = '';
    updateTaiInchPreview(); updateOrderSmartHint(state); notifyOrderDraftChange();
  };
  $('compareQuotes').onclick = () => {
    const order = buildOrderFromForm(state);
    const prices = state.glossOptions.map(glossType => {
      const quote = calculateOrderQuote(state, {...order,glossType});
      return quote?.finalPrice ? glossType + ' NT$ ' + quote.finalPrice : '';
    }).filter(Boolean);
    $('helperResult').textContent = prices.join(' ｜ ') || '請先填寫尺寸和計算張數，並確認報價規則。';
  };
  $('suggestOrder').onclick = () => {
    const buyer = $('billingCustomerInput').value.trim();
    const counts = new Map();
    for (const row of state.orders) {
      if (!buyer || row.billingCustomer !== buyer || !row.glossType) continue;
      const key = row.glossType + ' · ' + (row.downstream || '') + ' · ' + (row.address || '');
      counts.set(key,(counts.get(key)||0)+1);
    }
    const first = [...counts].sort((a,b)=>b[1]-a[1])[0];
    $('helperResult').textContent = first ? '目前載入的工單中最常用（' + first[1] + ' 筆）' + first[0] : '目前載入的工單沒有此客戶紀錄。';
  };
  $('orderForm').addEventListener('input', () => { $('helperResult').textContent = ''; });
  window.addEventListener('app:auth-changed', () => {
    templates.clear(); templateList.replaceChildren(); helpers.hidden = true;
    helperResult.textContent = '';
  });
  const tools = document.querySelectorAll('.entry-head [aria-controls]');
  function toggleTool(button, expanded) {
    button.setAttribute('aria-expanded', String(expanded));
    if (button.getAttribute('aria-controls') === 'carryOptions') $('carryOptions').hidden = !expanded;
  }
  for (const button of tools) button.addEventListener('click', () => {
    toggleTool(button, button.getAttribute('aria-expanded') !== 'true');
  });
  window.addEventListener('app:auth-changed', () => {
    for (const button of tools) toggleTool(button, false);
    for (const input of document.querySelectorAll('#carryOptions input')) input.checked = input.defaultChecked;
  });

  ['sizeLength', 'sizeWidth', 'sizeUnit', 'machineType'].forEach((id) => {
    $(id)?.addEventListener('input', () => { updateTaiInchPreview(); updateOrderSmartHint(state); });
    $(id)?.addEventListener('change', () => { updateTaiInchPreview(); updateOrderSmartHint(state); });
  });
  $('sizeNotation')?.addEventListener('change', () => { applySizeNotation(state, updateTaiInchPreview); updateOrderSmartHint(state); });
  $('sizeNotation')?.addEventListener('blur', () => {
    const before = orderFormFingerprint();
    if (applySizeNotation(state, updateTaiInchPreview)) updateOrderSmartHint(state);
    if (orderFormFingerprint() !== before) notifyOrderDraftChange();
  });
  updateTaiInchPreview();

  $('downstreamInput')?.addEventListener('change', () => { syncAddressFromDownstream(state); updateOrderSmartHint(state); });
  $('downstreamInput')?.addEventListener('blur', () => {
    const before = orderFormFingerprint();
    if (syncAddressFromDownstream(state)) updateOrderSmartHint(state);
    if (orderFormFingerprint() !== before) notifyOrderDraftChange();
  });
  $('downstreamInput')?.addEventListener('input', () => updateOrderSmartHint(state));
  $('billingCustomerInput')?.addEventListener('input', () => updateOrderSmartHint(state));
  $('billingCustomerInput')?.addEventListener('change', () => updateOrderSmartHint(state));
  $('upstreamInput')?.addEventListener('input', () => updateOrderSmartHint(state));
  bindMissingCustomerEvents(state, saveRecordConfirmed, renderAll);
  $('sheetCount')?.addEventListener('input', () => updateOrderSmartHint(state));
  $('glossType')?.addEventListener('change', () => updateOrderSmartHint(state));
  $('exportOrderBtn')?.addEventListener('click', () => {
    if (!$('orderAddress').reportValidity() || !$('orderDate').reportValidity()) return;
    openOrderExportWindowFromModule(buildOrderFromForm(state));
  });

  $('priceRuleForm')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const customer = $('priceRuleCustomer')?.value.trim() || '';
    let rules = buildPriceRulesFromForm();
    if (!customer) return alert('請先選擇或輸入客人。');
    if (!rules.some(isCustomerTierPriceRule)) return alert('請至少填一個客人專屬價格。');
    const customerKey = customer.toLowerCase();
    const matches = item => String(item.customer || '').trim().toLowerCase() === customerKey && isCustomerPricingConfigRule(item);
    const ruleKey = item => JSON.stringify([item.priceScope, item.machineType, item.glossType]);
    const previous = new Map(state.priceRules.filter(matches).map(item => [ruleKey(item), item]));
    rules = rules.map(rule => {
      const old = previous.get(ruleKey(rule));
      if (!old) return rule;
      const changed = Object.keys(rule).some(key => !['id','updatedAt'].includes(key)
        && JSON.stringify(old[key]) !== JSON.stringify(rule[key]));
      return changed ? {...old, ...rule, id: old.id} : old;
    });
    state.priceRules = state.priceRules.filter(item => !matches(item));
    state.priceRules.unshift(...rules);
    clearPriceRuleForm(state);
    saveState();
    renderAll();
  });

  $('priceRuleForm')?.addEventListener('input', () => updatePriceRuleFormulaPreview(state));
  $('priceRuleForm')?.addEventListener('change', () => updatePriceRuleFormulaPreview(state));
  $('priceRuleCustomer')?.addEventListener('input', () => {
    renderPriceRuleCustomerMatches(state);
    fillPriceMatrixFromCustomer(state, $('priceRuleCustomer')?.value || '');
    updatePriceRuleFormulaPreview(state);
  });
  $('priceRuleCustomerMatches')?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-price-rule-customer]');
    if (!btn) return;
    $('priceRuleCustomer').value = btn.dataset.priceRuleCustomer || '';
    $('priceRuleCustomerMatches').innerHTML = '';
    fillPriceMatrixFromCustomer(state, $('priceRuleCustomer')?.value || '');
    updatePriceRuleFormulaPreview(state);
  });
  $('clearPriceRuleBtn')?.addEventListener('click', () => {
    clearPriceRuleForm(state);
    renderPriceRuleCustomerMatches(state);
  });
  $('priceRulesTbody')?.addEventListener('click', (e) => {
    const edit = e.target.closest('[data-edit-price-rule]');
    const remove = e.target.closest('[data-delete-price-rule]');
    const id = edit?.dataset.editPriceRule || remove?.dataset.deletePriceRule || '';
    if (!id) return;
    const rule = state.priceRules.find((item) => item.id === id);
    if (!rule) return;
    if (edit) {
      $('priceRuleId').value = rule.id || '';
      $('priceRuleCustomer').value = rule.customer || '';
      fillPriceMatrixFromCustomer(state, rule.customer || '');
      renderPriceRuleCustomerMatches(state);
      updatePriceRuleFormulaPreview(state);
      $('priceRuleCustomer')?.focus();
      return;
    }
    if (remove && window.confirm('確定刪除這筆客人價格嗎？')) {
      state.priceRules = state.priceRules.filter((item) => item.id !== id);
      saveState();
      renderAll();
    }
  });

  updateOrderSmartHint(state);
  $('exportOrderBtn')?.classList.toggle('hidden', getOrderModuleSettings(state).showExport === false);

  $('startBlankOrder').addEventListener('click', () => {
    if (!clearOrderForm()) return;
    state.orderScreen = 'form';
    renderOrderScreen(state);
    $('orderNumber').focus();
  });
  document.querySelectorAll('[data-order-screen]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.id === 'openPriceRulesFromOrderBtn') {
        populatePriceRuleFromOrder(state);
      }
      state.orderScreen = btn.dataset.orderScreen;
      renderOrderScreen(state);
    });
  });

  $('orderStatusFilters')?.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-status-filter]');
    if (!btn) return;
    state.orderStatusFilter = btn.dataset.statusFilter;
    renderAll();
    loadEntityPage('orders', 1, getOrderSearchKeyword()).catch(error => alert(error.message));
  });

  $('orderSearch')?.addEventListener('input', () => renderAll());
  $('orderSearch')?.addEventListener('change', () => renderAll());
}
