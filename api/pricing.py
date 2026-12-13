"""Quotation rules shared by the API surfaces."""

import math
from fractions import Fraction
from math import prod

PRICING_TIERS = {'BIG', 'REGULAR', 'SMALL'}
REAM_TIERS = {'BIG', 'REGULAR'}
COATING_TYPES = {'PVA', 'PVB', 'WEAR', 'PRESS'}

DEFAULT_PRICING_RULES = {
    'divisor': 4680,
    'dimensionThresholds': {
        'small': {'shortMax': 18, 'longMax': 26},
        'regular': {'shortMax': 25, 'longMax': 35},
    },
    'tierPrices': {
        'BIG': {'PVA': 900, 'PVB': 700, 'WEAR': 900, 'PRESS': 850},
        'REGULAR': {'PVA': 850, 'PVB': 650, 'WEAR': 850, 'PRESS': 800},
        'SMALL': {'PVA': 1, 'PVB': 1, 'WEAR': 1, 'PRESS': 1},
    },
    'minimumCharges': {'BIG': 1000, 'REGULAR': 800, 'SMALL': 600},
}


def _positive_number(value, fallback):
    if isinstance(value, bool):
        return float(fallback)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return float(fallback)
    return number if math.isfinite(number) and number > 0 else float(fallback)


def _non_negative_number(value, fallback):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(fallback)
    return number if math.isfinite(number) and number >= 0 else float(fallback)


def _normalize_tier_prices(source=None, legacy_base=None):
    source = source if isinstance(source, dict) else {}
    legacy_base = legacy_base if isinstance(legacy_base, dict) else {}
    return {
        tier: {
            coating: _positive_number(
                (source.get(tier) or {}).get(coating),
                _positive_number(legacy_base.get(coating), DEFAULT_PRICING_RULES['tierPrices'][tier][coating]),
            )
            for coating in COATING_TYPES
        }
        for tier in PRICING_TIERS
    }


def normalize_pricing_rules(value=None):
    source = value if isinstance(value, dict) else {}
    dimension_source = source.get('dimensionThresholds') or {}
    dimension_thresholds = {
        'small': {
            'shortMax': _positive_number((dimension_source.get('small') or {}).get('shortMax'), DEFAULT_PRICING_RULES['dimensionThresholds']['small']['shortMax']),
            'longMax': _positive_number((dimension_source.get('small') or {}).get('longMax'), DEFAULT_PRICING_RULES['dimensionThresholds']['small']['longMax']),
        },
        'regular': {
            'shortMax': _positive_number((dimension_source.get('regular') or {}).get('shortMax'), DEFAULT_PRICING_RULES['dimensionThresholds']['regular']['shortMax']),
            'longMax': _positive_number((dimension_source.get('regular') or {}).get('longMax'), DEFAULT_PRICING_RULES['dimensionThresholds']['regular']['longMax']),
        },
    }
    if dimension_thresholds['regular']['shortMax'] < dimension_thresholds['small']['shortMax']:
        dimension_thresholds['regular']['shortMax'] = dimension_thresholds['small']['shortMax']
    if dimension_thresholds['regular']['longMax'] < dimension_thresholds['small']['longMax']:
        dimension_thresholds['regular']['longMax'] = dimension_thresholds['small']['longMax']
    return {
        'divisor': _positive_number(source.get('divisor'), DEFAULT_PRICING_RULES['divisor']),
        'dimensionThresholds': dimension_thresholds,
        'tierPrices': _normalize_tier_prices(source.get('tierPrices'), source.get('basePrices')),
        'minimumCharges': {
            tier: _positive_number((source.get('minimumCharges') or {}).get(tier), DEFAULT_PRICING_RULES['minimumCharges'][tier])
            for tier in PRICING_TIERS
        },
    }


def normalize_coating_type(value):
    text = str(value or '').strip().upper()
    if 'PVA' in text or 'A光' in text:
        return 'PVA'
    if 'PVB' in text or 'B光' in text:
        return 'PVB'
    if '耐磨' in text or text == 'WEAR':
        return 'WEAR'
    if '壓光' in text or text == 'PRESS':
        return 'PRESS'
    return text


def normalize_pricing_tier(value):
    tier = str(value or '').strip().upper()
    if tier == 'SMALL':
        return 'SMALL'
    if tier == 'REGULAR':
        return 'REGULAR'
    return 'BIG'


def classify_pricing_tier(width, height, rules=None):
    settings = normalize_pricing_rules(rules)
    width = float(width or 0)
    height = float(height or 0)
    if width <= 0 or height <= 0:
        return 'BIG'
    short_side = min(width, height)
    long_side = max(width, height)
    if short_side <= settings['dimensionThresholds']['small']['shortMax'] and long_side <= settings['dimensionThresholds']['small']['longMax']:
        return 'SMALL'
    if short_side <= settings['dimensionThresholds']['regular']['shortMax'] and long_side <= settings['dimensionThresholds']['regular']['longMax']:
        return 'REGULAR'
    return 'BIG'


def _default_tier_bounds(rules=None):
    settings = normalize_pricing_rules(rules)
    return {
        'SMALL': {
            'shortMin': 0,
            'shortMax': settings['dimensionThresholds']['small']['shortMax'],
            'longMin': 0,
            'longMax': settings['dimensionThresholds']['small']['longMax'],
        },
        'REGULAR': {
            'shortMin': settings['dimensionThresholds']['small']['shortMax'],
            'shortMax': settings['dimensionThresholds']['regular']['shortMax'],
            'longMin': settings['dimensionThresholds']['small']['longMax'],
            'longMax': settings['dimensionThresholds']['regular']['longMax'],
        },
    }


def normalize_customer_tier_bounds(value=None, rules=None):
    source = value if isinstance(value, dict) else {}
    defaults = _default_tier_bounds(rules)
    result = {}
    for tier in ('SMALL', 'REGULAR'):
        row = source.get(tier) or source.get(tier.lower()) or {}
        fallback = defaults[tier]
        short_min = _non_negative_number(row.get('shortMin'), fallback['shortMin'])
        short_max = max(short_min, _non_negative_number(row.get('shortMax'), fallback['shortMax']))
        long_min = _non_negative_number(row.get('longMin'), fallback['longMin'])
        long_max = max(long_min, _non_negative_number(row.get('longMax'), fallback['longMax']))
        result[tier] = {'shortMin': short_min, 'shortMax': short_max, 'longMin': long_min, 'longMax': long_max}
    return result


def classify_pricing_tier_with_bounds(width, height, bounds=None, rules=None):
    if not bounds:
        return classify_pricing_tier(width, height, rules)
    width = float(width or 0)
    height = float(height or 0)
    if width <= 0 or height <= 0:
        return 'BIG'
    short_side = min(width, height)
    long_side = max(width, height)
    normalized = normalize_customer_tier_bounds(bounds, rules)

    def inside(tier):
        row = normalized[tier]
        return row['shortMin'] <= short_side <= row['shortMax'] and row['longMin'] <= long_side <= row['longMax']

    if inside('SMALL'):
        return 'SMALL'
    if inside('REGULAR'):
        return 'REGULAR'
    return 'BIG'


def _round_price(factors, divisor=1):
    number = prod(Fraction(str(value)) for value in factors) / Fraction(str(divisor))
    rounded = (2 * number.numerator + number.denominator) // (2 * number.denominator)
    if abs(rounded) > 2**53 - 1:
        raise ValueError('估價金額超出範圍。')
    return rounded


def calculate_quote(payload, rules=None, customer_unit_price=None, *, legacy_price=False):
    if not isinstance(payload, dict):
        raise ValueError('invalid quote payload')
    width = _positive_number(payload.get('width'), 0)
    height = _positive_number(payload.get('height'), 0)
    quantity = _positive_number(payload.get('quantity'), 0)
    coating_type = normalize_coating_type(payload.get('coatingType'))
    settings = normalize_pricing_rules(rules)
    tier = normalize_pricing_tier(payload.get('machineType') or classify_pricing_tier(width, height, settings))
    if not width or not height or not quantity:
        raise ValueError('width, height and quantity must be greater than zero')
    if coating_type not in COATING_TYPES:
        raise ValueError('unsupported coatingType')
    if tier not in PRICING_TIERS:
        raise ValueError('unsupported machineType')

    if legacy_price:
        unit_price = _non_negative_number(customer_unit_price, 0)
        amount = _round_price((quantity, unit_price))
        return {'unitPrice': unit_price, 'calculatedPrice': amount, 'finalPrice': amount,
                'minimumApplied': False, 'pricingTier': tier, 'pricingMode': 'sheet'}
    unit_price = _positive_number(customer_unit_price, settings['tierPrices'][tier][coating_type])
    pricing_mode = 'sheet' if tier == 'SMALL' else 'ream'
    if pricing_mode == 'sheet':
        calculated = _round_price((quantity, unit_price))
    else:
        calculated = _round_price((width, height, quantity, unit_price), Fraction(str(settings['divisor'])) * 100)
    minimum = settings['minimumCharges'][tier]
    final = max(calculated, _round_price((minimum,)))
    return {
        'unitPrice': _round_price((unit_price, 100)) / 100,
        'calculatedPrice': calculated,
        'finalPrice': final,
        'minimumApplied': calculated < minimum,
        'pricingTier': tier,
        'pricingMode': pricing_mode,
    }


def _rule_size_tai(rule, field):
    # Historical rules store the original unit, while newer rules cache 台吋.
    cached = _positive_number(rule.get(field + 'Tai'), 0)
    if cached:
        return cached
    value = _positive_number(rule.get(field), 0)
    unit = str(rule.get('sizeUnit') or 'mm').strip().lower()
    if unit in ('tai-inch', 'tai-cun', '台吋', '台寸'):
        return value
    millimeters = value * (10 if unit == 'cm' else 25.4 if unit in ('inch', 'in', '英吋') else 1)
    return millimeters / 30.3


def calculate_customer_quote(payload, settings, customer, price_rules):
    quote_payload=dict(payload)
    selected = None
    if customer:
        width, height = _positive_number(payload.get('width'), 0), _positive_number(payload.get('height'), 0)
        if not width or not height:
            raise ValueError('width, height and quantity must be greater than zero')
        rules = [rule for rule in price_rules
                 if str(rule.get('customer') or '').strip().lower() == customer]
        bounds = next((rule for rule in rules if rule.get('priceScope') == 'customer-tier-bounds'), None)
        if not quote_payload.get('machineType'):
            quote_payload['machineType'] = (classify_pricing_tier_with_bounds(width, height, bounds.get('tierBounds'), settings)
                                            if bounds else classify_pricing_tier(width, height, settings))
        tier = normalize_pricing_tier(quote_payload['machineType'])
        coating = normalize_coating_type(payload.get('coatingType'))
        for rule in rules:
            if rule.get('priceScope') == 'customer-tier-bounds':
                continue
            if rule.get('glossType') and normalize_coating_type(rule['glossType']) != coating:
                continue
            rule_tier = rule.get('machineType')
            if rule_tier not in (None, '', 'ANY') and normalize_pricing_tier(rule_tier) != tier:
                continue
            rule_width = _rule_size_tai(rule, 'sizeWidth')
            rule_height = _rule_size_tai(rule, 'sizeLength')
            if not rule_width and not rule_height and selected is None:
                selected = rule
            elif (abs(rule_width-width) <= 0.15 and abs(rule_height-height) <= 0.15
                  or abs(rule_width-height) <= 0.15 and abs(rule_height-width) <= 0.15):
                selected = rule
                break
    return calculate_quote(quote_payload, settings, (selected or {}).get('unitPrice'),
                           legacy_price=selected is not None and selected.get('pricingMode') != 'formula')
