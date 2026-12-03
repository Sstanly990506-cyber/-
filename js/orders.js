import { readCustomerDirectory } from './customer-directory.js?v=20261203-code-improvements-1';
import { createOrderDragPreview } from './orders-drag.js?v=20261016-drag-preview-1';
import { bindOrderDeleteHold } from './orders-delete-hold.js?v=20261017-mobile-delete-1';
import { $, getTodayText } from './shared.js?v=20261126-workflow-1';
import { renderAiCorrectionCenter, loadAiCorrections, exportAiCorrections } from './orders-ai-corrections.js?v=20261114-ai-corrections-1';
import { loadEntityPage, syncOrderToReceivables, moveOrder, saveRecordConfirmed, saveOrderConfirmed, verifyOrderSave, readOrderForReview, acceptReviewedOrder } from './store.js?v=20261203-code-improvements-1';
import { calculateOrderQuote, classifyOrderPricingTier, coatingTypeCode, normalizeCustomerTierBounds, normalizePricingTier, toTaiInch } from './pricing.js';
import { applySizeNotation } from './size-notation.js?v=20261016-concise-ui-1';
import { COATING_LABELS, formatRuleSize, isCustomerPricingConfigRule, isCustomerTierPriceRule, pricingTierLabel } from './orders-pricing.js';
import { openOrderExportWindow as openOrderExportWindowFromModule } from './orders-export.js?v=20261126-workflow-1';
import { AI_RECOGNITION_FIELDS, clearAiRecognitionReview, prepareOrderImage, renderAiRecognitionReview } from './orders-ai.js?v=20260714-ai-precision-1';
import { requestOrderRecognition } from './orders-ai-request.js?v=20261203-code-improvements-1';
import { bindMissingCustomerEvents, hideMissingCustomerPrompt } from './orders-customers.js?v=20261203-code-improvements-1';
import { createOrderDraftVault } from './order-drafts.js?v=20261126-workflow-1';
import { renderOrderReview, selectedOrderFields, fillReviewedFields, preserveReviewedFields } from './order-review.js?v=20261126-workflow-1';

let activeReview = null;

function closeOrderReview() {
  activeReview = null;
  const panel = $('orderReviewPanel');
  if (panel) {
    panel.hidden = true;
    panel.querySelector('[data-order-review-fields]').replaceChildren();
  }
}

function currentOrderFields(state) {
  const reviewed = $('orderForm').dataset.reviewedFields;
  return preserveReviewedFields(buildOrderFromForm(state), reviewed ? JSON.parse(reviewed) : null);
}

let lastRecognizedOrder = null;
let lastAutoPrice = 0;
let highlightedOrderId = null;
let pendingOrderMove = null;
let orderFormGeneration = 0;
let orderSaveInFlight = false;
let orderDraftVault = null;
let unprotectedOrderForm = false;
let draftProtectionPending = false;

function canLeaveOrderForm() {
  if (!unprotectedOrderForm) return true;
  alert(draftProtectionPending
    ? '草稿正在保存，請稍候再切換或清空。工單列表仍可查看和移動。'
    : '此裝置目前無法保存工單草稿，為避免資料遺失，請先完成儲存並保留此畫面。工單列表仍可查看和移動。');
  return false;
}

function notifyOrderDraftChange() {
  $('orderForm')?.dispatchEvent(new CustomEvent('order:draft-change'));
}

function updateOrderSaveStatus(message = '') {
  const form = $('orderForm');
  const blocked = form?.dataset.saveBlocked;
  const status = $('orderSaveStatus');
  if (status) status.textContent = message || (blocked === 'uncertain'
    ? '儲存結果尚未確認。資料已保留，請先核對儲存結果，勿重新建立同一張工單。'
    : blocked === 'conflict' ? '這張工單已有其他修改，請保留目前內容並核對最新資料。' : '');
  const saveButton = $('saveOrderBtn');
  if (saveButton) {
    saveButton.disabled = orderSaveInFlight || !!blocked;
    saveButton.textContent = orderSaveInFlight ? '儲存中…' : '儲存工單';
  }
  const verifyButton = $('orderVerifySaveBtn');
  verifyButton?.classList.toggle('hidden', !blocked);
  if (verifyButton) verifyButton.textContent = blocked === 'conflict' ? '比對最新工單' : '核對儲存結果';
  if (verifyButton) verifyButton.disabled = orderSaveInFlight;
}

function orderFormFingerprint() {
  return JSON.stringify(Array.from($('orderForm').elements)
    .filter(element => element.id && !['button', 'submit', 'file'].includes(element.type))
    .map(element => [element.id, element.value, element.checked]));
}

// Called before logout while the current account's encryption key is available.
export async function prepareOrderLogout() {
  const hasContent = !!orderDraftVault?.revision() || ['orderId', 'orderNumber', 'orderItemName', 'billingCustomerInput', 'upstreamInput', 'downstreamInput', 'orderAddress', 'sheetCountText', 'sheetCount', 'sizeNotation', 'sizeLength', 'sizeWidth', 'totalPrice', 'actualCost', 'orderUnitPrice']
    .some(id => String($(id)?.value || '').trim());
  if (!hasContent && !$('orderForm')?.dataset.saveBlocked) return true;
  notifyOrderDraftChange();
  const revision = orderDraftVault?.revision();
  try {
    const saved = !!await orderDraftVault?.flush(revision);
    unprotectedOrderForm = !saved;
    return saved;
  } catch {
    unprotectedOrderForm = true;
    return false;
  }
}

// Always clear the shared DOM at an account boundary. Detached encrypted drafts
// belong to the previous account and remain available only to that account.
export function resetOrderFormForAccountChange() {
  unprotectedOrderForm = false;
  draftProtectionPending = false;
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
  const controls = ORDER_ENTRY_FIELD_IDS.map((id) => $(id)).filter(Boolean);
  controls.forEach((control, index) => {
    control.enterKeyHint = index === controls.length - 1 ? 'done' : 'next';
    control.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      const next = controls[index + 1] || $('saveOrderBtn');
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
function syncAddressFromDownstream(state, onlyWhenEmpty = false) {
  const downstream = $('downstreamInput')?.value || '';
  const customer = findCustomerByName(state, downstream);
  if (!customer?.address || (onlyWhenEmpty && $('orderAddress')?.value.trim())) return false;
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
  const downstream = $('downstreamInput').value.trim();
  const glossType = $('glossType').value || '';
  const sheetCount = Number($('sheetCount').value || 0);
  const area = Number($('sizeLength').value || 0) * Number($('sizeWidth').value || 0);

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

  const candidates = state.orders.filter((o) => {
    if (editingId && o.id === editingId) return false;
    if (Number(o.totalPrice || 0) <= 0 || Number(o.sheetCount || 0) <= 0) return false;
    if (glossType && o.glossType !== glossType) return false;
    if (billingCustomer && (o.billingCustomer || '') !== billingCustomer) return false;
    if (!billingCustomer && downstream && o.downstream !== downstream) return false;
    return true;
  });

  if (!candidates.length) return null;

  const avgPerSheet = candidates.reduce((sum, o) => sum + Number(o.totalPrice || 0) / Number(o.sheetCount || 1), 0) / candidates.length;
  const estBySheet = sheetCount > 0 ? Math.round(avgPerSheet * sheetCount) : null;
  const avgArea = candidates.reduce((sum, o) => sum + Number(o.sizeLength || 0) * Number(o.sizeWidth || 0), 0) / candidates.length;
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
  if (!suggestion || !suggestion.estimated) {
    hint.textContent = '';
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
    const basis = $('billingCustomerInput')?.value.trim() ? '同一個客人' : '相近工單';
    hint.textContent = `智能估價：使用 ${suggestion.candidates} 筆${basis}相近尺寸紀錄，預估總價約 NT$ ${suggestion.estimated.toLocaleString()}，平均每張 ${suggestion.avgPerSheet.toLocaleString()}。`;
  }
  const currentPrice = Number($('totalPrice').value || 0);
  if (!$('orderForm').dataset.reviewedFields && (!currentPrice || currentPrice === lastAutoPrice)) {
    $('totalPrice').value = String(suggestion.estimated);
    lastAutoPrice = suggestion.estimated;
  }
}

function clearPriceMatrix() {
  document.querySelectorAll('#priceRuleMatrix input[data-price-tier][data-price-coating]').forEach((input) => { input.value = ''; });
}

function defaultPriceBounds(state) {
  return normalizeCustomerTierBounds({}, state.settings?.moduleInternals?.orders?.pricingRules);
}

function clearPriceBounds(state) {
  fillPriceBounds(defaultPriceBounds(state));
}

function customerBoundsRule(state, customerName) {
  const customer = String(customerName || '').trim().toLowerCase();
  if (!customer) return null;
  return (state.priceRules || []).find((rule) => (
    rule?.priceScope === 'customer-tier-bounds'
    && String(rule.customer || '').trim().toLowerCase() === customer
  ));
}

function fillPriceBounds(bounds) {
  const normalized = normalizeCustomerTierBounds(bounds);
  document.querySelectorAll('#priceRuleBounds input[data-price-bound-tier][data-price-bound-edge]').forEach((input) => {
    const tier = input.dataset.priceBoundTier;
    const edge = input.dataset.priceBoundEdge;
    input.value = normalized?.[tier]?.[edge] ?? '';
  });
}

function matrixRulesForCustomer(state, customerName) {
  const customer = String(customerName || '').trim().toLowerCase();
  if (!customer) return [];
  return (state.priceRules || []).filter((rule) => String(rule.customer || '').trim().toLowerCase() === customer && isCustomerTierPriceRule(rule));
}

function fillPriceMatrixFromCustomer(state, customerName) {
  clearPriceMatrix();
  fillPriceBounds(customerBoundsRule(state, customerName)?.tierBounds || defaultPriceBounds(state));
  const rules = matrixRulesForCustomer(state, customerName);
  rules.forEach((rule) => {
    const coating = coatingTypeCode(rule.glossType);
    const tier = normalizePricingTier(rule.machineType);
    const input = document.querySelector(`#priceRuleMatrix input[data-price-tier="${tier}"][data-price-coating="${coating}"]`);
    if (input) input.value = rule.unitPrice || '';
  });
  const note = rules.find((rule) => rule.note)?.note || '';
  if ($('priceRuleNote')) $('priceRuleNote').value = note;
}

function clearPriceRuleForm(state) {
  $('priceRuleForm')?.reset();
  if ($('priceRuleId')) $('priceRuleId').value = '';
  clearPriceMatrix();
  clearPriceBounds(state);
}

function populatePriceRuleFromOrder(state) {
  const customer = $('billingCustomerInput')?.value.trim() || '';
  $('priceRuleCustomer').value = customer;
  fillPriceMatrixFromCustomer(state, customer);
}

function updatePriceRuleFormulaPreview(state) {
  const pricing = state.settings?.moduleInternals?.orders?.pricingRules || {};
  const divisor = Number(pricing.divisor || 4680);
  const formula = $('priceRuleFormulaText');
  if (formula) formula.textContent = `先用天／地門檻判斷小台、常規或大台；大台/常規＝天台吋 × 地台吋 × 張數 × 元／令 ÷（${divisor.toLocaleString()} × 100）；小台＝張數 × 單張價。`;

  const quantity = Number($('sheetCount')?.value || 0);
  const previewState = {
    ...state,
    priceRules: buildPriceRulesFromForm(),
  };
  const quote = calculateOrderQuote(previewState, {
    billingCustomer: $('priceRuleCustomer')?.value.trim() || '',
    glossType: $('glossType')?.value || '',
    sizeLength: $('sizeLength')?.value,
    sizeWidth: $('sizeWidth')?.value,
    sizeUnit: $('sizeUnit')?.value || 'tai-inch',
    machineType: $('machineType')?.value || '',
    sheetCount: quantity,
  });
  $('priceRuleCalculatedPrice').textContent = quote ? `NT$ ${quote.calculatedPrice.toLocaleString()}` : '請輸入完整資料';
  $('priceRuleFinalPrice').textContent = quote ? `NT$ ${quote.finalPrice.toLocaleString()}` : '請輸入完整資料';
  if ($('priceRuleFormulaNote')) {
    $('priceRuleFormulaNote').textContent = quote
      ? `張數 ${quantity.toLocaleString()}，${pricingTierLabel(quote.pricingTier)} ${quote.pricingMode === 'sheet' ? '單張價' : '元／令'} ${quote.unitPrice.toLocaleString()}${quote.minimumApplied ? '，已套用最低收費' : ''}。`
      : '請先在新增工單填入計算張數，並補齊客人、品項、尺寸與單價。';
  }
}

function buildPriceRulesFromForm() {
  const customer = $('priceRuleCustomer')?.value.trim() || '';
  const note = $('priceRuleNote')?.value.trim() || '';
  const updatedAt = new Date().toLocaleString();
  const tierBounds = {};
  document.querySelectorAll('#priceRuleBounds input[data-price-bound-tier][data-price-bound-edge]').forEach((input) => {
    const tier = input.dataset.priceBoundTier;
    const edge = input.dataset.priceBoundEdge;
    if (!tierBounds[tier]) tierBounds[tier] = {};
    tierBounds[tier][edge] = Number(input.value || 0);
  });
  const boundsRule = {
    id: crypto.randomUUID(),
    customer,
    glossType: '',
    machineType: 'ANY',
    pricingMode: 'formula',
    priceScope: 'customer-tier-bounds',
    tierBounds: normalizeCustomerTierBounds(tierBounds),
    note,
    updatedAt,
  };
  const matrixRules = [...document.querySelectorAll('#priceRuleMatrix input[data-price-tier][data-price-coating]')]
    .map((input) => ({
      tier: input.dataset.priceTier,
      coating: input.dataset.priceCoating,
      unitPrice: Number(input.value || 0),
    }))
    .filter((item) => item.unitPrice > 0)
    .map((item) => ({
      id: crypto.randomUUID(),
      customer,
      glossType: COATING_LABELS[item.coating] || item.coating,
      sizeLength: 0,
      sizeWidth: 0,
      sizeUnit: 'tai-inch',
      sizeLengthTai: 0,
      sizeWidthTai: 0,
      machineType: item.tier,
      pricingMode: 'formula',
      priceScope: 'customer-tier',
      unitPrice: item.unitPrice,
      note,
      updatedAt,
    }));
  return [boundsRule, ...matrixRules];
}

function renderPriceRules(state) {
  const body = $('priceRulesTbody');
  if (!body) return;
  const rows = [...(state.priceRules || [])]
    .filter((rule) => rule?.priceScope !== 'customer-tier-bounds')
    .sort((a, b) => String(a.customer || '').localeCompare(String(b.customer || ''), 'zh-Hant'));
  body.innerHTML = rows.length ? rows.map((rule) => `
    <tr>
      <td>${escapeHtml(rule.customer || '-')}</td>
      <td>${escapeHtml(rule.glossType || '不限')}</td>
      <td>${escapeHtml(formatRuleSize(rule))}</td>
      <td>${rule.machineType === 'ANY' ? '全部' : pricingTierLabel(rule.machineType)}</td>
      <td>${rule.machineType === 'SMALL' ? '單張價' : '元／令'} NT$ ${Number(rule.unitPrice || 0).toLocaleString()}</td>
      <td>
        <button class="btn small" type="button" data-edit-price-rule="${escapeHtml(rule.id)}">編輯</button>
        <button class="btn small ghost" type="button" data-delete-price-rule="${escapeHtml(rule.id)}">刪除</button>
      </td>
    </tr>`).join('') : '<tr><td colspan="6">尚未建立客人價格。</td></tr>';
}

function getPriceRuleCustomerMatches(state) {
  const keyword = ($('priceRuleCustomer')?.value || '').trim().toLowerCase();
  if (!keyword) return [];
  return (state.customers || [])
    .filter((customer) => customer.active !== false)
    .filter((customer) => [customer.name, customer.taxId, customer.phone, customer.address]
      .some((value) => String(value || '').toLowerCase().includes(keyword)))
    .sort((a, b) => {
      const aName = String(a.name || '').toLowerCase();
      const bName = String(b.name || '').toLowerCase();
      return Number(!aName.startsWith(keyword)) - Number(!bName.startsWith(keyword))
        || aName.localeCompare(bName, 'zh-Hant');
    })
    .slice(0, 8);
}

function renderPriceRuleCustomerMatches(state) {
  const box = $('priceRuleCustomerMatches');
  if (!box) return;
  const matches = getPriceRuleCustomerMatches(state);
  box.innerHTML = matches.length ? matches.map((customer) => `
    <button class="btn small customer-match-btn" type="button" data-price-rule-customer="${escapeHtml(customer.name || '')}">
      ${escapeHtml(customer.name || '-')}
      ${customer.taxId ? `<span>${escapeHtml(customer.taxId)}</span>` : ''}
    </button>`).join('') : '';
}

function buildOrderFromForm(state) {
  const sheetCount = Number($('sheetCount').value || 0);
  const billingCustomer = $('billingCustomerInput')?.value.trim() || '';
  const order = {
    orderNumber: $('orderNumber').value.trim(),
    itemName: $('orderItemName').value.trim(),
    orderDate: $('orderDate').value,
    billingCustomer,
    upstream: $('upstreamInput')?.value.trim() || '',
    downstream: $('downstreamInput').value.trim(),
    address: $('orderAddress').value.trim(),
    sheetCount,
    sheetCountText: $('sheetCountText').value.trim() || (sheetCount ? String(sheetCount) : ''),
    sizeNotation: $('sizeNotation').value.trim(),
    sizeLength: Number($('sizeLength').value || 0),
    sizeWidth: Number($('sizeWidth').value || 0),
    sizeUnit: $('sizeUnit').value || 'mm',
    machineType: getSelectedPricingTier(state),
    glossType: $('glossType').value || '',
    actualCost: $('actualCost').value === '' ? null : Number($('actualCost').value),
    totalPrice: Number($('totalPrice').value || 0),
    status: $('orderStatus').value || getEnabledOrderStatuses(state)[0],
  };
  const quote = calculateOrderQuote(state, order);
  const enteredPrice = $('orderUnitPrice').value;
  const existing = state.orders.find(row => row.id === $('orderId').value);
  order.unitPrice = enteredPrice !== '' ? Number(enteredPrice) : existing ? null : quote?.unitPrice ?? null;
  order.pricingMode = existing?.pricingMode || quote?.pricingMode || (order.machineType === 'SMALL' ? 'sheet' : 'ream');
  return order;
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

  const hasForm = !!$('orderId').value || !!orderDraftVault?.revision();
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
  return [
    order.orderNumber,
    order.itemName,
    order.orderDate,
    order.billingCustomer,
    order.upstream,
    order.downstream,
    order.address,
    order.status,
    order.updatedAt,
  ].some((value) => String(value || '').toLowerCase().includes(keyword));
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
  body.innerHTML = '';
  const move = pendingOrderMove; body.closest('table')?.classList.toggle('is-reordering', !!move); pendingOrderMove = null;

  const visibleStatuses = new Set(getEnabledOrderStatuses(state));
  const keyword = getOrderSearchKeyword();
  const filtered = sortedOrders(state)
    .filter((order) => visibleStatuses.has(order.status || '未完成'))
    .filter((order) => (state.orderStatusFilter === '全部' ? true : (order.status || '未完成') === state.orderStatusFilter))
    .filter((order) => matchesOrderSearch(order, keyword));

  const summary = $('ordersListSummary');
  if (summary) summary.textContent = `本頁顯示 ${filtered.length} 筆，共 ${state.pagination?.orders?.total ?? state.orders.length} 筆工單`;

  if (!filtered.length) {
    body.innerHTML = '<tr class="orders-empty-row"><td colspan="5">目前沒有符合條件的工單。</td></tr>';
    return;
  }

  filtered.forEach((order, index) => {
    const tr = document.createElement('tr');
    const status = order.status || '未完成';
    const sent = status === '已送出';
    const completed = status === '已完成';
    const showSentAction = settings.quickActions?.['已送出'] !== false;
    const showDoneAction = settings.quickActions?.['已完成'] !== false;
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
      <td data-label="交貨日期" class="order-preview-date"><strong>${escapeHtml(order.orderDate || '-')}</strong></td>
      <td data-label="狀態" class="order-preview-status"><span class="order-status-badge" data-status="${escapeHtml(status)}">${escapeHtml(status)}</span></td>
      <td data-label="操作" class="order-row-actions">
        <div class="order-action-group">${quickActions}<button class="btn small ghost order-drag-handle" type="button" data-drag-order="${escapeHtml(order.id)}" aria-label="按住拖移工單">移動</button><button class="btn small ghost" type="button" data-order-menu="${escapeHtml(order.id)}" aria-label="工單選項">更多</button></div>
      </td>`;
    body.append(tr);
  });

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
  closeOrderReview();
  delete $('orderForm').dataset.reviewedFields;
  orderDraftVault?.detach();
  orderFormGeneration += 1;
  delete $('orderForm').dataset.saveBlocked;
  delete $('orderForm').dataset.pendingPayload;
  delete $('orderForm').dataset.pendingVersion;
  $('orderForm').dataset.expectedVersion = '0';
  $('orderForm').reset();
  $('orderId').value = '';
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
  const order = state.orders.find((o) => o.id === orderId);
  if (!order) return false;
  if (!canLeaveOrderForm()) return false;
  closeOrderReview();
  delete $('orderForm').dataset.reviewedFields;
  orderDraftVault?.detach();
  orderFormGeneration += 1;
  delete $('orderForm').dataset.saveBlocked;
  delete $('orderForm').dataset.pendingPayload;
  delete $('orderForm').dataset.pendingVersion;
  $('orderForm').dataset.expectedVersion = String(Number(order._updatedAt) || 0);
  updateOrderSaveStatus();
  $('orderId').value = order.id;
  $('orderNumber').value = order.orderNumber || '';
  $('orderItemName').value = order.itemName || '';
  $('orderUnitPrice').value = order.unitPrice ?? '';
  $('orderDate').value = order.orderDate || '';
  $('billingCustomerInput').value = order.billingCustomer || order.upstream || '';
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
  $('actualCost').value = order.actualCost ?? '';
  $('orderStatus').value = order.status || '未完成';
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

function applyRecognizedOrder(state, order) {
  const billingCustomer = order.billingCustomer || order.upstream || '';
  const fields = {
    orderNumber: order.orderNumber, orderDate: order.orderDate, billingCustomerInput: billingCustomer, upstreamInput: order.upstream,
    downstreamInput: order.downstream, orderAddress: order.address, sheetCountText: order.sheetCountText, sheetCount: order.sheetCount,
    sizeNotation: order.sizeNotation, sizeLength: order.sizeLength, sizeWidth: order.sizeWidth, sizeUnit: order.sizeUnit, machineType: order.machineType, totalPrice: order.totalPrice,
  };
  Object.entries(fields).forEach(([id, value]) => {
    if (value === '' || value === null || value === undefined || value === 0) return;
    const input = $(id);
    if (input) input.value = String(value);
  });
  if (order.glossType) {
    if (!state.glossOptions.includes(order.glossType)) state.glossOptions.push(order.glossType);
    renderGlossOptions(state);
    $('glossType').value = order.glossType;
  }
  const addressFilledFromCustomer = syncAddressFromDownstream(state);
  updateTaiInchPreview();
  updateOrderSmartHint(state);
  lastRecognizedOrder = { ...order, address: $('orderAddress')?.value.trim() || '' };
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
  const response = await fetch('/api/orders/recognize/corrections', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.authToken || ''}` },
    body: JSON.stringify({ changes, confidence: lastRecognizedOrder?.confidence }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.ok) return alert(`回報失敗：${data.error || `HTTP ${response.status}`}`);
  lastRecognizedOrder = { ...buildOrderFromForm(state), confidence: lastRecognizedOrder?.confidence };
  $('reportAiCorrectionBtn')?.classList.add('hidden');
  loadAiCorrections(state).catch(() => {});
  alert(`已記錄 ${data.savedFields} 個修正欄位，之後 AI 會參考這些案例。`);
}

let recognitionController;

async function recognizeOrderFromImage(state) {
  const file = $('aiOrderImage')?.files?.[0];
  if (!file) return alert('請先拍照或選擇工單圖片。');
  const button = $('recognizeOrderBtn');
  const status = $('aiOrderStatus');
  const startedAt = performance.now();
  recognitionController?.abort();
  const controller = recognitionController = new AbortController();
  const generation = orderFormGeneration;
  button.disabled = true;
  status.textContent = '正在提升文字對比並分區辨識，通常需要 15 至 40 秒…';
  clearAiRecognitionReview();
  try {
    const image = await prepareOrderImage(file);
    controller.signal.throwIfAborted();
    const order = await requestOrderRecognition(state, image, (message) => {
      if (generation === orderFormGeneration) status.textContent = message;
    }, controller.signal);
    if (generation !== orderFormGeneration) return;
    const addressFilledLocally = applyRecognizedOrder(state, order || {});
    const addressFilledFromCustomer = order?.addressSource === 'customer-system' || addressFilledLocally;
    const confidence = Math.round(Number(order?.confidence || 0) * 100);
    const elapsedSeconds = ((performance.now() - startedAt) / 1000).toFixed(1);
    const notes = (order?.notes || []).filter(Boolean).join('；');
    const needsReview = Array.isArray(order?.reviewFields) && order.reviewFields.length;
    status.textContent = `識別完成，耗時 ${elapsedSeconds} 秒，信心度 ${confidence}%${addressFilledFromCustomer ? '。送貨地址已使用下游客戶系統地址。' : ''}${needsReview ? ' 已標示需要確認的欄位。' : ' 請確認表單後再儲存。'}${notes ? ` ${notes}` : ''}`;
  } catch (err) {
    if (err.name === 'AbortError' || generation !== orderFormGeneration) return;
    status.textContent = `識別失敗：${err.message}`;
    alert(`AI 識別工單失敗：${err.message}`);
  } finally {
    button.disabled = false;
  }
}

export function bindOrderEvents(state, saveState, renderAll) {
  orderDraftVault = createOrderDraftVault(state);
  const trackDraftProtection = () => {
    const generation = orderFormGeneration;
    const revision = orderDraftVault?.revision();
    unprotectedOrderForm = true;
    draftProtectionPending = !!revision;
    if (!revision) return;
    orderDraftVault.whenSettled(revision).then((saved) => {
      const current = orderDraftVault?.revision();
      if (generation !== orderFormGeneration || current?.id !== revision.id || current?.rev !== revision.rev) return;
      draftProtectionPending = false;
      unprotectedOrderForm = !saved;
    }).catch(() => {
      const current = orderDraftVault?.revision();
      if (generation !== orderFormGeneration || current?.id !== revision.id || current?.rev !== revision.rev) return;
      draftProtectionPending = false;
      unprotectedOrderForm = true;
    });
  };
  const form = $('orderForm');
  form?.addEventListener('input', (event) => {
    if (event.target.id) trackDraftProtection();
  });
  form?.addEventListener('change', (event) => {
    if (event.target.id) trackDraftProtection();
  });
  form?.addEventListener('order:draft-change', trackDraftProtection);
  window.addEventListener('beforeunload', (event) => {
    if (!unprotectedOrderForm) return;
    event.preventDefault();
    event.returnValue = '';
  });
  window.addEventListener('app:auth-changed', () => recognitionController?.abort());
  $('recognizeOrderBtn')?.addEventListener('click', () => recognizeOrderFromImage(state));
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
      const customers = await readCustomerDirectory(state, selected);
      if (orderFormGeneration !== generation || input.value !== selected || $('orderAddress').value !== address) return;
      if (syncAddressFromDownstream({ customers })) {
        updateOrderSmartHint(state);
        notifyOrderDraftChange();
      }
    } catch (error) {
      if (orderFormGeneration === generation && input.value === selected) alert(error.message);
    }
  });
  $('refreshAiCorrectionsBtn')?.addEventListener('click', () => loadAiCorrections(state).catch((err) => alert(`載入 AI 修正紀錄失敗：${err.message}`)));
  $('exportAiCorrectionsBtn')?.addEventListener('click', () => exportAiCorrections());
  $('aiCorrectionsTbody')?.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-delete-ai-correction]');
    if (!btn) return;
    if (!window.confirm('確定要刪除這筆 AI 修正紀錄嗎？')) return;
    const res = await fetch(`/api/data/aiCorrections/${encodeURIComponent(btn.dataset.deleteAiCorrection)}`, {
      method: 'DELETE',
      headers: { Authorization: `Bearer ${state.authToken || ''}` },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) return alert(`刪除失敗：${data.error || `HTTP ${res.status}`}`);
    await loadAiCorrections(state);
  });
  if (getOrderModuleSettings(state).showAiTools !== false) {
    loadAiCorrections(state).catch(() => renderAiCorrectionCenter());
  }
  $('orderForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = $('orderForm');
    if (orderSaveInFlight || form.dataset.saveBlocked) return;
    const id = $('orderId').value || crypto.randomUUID();
    const existing = state.orders.find((o) => o.id === id);
    const payload = {
      id,
      ...currentOrderFields(state),
      sortOrder: existing?.sortOrder ?? Math.min(0, ...state.orders.map((order) => Number(order.sortOrder) || 0)) - 1,
      updatedAt: new Date().toLocaleString(),
    };

    const duplicated = payload.orderNumber && state.orders.find((o) => o.id !== id && (o.orderNumber || '').trim() === payload.orderNumber.trim());
    if (duplicated) return alert(`工單編號已存在：${payload.orderNumber}`);
    $('orderId').value = id;
    $('orderNumber').value = payload.orderNumber;
    const expectedVersion = Number(form.dataset.expectedVersion || 0);
    const generation = orderFormGeneration;
    const fingerprint = orderFormFingerprint();
    // Persist the exact request before sending, so an interrupted response can
    // only be reconciled against the request that may actually have committed.
    form.dataset.saveBlocked = 'uncertain';
    form.dataset.pendingPayload = JSON.stringify(payload);
    form.dataset.pendingVersion = String(expectedVersion);
    orderSaveInFlight = true;
    unprotectedOrderForm = true;
    updateOrderSaveStatus('儲存中，請稍候…');
    notifyOrderDraftChange();
    const draftRevision = orderDraftVault?.revision();
    let draftProtected = false;
    try {
      draftProtected = orderDraftVault ? await orderDraftVault.flush(draftRevision) : false;
      if (generation === orderFormGeneration) unprotectedOrderForm = !draftProtected;
      if (!draftProtected && generation === orderFormGeneration) updateOrderSaveStatus('無法在裝置保存草稿；儲存中請勿關閉本頁。');
      const result = await saveOrderConfirmed(payload, expectedVersion);
      // A local cleanup failure must never be reported as a failed server write.
      try { await orderDraftVault?.clearIfRevision(draftRevision); } catch (error) { console.warn('清理工單草稿失敗', error); }
      if (generation !== orderFormGeneration) return;
      delete form.dataset.saveBlocked;
      delete form.dataset.pendingPayload;
      delete form.dataset.pendingVersion;
      form.dataset.expectedVersion = String(result.updatedAt);
      const unchanged = orderFormFingerprint() === fingerprint;
      if (unchanged) unprotectedOrderForm = false;
      if (!payload.orderNumber && result.orderNumber && !$('orderNumber').value.trim()) $('orderNumber').value = result.orderNumber;
      if (unchanged && state.orderScreen === 'form') {
        clearOrderForm();
        state.orderScreen = 'list';
        renderAll();
      } else {
        notifyOrderDraftChange();
        updateOrderSaveStatus('工單已儲存；畫面上的後續修改尚未儲存。');
      }
    } catch (error) {
      if (generation !== orderFormGeneration) return;
      if (error.uncertain) {
        form.dataset.saveBlocked = 'uncertain';
        updateOrderSaveStatus(`儲存結果待核對，請先核對，勿重新建立同一張工單。${draftProtected ? '' : ' 此裝置未能保存草稿，請勿關閉本頁。'}`);
      } else {
        delete form.dataset.pendingPayload;
        delete form.dataset.pendingVersion;
        if (error.conflict && !error.duplicateOrderNumber) form.dataset.saveBlocked = 'conflict';
        else delete form.dataset.saveBlocked;
        updateOrderSaveStatus(form.dataset.saveBlocked === 'conflict'
          ? '這張工單已有其他修改，請比對最新工單。'
          : `儲存失敗，內容已保留：${error.message || '請稍後再試。'}`);
        if (error.duplicateOrderNumber) $('orderNumber').focus();
      }
      notifyOrderDraftChange();
    } finally {
      orderSaveInFlight = false;
      if (generation === orderFormGeneration) {
        const message = $('orderSaveStatus')?.textContent || '';
        updateOrderSaveStatus(message);
      } else updateOrderSaveStatus();
    }
  });

  $('orderVerifySaveBtn')?.addEventListener('click', async () => {
    const form = $('orderForm');
    if (orderSaveInFlight || !form.dataset.saveBlocked) return;
    const generation = orderFormGeneration;
    const id = $('orderId').value;
    const expected = Number(form.dataset.expectedVersion);
    const uncertain = form.dataset.saveBlocked === 'uncertain';
    closeOrderReview();
    orderSaveInFlight = true;
    updateOrderSaveStatus('正在讀取最新工單…');
    try {
      let result;
      if (uncertain) {
        const payload = JSON.parse(form.dataset.pendingPayload || 'null');
        if (!id || payload?.id !== id) throw new Error('缺少原始送出資料，請保留草稿並聯絡員工。');
        result = await verifyOrderSave(payload, Number(form.dataset.pendingVersion));
      } else {
        const item = await readOrderForReview(id);
        result = { status: item ? 'different' : 'missing', item };
      }
      if (generation !== orderFormGeneration) return;
      if (result.status === 'saved') {
        delete form.dataset.saveBlocked;
        delete form.dataset.pendingPayload;
        delete form.dataset.pendingVersion;
        form.dataset.expectedVersion = String(result.item._updatedAt);
        notifyOrderDraftChange();
        updateOrderSaveStatus('已確認先前送出的工單已儲存；目前畫面保留，請核對後續修改。');
      } else if (result.status === 'missing') {
        updateOrderSaveStatus(uncertain
          ? '目前查不到這張工單。草稿已保留，請稍後再核對儲存結果。'
          : '目前查不到這張工單，可能已被刪除。請保留草稿並與同事確認。');
      } else if (expected === 0) {
        updateOrderSaveStatus('找到相同識別碼的工單，但內容與草稿不同。請從工單列表確認，草稿已保留。');
      } else {
        const local = currentOrderFields(state);
        activeReview = { local, latest: result.item, generation, fingerprint: orderFormFingerprint() };
        renderOrderReview($('orderReviewPanel'), local, result.item);
        updateOrderSaveStatus('已找到工單，請在下方核對差異。');
      }
    } catch (error) {
      if (generation === orderFormGeneration) updateOrderSaveStatus(`核對失敗，請重試：${error.message}`);
    } finally {
      orderSaveInFlight = false;
      updateOrderSaveStatus(generation === orderFormGeneration ? $('orderSaveStatus')?.textContent : '');
    }
  });

  $('orderReviewPanel')?.addEventListener('submit', (event) => {
    event.preventDefault();
    const panel = event.currentTarget;
    const review = activeReview;
    if (!review || orderSaveInFlight || !panel.reportValidity()) return;
    if (review.generation !== orderFormGeneration || review.fingerprint !== orderFormFingerprint() ||
        review.latest.id !== $('orderId').value) {
      closeOrderReview();
      return updateOrderSaveStatus('表單內容已變更，請重新比對最新工單。');
    }
    const selected = selectedOrderFields(panel, review.local, review.latest);
    let version;
    try {
      version = acceptReviewedOrder(review.latest);
    } catch (error) {
      closeOrderReview();
      return updateOrderSaveStatus(error.message);
    }
    const form = $('orderForm');
    fillReviewedFields(selected);
    form.dataset.reviewedFields = JSON.stringify({ selected, form: buildOrderFromForm(state) });
    form.dataset.expectedVersion = String(version);
    delete form.dataset.saveBlocked;
    delete form.dataset.pendingPayload;
    delete form.dataset.pendingVersion;
    lastAutoPrice = 0;
    updateTaiInchPreview();
    updateOrderSmartHint(state);
    closeOrderReview();
    notifyOrderDraftChange();
    updateOrderSaveStatus('已將選擇的內容放回表單。確認後請按「儲存工單」。');
    $('saveOrderBtn').focus();
  });
  $('orderForm')?.addEventListener('order:draft-restored', () => {
    closeOrderReview();
    orderFormGeneration += 1;
    updateTaiInchPreview();
    updateOrderSaveStatus();
    trackDraftProtection();
  });
  $('orderForm')?.addEventListener('order:before-draft-restore', (event) => {
    if (!canLeaveOrderForm()) event.preventDefault();
  });

  let pendingRowClick = null;
  let pendingRowId = null;
  let armedRow = null;
  const cancelRowClick = () => {
    clearTimeout(pendingRowClick);
    armedRow?.classList.remove('is-tap-armed');
    armedRow = null;
    pendingRowClick = null;
    pendingRowId = null;
  };
  const orderBody = $('ordersTbody');
  function requestDeleteOrder(id) {
    cancelRowClick();
    const index = state.orders.findIndex(order => order.id === id);
    if (index < 0) return;
    const label = state.orders[index].orderNumber || '未命名工單';
    if (!window.confirm(`確認刪除此工單「${label}」？刪除後無法復原。`)) return;
    state.orders.splice(index, 1);
    saveState();
    renderAll();
  }
  bindOrderDeleteHold(orderBody, id => state.orders.find(order => order.id === id), requestDeleteOrder, cancelRowClick);
  let drag = null;
  let suppressRowClickUntil = 0;
  let touchTap = null;
  let suppressTouchClickUntil = 0;
  function scheduleRowEdit(row, delay) {
    cancelRowClick();
    pendingRowId = row.dataset.edit;
    armedRow = row;
    row.classList.add('is-tap-armed');
    pendingRowClick = setTimeout(() => {
      const id = pendingRowId;
      cancelRowClick();
      openOrderForEdit(state, id);
    }, delay);
  }
  function beginRowHold(event, point) {
    const fromHandle = !!event.target.closest('button[data-drag-order]');
    if (!fromHandle && event.target.closest('button, input, select, textarea, a')) return;
    const row = event.target.closest('tr[data-edit]');
    if (!row || !fromHandle && (!pendingRowClick || pendingRowId !== row.dataset.edit)) return;
    cancelRowClick();
    event.preventDefault();
    drag = { row, id: row.dataset.edit, fromHandle, x: point.clientX, y: point.clientY, held: false, targetId: null, after: false };
    drag.point = { clientX: point.clientX, clientY: point.clientY };
    drag.timer = setTimeout(() => {
      if (!drag) return;
      liftRow();
    }, 300);
  }
  function liftRow() {
    if (!drag || drag.held) return;
    clearTimeout(drag.timer);
    drag.held = true;
    drag.preview = createOrderDragPreview(orderBody, drag.row, { clientX: drag.x, clientY: drag.y }, (targetId, after) => {
      if (!drag) return;
      drag.targetId = targetId;
      drag.after = after;
    }, () => finishRowHold(true));
    drag.preview.move(drag.point);
  }
  function moveRowHold(event, point) {
    if (!drag) return;
    event.preventDefault();
    drag.point = { clientX: point.clientX, clientY: point.clientY };
    if (Math.hypot(point.clientX - drag.x, point.clientY - drag.y) > 8) liftRow();
    drag.preview?.move(drag.point);
  }
  function finishRowHold(cancelled = false) {
    if (!drag) return;
    // Resolve the last move before capturing the drop target for persistence.
    if (!cancelled) drag.preview?.flush();
    const finished = drag;
    clearTimeout(finished.timer);
    drag = null;
    suppressRowClickUntil = Date.now() + 500;
    const restoreList = () => {
      renderAll();
    };
    if (!cancelled && finished.held && finished.targetId) {
      const ordered = sortedOrders(state).filter(order => order.id !== finished.id);
      const moved = state.orders.find(order => order.id === finished.id);
      const index = ordered.findIndex(order => order.id === finished.targetId);
      if (moved && index >= 0) {
        ordered.splice(index + (finished.after ? 1 : 0), 0, moved);
        // Send only movement intent; the server uses the latest list and never
        // writes business fields from a stale browser snapshot.
        moveOrder(finished.id, finished.targetId, finished.after)
          .catch(error => window.alert(error.uncertainMove
            ? '無法確認排序是否已儲存。請先保留其他未儲存的資料，再重新整理並核對順序。'
            : `排序未儲存：${error.message}`));
      }
      finished.preview.drop(restoreList);
    } else if (!cancelled && !finished.held) {
      if (finished.fromHandle) restoreList();
      else copyOrderAsNew(state, finished.id);
    } else if (finished.preview) {
      if (cancelled) finished.preview.cancel(restoreList);
      else finished.preview.drop(restoreList);
    } else {
      restoreList();
    }
  }
  orderBody?.addEventListener('touchstart', event => {
    touchTap = null;
    if (event.touches.length !== 1) {
      cancelRowClick();
      finishRowHold(true);
      return;
    }
    if (event.target.closest('button, input, select, textarea, a') && !event.target.closest('button[data-drag-order]')) return;
    const row = event.target.closest('tr[data-edit]');
    if (!row) return;
    const point = event.touches[0];
    // Start the second press from the first touch release, without waiting for
    // Safari to synthesize a click (which can be delayed or omitted).
    beginRowHold(event, point);
    if (!drag) {
      cancelRowClick();
      touchTap = { row, x: point.clientX, y: point.clientY, startedAt: Date.now() };
    }
  }, { passive: false });
  document.addEventListener('touchmove', event => {
    if (touchTap && (event.touches.length !== 1
      || Math.hypot(event.touches[0].clientX - touchTap.x, event.touches[0].clientY - touchTap.y) > 12)) touchTap = null;
    if (event.touches.length === 1) moveRowHold(event, event.touches[0]);
  }, { passive: false });
  document.addEventListener('touchend', event => {
    if (drag) {
      touchTap = null;
      suppressTouchClickUntil = Date.now() + 700;
      finishRowHold();
      return;
    }
    if (!touchTap) return;
    const tap = touchTap;
    touchTap = null;
    suppressTouchClickUntil = Date.now() + 700;
    if (!event.defaultPrevented && !event.touches.length && tap.row.isConnected
      && Date.now() - tap.startedAt < 700) scheduleRowEdit(tap.row, 500);
  });
  document.addEventListener('touchcancel', () => { touchTap = null; cancelRowClick(); finishRowHold(true); });
  document.addEventListener('scroll', () => {
    touchTap = null;
    if (!drag) cancelRowClick();
  }, true);
  orderBody?.addEventListener('contextmenu', event => { if (drag) event.preventDefault(); });
  orderBody?.addEventListener('pointerdown', event => {
    if (event.pointerType === 'mouse' && event.button === 0) beginRowHold(event, event);
  });
  document.addEventListener('pointermove', event => {
    if (event.pointerType === 'mouse') moveRowHold(event, event);
  });
  document.addEventListener('pointerup', event => {
    if (event.pointerType === 'mouse') finishRowHold();
  });
  document.addEventListener('pointercancel', event => {
    if (event.pointerType === 'mouse') finishRowHold(true);
  });
  window.addEventListener('blur', () => { touchTap = null; cancelRowClick(); finishRowHold(true); });
  window.addEventListener('resize', () => { touchTap = null; cancelRowClick(); finishRowHold(true); });
  $('ordersTbody')?.addEventListener('click', (e) => {
    if (Date.now() < suppressRowClickUntil) return;
    if (e.target.closest('button')) cancelRowClick();
    const deleteBtn = e.target.closest('button[data-delete-order]');
    if (deleteBtn) {
      requestDeleteOrder(deleteBtn.dataset.deleteOrder);
      return;
    }
    const quickBtn = e.target.closest('button[data-quick-status]');
    if (quickBtn) {
      const order = state.orders.find((o) => o.id === quickBtn.dataset.id);
      if (!order) return;
      if (order.status === '已送出') return;
      const shouldPrint = quickBtn.dataset.quickStatus === '已完成' && order.status !== '已完成';
      const before = order.status;
      order.status = quickBtn.dataset.quickStatus;
      order.updatedAt = new Date().toLocaleString();
      syncOrderToReceivables(order);
      highlightedOrderId = order.id;
      saveState();
      renderAll();
      if (shouldPrint) openOrderExportWindowFromModule(order);
      return;
    }

    if (e.target.closest('button, input, select, textarea, a')) return;
    if (Date.now() < suppressTouchClickUntil) return;
    const row = e.target.closest('tr[data-edit]');
    if (!row) return;
    const orderId = row.dataset.edit;
    if (pendingRowClick && pendingRowId === orderId) {
      cancelRowClick();
      e.preventDefault();
      copyOrderAsNew(state, orderId);
      return;
    }
    cancelRowClick();
    scheduleRowEdit(row, 350);
  });

  $('clearOrderBtn')?.addEventListener('click', () => { clearOrderForm(); updateTaiInchPreview(); updateOrderSmartHint(state); });
  bindOrderEnterNavigation();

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

  $('downstreamInput')?.addEventListener('change', () => { syncAddressFromDownstream(state, true); updateOrderSmartHint(state); });
  $('downstreamInput')?.addEventListener('blur', () => {
    const before = orderFormFingerprint();
    if (syncAddressFromDownstream(state, true)) updateOrderSmartHint(state);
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
    openOrderExportWindowFromModule(buildOrderFromForm(state));
  });

  $('priceRuleForm')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const customer = $('priceRuleCustomer')?.value.trim() || '';
    const rules = buildPriceRulesFromForm();
    if (!customer) return alert('請先選擇或輸入客人。');
    if (!rules.some(isCustomerTierPriceRule)) return alert('請至少填一個客人專屬價格。');
    const customerKey = customer.toLowerCase();
    state.priceRules = state.priceRules.filter((item) => !(String(item.customer || '').trim().toLowerCase() === customerKey && isCustomerPricingConfigRule(item)));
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
