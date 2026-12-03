// Work in base ten until a value crosses the report/UI boundary.
export function decimalParts(value) {
  const numeric = Number(value || 0);
  if (!Number.isFinite(numeric)) return { digits: 0n, places: 0 };
  const [mantissa, exponent = '0'] = String(numeric).split('e');
  const [whole, fraction = ''] = mantissa.split('.');
  return { digits: BigInt(whole + fraction), places: fraction.length - Number(exponent) };
}

export function roundInteger(value, places) {
  if (places <= 0) return value * 10n ** BigInt(-places);
  const divisor = 10n ** BigInt(places);
  const half = divisor / 2n;
  return (value + (value < 0n ? -half : half)) / divisor;
}

function combine(left, right, direction = 1n) {
  const places = Math.max(left.places, right.places);
  const scale = value => value.digits * 10n ** BigInt(places - value.places);
  return { digits: scale(left) + direction * scale(right), places };
}

export function sumMoney(rows, select = value => value) {
  let total = { digits: 0n, places: 0 };
  for (const row of rows) total = combine(total, decimalParts(select(row)));
  return Number(`${total.digits}e${-total.places}`);
}

export function subtractMoney(left, right) {
  const result = combine(decimalParts(left), decimalParts(right), -1n);
  return Number(`${result.digits}e${-result.places}`);
}
