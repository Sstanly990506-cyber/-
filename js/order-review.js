// Only editable business fields are offered for reconciliation. Ordering,
// ownership and server timestamps are always taken from the server.
const fields = [
  ['orderNumber', '工單編號', 'orderNumber'],
  ['itemName', '品名', 'orderItemName'],
  ['orderDate', '交貨日期', 'orderDate'],
  ['billingCustomer', '客人', 'billingCustomerInput'],
  ['upstream', '上游客戶', 'upstreamInput'],
  ['downstream', '下游客戶', 'downstreamInput'],
  ['address', '送貨地址', 'orderAddress'],
  ['sheetCount', '計算張數', 'sheetCount'],
  ['sheetCountText', '數量說明', 'sheetCountText'],
  ['sizeNotation', '尺寸寫法', 'sizeNotation'],
  ['sizeLength', '天', 'sizeLength'],
  ['sizeWidth', '地', 'sizeWidth'],
  ['sizeUnit', '尺寸單位', 'sizeUnit'],
  ['machineType', '尺寸級距', 'machineType'],
  ['glossType', '上光種類', 'glossType'],
  ['status', '狀態', 'orderStatus'],
  ['totalPrice', '總價', 'totalPrice'],
  ['unitPrice', '單價', 'orderUnitPrice'],
  ['actualCost', '實際成本', 'actualCost'],
  ['pricingMode', '計價方式', null],
];

const translations = {
  sizeUnit: { 'tai-inch': '台吋', 'mm': '毫米', 'cm': '公分', 'inch': '英吋' },
  machineType: { BIG: '大台', REGULAR: '常規', SMALL: '小台' },
  pricingMode: { sheet: '每張', ream: '每令' },
};

function displayValue(key, value) {
  if (value === undefined || value === null || value === '') return '（空白）';
  return String(translations[key]?.[value] ?? value);
}

export function differingOrderFields(local, latest) {
  return fields.filter(([key]) => String(local[key] ?? '') !== String(latest[key] ?? ''));
}

export function renderOrderReview(panel, local, latest) {
  const container = panel.querySelector('[data-order-review-fields]');
  const differences = differingOrderFields(local, latest);
  container.replaceChildren();
  for (const [key, title] of differences) {
    const row = document.createElement('fieldset');
    const legend = document.createElement('legend');
    legend.textContent = title;
    row.append(legend);
    for (const [side, label, value] of [['local', '我填的', local[key]], ['latest', '系統最新', latest[key]]]) {
      const option = document.createElement('label');
      const radio = document.createElement('input');
      radio.type = 'radio'; radio.name = 'compare-' + key; radio.value = side; radio.required = true;
      const content = document.createElement('span');
      const caption = document.createElement('small');
      caption.textContent = label;
      content.append(caption, document.createTextNode(displayValue(key, value)));
      option.append(radio, content);
      row.append(option);
    }
    container.append(row);
  }
  panel.querySelector('[data-order-review-description]').textContent = differences.length
    ? '請為每個不同的欄位選擇要保留的值。'
    : '您目前填寫的欄位與最新工單相同，可以載入最新版本繼續編輯。';
  panel.hidden = false;
  panel.querySelector('h4').focus();
}

export function selectedOrderFields(panel, local, latest) {
  const selected = {};
  for (const [key] of fields) {
    const side = panel.elements.namedItem('compare-' + key)?.value;
    const source = side === 'local' ? local : latest;
    if (Object.hasOwn(source, key)) selected[key] = source[key];
  }
  return selected;
}

export function fillReviewedFields(selected) {
  for (const [key, , id] of fields) {
    if (!id) continue;
    const control = document.getElementById(id);
    const value = String(selected[key] ?? '');
    if (control.tagName === 'SELECT' && value && !Array.from(control.options).some(option => option.value === value)) {
      control.add(new Option(displayValue(key, value), value));
    }
    control.value = value;
  }
}

// Older orders may omit a field or contain null. Keep the chosen value until
// its form control changes, even if an empty input normally has a default.
export function preserveReviewedFields(formValues, review) {
  const payload = { ...formValues };
  if (!review) return payload;
  for (const [key] of fields) {
    if (formValues[key] !== review.form[key]) continue;
    if (Object.hasOwn(review.selected, key)) payload[key] = review.selected[key];
    else delete payload[key];
  }
  return payload;
}
