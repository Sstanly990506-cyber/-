import { roundedPrice } from './money.js?v=20261203-code-improvements-4';

export const PRICING_TIERS = ['BIG', 'REGULAR', 'SMALL'];
export const REAM_TIERS = ['BIG', 'REGULAR'];
export const COATING_TYPES = ['PVA', 'PVB', 'WEAR', 'PRESS'];

export const DEFAULT_PRICING_RULES = {
  divisor: 4680,
  // One line per paper shorthand, for example: "菊5=18x25". Values are always 台吋.
  sizePresets: '',
  dimensionThresholds: {
    small: { shortMax: 18, longMax: 26 },
    regular: { shortMax: 25, longMax: 35 },
  },
  tierPrices: {
    BIG: { PVA: 900, PVB: 700, WEAR: 900, PRESS: 850 },
    REGULAR: { PVA: 850, PVB: 650, WEAR: 850, PRESS: 800 },
    SMALL: { PVA: 1, PVB: 1, WEAR: 1, PRESS: 1 },
  },
  minimumCharges: { BIG: 1000, REGULAR: 800, SMALL: 600 },
};

export function toTaiInch(value, unit = 'mm') {
  if (!['number', 'string'].includes(typeof value)) return 0;
  const num = Number(value || 0);
  if (!Number.isFinite(num) || num <= 0) return 0;
  const normalizedUnit = String(unit || 'mm').trim().toLowerCase();
  if (['tai-inch', 'tai-cun', '台吋', '台寸'].includes(normalizedUnit)) return num;
  const mm = normalizedUnit === 'cm' ? num * 10
    : ['inch', 'in', '英吋'].includes(normalizedUnit) ? num * 25.4 : num;
  const tai = mm / 30.3;
  return Number.isFinite(tai) ? tai : 0;
}

function normalizePresetName(value = '') {
  return String(value || '')
    .trim()
    .replaceAll('臺', '台')
    .replace(/橘(?=\s*\d|\s*[Kk])/g, '菊')
    .replace(/\s+/g, '')
    .toUpperCase();
}

export function normalizeSizePresetText(value = '') {
  return String(value || '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(0, 80)
    .join('\n');
}

export function parseSizePresets(value = '') {
  const presets = new Map();
  normalizeSizePresetText(value).split('\n').forEach((line) => {
    const match = line.match(/^\s*(.+?)\s*(?:=|：|:)\s*(\d+(?:\.\d+)?)\s*[xX×＊*]\s*(\d+(?:\.\d+)?)\s*(?:台(?:吋|寸))?\s*$/u);
    if (!match) return;
    const name = String(match[1] || '').trim();
    const length = Number(match[2]);
    const width = Number(match[3]);
    if (!name || !length || !width) return;
    presets.set(normalizePresetName(name), { name, length, width });
  });
  return presets;
}

export function parseSizeNotation(value = '', presetText = '') {
  const original = String(value || '').trim();
  if (!original) return { matched: false, empty: true };
  const normalized = original.replaceAll('臺', '台').replace(/橘(?=\s*\d|\s*[Kk])/g, '菊');
  const dimensions = normalized.match(/(\d+(?:\.\d+)?)\s*[xX×＊*]\s*(\d+(?:\.\d+)?)(?:\s*(台(?:吋|寸)|mm|公釐|cm|公分|英吋|inch|in))?/iu);
  if (dimensions) {
    const unitText = String(dimensions[3] || '台吋').trim().toLowerCase();
    const unit = ['台吋', '台寸'].includes(unitText) ? 'tai-inch'
      : ['公釐', 'mm'].includes(unitText) ? 'mm'
        : ['公分', 'cm'].includes(unitText) ? 'cm'
          : ['英吋', 'inch', 'in'].includes(unitText) ? 'inch'
            : 'tai-inch';
    const length = toTaiInch(dimensions[1], unit);
    const width = toTaiInch(dimensions[2], unit);
    return {
      matched: Boolean(length && width),
      source: 'dimensions',
      label: `${dimensions[1]}×${dimensions[2]}${unitText === 'tai-inch' ? '台吋' : unitText}`,
      length,
      width,
    };
  }

  const preset = parseSizePresets(presetText).get(normalizePresetName(normalized));
  if (preset) return { matched: true, source: 'preset', label: preset.name, length: preset.length, width: preset.width };
  return { matched: false, empty: false, key: normalized };
}

function positive(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : fallback;
}

function nonNegative(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : fallback;
}

function normalizeTierPrices(source = {}, legacyBasePrices = {}) {
  return Object.fromEntries(PRICING_TIERS.map((tier) => [
    tier,
    Object.fromEntries(COATING_TYPES.map((type) => [
      type,
      positive(source?.[tier]?.[type], positive(legacyBasePrices?.[type], DEFAULT_PRICING_RULES.tierPrices[tier][type])),
    ])),
  ]));
}

export function normalizePricingRules(value = {}) {
  const source = value && typeof value === 'object' ? value : {};
  const dimensionThresholds = {
    small: {
      shortMax: positive(source.dimensionThresholds?.small?.shortMax, DEFAULT_PRICING_RULES.dimensionThresholds.small.shortMax),
      longMax: positive(source.dimensionThresholds?.small?.longMax, DEFAULT_PRICING_RULES.dimensionThresholds.small.longMax),
    },
    regular: {
      shortMax: positive(source.dimensionThresholds?.regular?.shortMax, DEFAULT_PRICING_RULES.dimensionThresholds.regular.shortMax),
      longMax: positive(source.dimensionThresholds?.regular?.longMax, DEFAULT_PRICING_RULES.dimensionThresholds.regular.longMax),
    },
  };
  if (dimensionThresholds.regular.shortMax < dimensionThresholds.small.shortMax) dimensionThresholds.regular.shortMax = dimensionThresholds.small.shortMax;
  if (dimensionThresholds.regular.longMax < dimensionThresholds.small.longMax) dimensionThresholds.regular.longMax = dimensionThresholds.small.longMax;
  return {
    divisor: positive(source.divisor, DEFAULT_PRICING_RULES.divisor),
    sizePresets: normalizeSizePresetText(source.sizePresets),
    dimensionThresholds,
    tierPrices: normalizeTierPrices(source.tierPrices, source.basePrices),
    minimumCharges: Object.fromEntries(PRICING_TIERS.map((tier) => [
      tier,
      positive(source.minimumCharges?.[tier], DEFAULT_PRICING_RULES.minimumCharges[tier]),
    ])),
  };
}

export function coatingTypeCode(value = '') {
  const text = String(value).trim().toUpperCase();
  if (text.includes('PVA') || text.includes('A光')) return 'PVA';
  if (text.includes('PVB') || text.includes('B光')) return 'PVB';
  if (text.includes('耐磨') || text === 'WEAR') return 'WEAR';
  if (text.includes('壓光') || text === 'PRESS') return 'PRESS';
  return '';
}

export function normalizePricingTier(value = '') {
  const tier = String(value || '').trim().toUpperCase();
  if (tier === 'SMALL') return 'SMALL';
  if (tier === 'REGULAR') return 'REGULAR';
  return 'BIG';
}

export function classifyPricingTier(widthTai, heightTai, rules = {}) {
  const settings = normalizePricingRules(rules);
  const width = Number(widthTai || 0);
  const height = Number(heightTai || 0);
  if (!width || !height) return 'BIG';
  const shortSide = Math.min(width, height);
  const longSide = Math.max(width, height);
  if (shortSide <= settings.dimensionThresholds.small.shortMax && longSide <= settings.dimensionThresholds.small.longMax) return 'SMALL';
  if (shortSide <= settings.dimensionThresholds.regular.shortMax && longSide <= settings.dimensionThresholds.regular.longMax) return 'REGULAR';
  return 'BIG';
}

function defaultTierBounds(rules = {}) {
  const settings = normalizePricingRules(rules);
  return {
    SMALL: {
      shortMin: 0,
      shortMax: settings.dimensionThresholds.small.shortMax,
      longMin: 0,
      longMax: settings.dimensionThresholds.small.longMax,
    },
    REGULAR: {
      shortMin: settings.dimensionThresholds.small.shortMax,
      shortMax: settings.dimensionThresholds.regular.shortMax,
      longMin: settings.dimensionThresholds.small.longMax,
      longMax: settings.dimensionThresholds.regular.longMax,
    },
  };
}

export function normalizeCustomerTierBounds(value = {}, rules = {}) {
  const source = value && typeof value === 'object' ? value : {};
  const defaults = defaultTierBounds(rules);
  return Object.fromEntries(['SMALL', 'REGULAR'].map((tier) => {
    const row = source[tier] || source[tier.toLowerCase()] || {};
    const fallback = defaults[tier];
    const shortMin = nonNegative(row.shortMin, fallback.shortMin);
    const shortMax = Math.max(shortMin, nonNegative(row.shortMax, fallback.shortMax));
    const longMin = nonNegative(row.longMin, fallback.longMin);
    const longMax = Math.max(longMin, nonNegative(row.longMax, fallback.longMax));
    return [tier, { shortMin, shortMax, longMin, longMax }];
  }));
}

export function findCustomerTierBounds(state, customerName = '') {
  const customer = String(customerName || '').trim().toLowerCase();
  if (!customer) return null;
  const rule = (state.priceRules || []).find((item) => (
    item?.priceScope === 'customer-tier-bounds'
    && String(item.customer || '').trim().toLowerCase() === customer
  ));
  return rule?.tierBounds || null;
}

export function classifyPricingTierWithBounds(widthTai, heightTai, bounds = null, rules = {}) {
  if (!bounds) return classifyPricingTier(widthTai, heightTai, rules);
  const width = Number(widthTai || 0);
  const height = Number(heightTai || 0);
  if (!width || !height) return 'BIG';
  const shortSide = Math.min(width, height);
  const longSide = Math.max(width, height);
  const normalized = normalizeCustomerTierBounds(bounds, rules);
  const inside = (tier) => (
    shortSide >= normalized[tier].shortMin
    && shortSide <= normalized[tier].shortMax
    && longSide >= normalized[tier].longMin
    && longSide <= normalized[tier].longMax
  );
  if (inside('SMALL')) return 'SMALL';
  if (inside('REGULAR')) return 'REGULAR';
  return 'BIG';
}

export function classifyOrderPricingTier(state, order = {}) {
  const width = toTaiInch(order.sizeWidth, order.sizeUnit);
  const height = toTaiInch(order.sizeLength, order.sizeUnit);
  const settings = state.settings?.moduleInternals?.orders?.pricingRules;
  return classifyPricingTierWithBounds(width, height, findCustomerTierBounds(state, order.billingCustomer), settings);
}

function closeSize(a, b) {
  return Math.abs(Number(a || 0) - Number(b || 0)) <= 0.15;
}

export function findCustomerPriceRule(state, order = {}) {
  const customer = String(order.billingCustomer || '').trim().toLowerCase();
  if (!customer) return null;
  const glossType = String(order.glossType || '').trim();
  const lengthTai = toTaiInch(order.sizeLength, order.sizeUnit);
  const widthTai = toTaiInch(order.sizeWidth, order.sizeUnit);
  if (!lengthTai || !widthTai) return null;
  const tier = normalizePricingTier(order.machineType || classifyOrderPricingTier(state, order));

  const matches = (state.priceRules || []).filter((rule) => {
    if (rule?.priceScope === 'customer-tier-bounds') return false;
    if (String(rule.customer || '').trim().toLowerCase() !== customer) return false;
    if (rule.glossType && glossType && coatingTypeCode(rule.glossType) !== coatingTypeCode(glossType)) return false;
    if (rule.machineType && rule.machineType !== 'ANY' && normalizePricingTier(rule.machineType) !== tier) return false;
    const ruleLength = rule.sizeLengthTai || toTaiInch(rule.sizeLength, rule.sizeUnit);
    const ruleWidth = rule.sizeWidthTai || toTaiInch(rule.sizeWidth, rule.sizeUnit);
    if (!ruleLength && !ruleWidth) return true;
    return (closeSize(ruleLength, lengthTai) && closeSize(ruleWidth, widthTai))
      || (closeSize(ruleLength, widthTai) && closeSize(ruleWidth, lengthTai));
  });
  return matches.find((rule) => Number(rule.sizeLengthTai || rule.sizeLength || 0) && Number(rule.sizeWidthTai || rule.sizeWidth || 0))
    || matches[0]
    || null;
}

export function calculateOrderQuote(state, order = {}) {
  const width = toTaiInch(order.sizeWidth, order.sizeUnit);
  const height = toTaiInch(order.sizeLength, order.sizeUnit);
  const quantity = ['number', 'string'].includes(typeof order.sheetCount) ? Number(order.sheetCount || 0) : 0;
  const coatingType = coatingTypeCode(order.glossType);
  if (!width || !height || !Number.isFinite(quantity) || quantity <= 0 || !coatingType) return null;

  const settings = normalizePricingRules(state.settings?.moduleInternals?.orders?.pricingRules);
  const tier = normalizePricingTier(order.machineType || classifyOrderPricingTier(state, order));
  const customerRule = findCustomerPriceRule(state, { ...order, machineType: tier });
  if (customerRule && customerRule.pricingMode !== 'formula') {
    const oldPrice = Number(customerRule.unitPrice || 0);
    const unitPrice = Number.isFinite(oldPrice) ? Math.max(0, oldPrice) : 0;
    const finalPrice = roundedPrice([quantity, unitPrice]);
    if (finalPrice === null) return null;
    return { unitPrice, calculatedPrice: finalPrice, finalPrice, minimumApplied: false, source: 'legacy-customer', customerRule, pricingTier: tier, pricingMode: 'sheet' };
  }

  const unitPrice = positive(customerRule?.unitPrice, settings.tierPrices[tier]?.[coatingType] || settings.tierPrices.BIG[coatingType]);
  const pricingMode = tier === 'SMALL' ? 'sheet' : 'ream';
  const calculatedPrice = pricingMode === 'sheet'
    ? roundedPrice([quantity, unitPrice])
    : roundedPrice([width, height, quantity, unitPrice], [settings.divisor, 100]);
  const minimum = settings.minimumCharges[tier] || 0;
  const minimumAmount = roundedPrice([minimum]);
  const roundedUnit = roundedPrice([unitPrice, 100]);
  if ([calculatedPrice, minimumAmount, roundedUnit].includes(null)) return null;
  return {
    unitPrice: roundedUnit / 100,
    calculatedPrice,
    finalPrice: Math.max(calculatedPrice, minimumAmount),
    minimumApplied: calculatedPrice < minimum,
    source: customerRule ? 'customer-formula' : 'default-formula',
    customerRule,
    pricingTier: tier,
    pricingMode,
  };
}

export function estimateOrderPriceFromRule(rule, sheetCount) {
  const count = Number(sheetCount || 0);
  const unitPrice = Number(rule?.unitPrice || 0);
  if (!rule || !Number.isFinite(count) || count <= 0 || !Number.isFinite(unitPrice) || unitPrice <= 0) return 0;
  return roundedPrice([count, unitPrice]) ?? 0;
}
