import { $ } from './shared.js?v=20261203-code-improvements-4';
import { calculateOrderQuote } from './pricing.js?v=20261203-code-improvements-4';

export function buildOrderFromForm(state, { machineType, defaultStatus }) {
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
    machineType,
    glossType: $('glossType').value || '',
    actualCost: $('actualCost').value === '' ? null : Number($('actualCost').value),
    totalPrice: Number($('totalPrice').value || 0),
    status: $('orderStatus').value || defaultStatus,
  };
  const quote = calculateOrderQuote(state, order);
  const enteredPrice = $('orderUnitPrice').value;
  const existing = state.orders.find(row => row.id === $('orderId').value);
  const originalMachine = existing?.machineType || $('originalOrderMachine')?.value;
  const originalMode = existing?.pricingMode || $('originalPricingMode')?.value;
  const machineChanged = originalMachine && machineType !== originalMachine;
  const newMode = quote?.pricingMode || (machineType === 'SMALL' ? 'sheet' : 'ream');
  order.pricingMode = machineChanged ? newMode : originalMode || newMode;
  if (machineChanged && originalMode !== newMode) {
    order.unitPrice = quote?.unitPrice ?? null;
  } else {
    order.unitPrice = enteredPrice !== '' ? Number(enteredPrice) : existing ? null : quote?.unitPrice ?? null;
  }
  return order;
}

export function fillOrderForm(order) {
  $('orderId').value = order.id;
  $('orderNumber').value = order.orderNumber || '';
  $('orderItemName').value = order.itemName || '';
  $('orderUnitPrice').value = order.unitPrice ?? '';
  $('originalOrderMachine').value = order.machineType || 'BIG';
  $('originalPricingMode').value = order.pricingMode || '';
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
}
