import { $, escapeHtml } from './shared.js?v=20261203-code-improvements-4';
import { calculateOrderQuote, coatingTypeCode, normalizeCustomerTierBounds, normalizePricingTier } from './pricing.js?v=20261203-code-improvements-4';
import { COATING_LABELS, formatRuleSize, isCustomerTierPriceRule, pricingTierLabel } from './orders-pricing.js';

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

export function fillPriceMatrixFromCustomer(state, customerName) {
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

export function clearPriceRuleForm(state) {
  $('priceRuleForm')?.reset();
  if ($('priceRuleId')) $('priceRuleId').value = '';
  clearPriceMatrix();
  clearPriceBounds(state);
}

export function populatePriceRuleFromOrder(state) {
  const customer = $('billingCustomerInput')?.value.trim() || '';
  $('priceRuleCustomer').value = customer;
  fillPriceMatrixFromCustomer(state, customer);
}

export function updatePriceRuleFormulaPreview(state) {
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

export function buildPriceRulesFromForm() {
  const customer = $('priceRuleCustomer')?.value.trim() || '';
  const note = $('priceRuleNote')?.value.trim() || '';
  const updatedAt = new Date().toISOString();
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

export function renderPriceRules(state) {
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

export function renderPriceRuleCustomerMatches(state) {
  const box = $('priceRuleCustomerMatches');
  if (!box) return;
  const matches = getPriceRuleCustomerMatches(state);
  box.innerHTML = matches.length ? matches.map((customer) => `
    <button class="btn small customer-match-btn" type="button" data-price-rule-customer="${escapeHtml(customer.name || '')}">
      ${escapeHtml(customer.name || '-')}
      ${customer.taxId ? `<span>${escapeHtml(customer.taxId)}</span>` : ''}
    </button>`).join('') : '';
}
