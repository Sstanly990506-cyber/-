import { $, daysSinceBusinessDate, getTodayText, money, escapeHtml } from './shared.js?v=20261126-workflow-1';

export function renderOpsCenter(state) {
  const warningDays = Number(state.settings?.orderWarningDays || 3);
  const pendingOrders = state.orders.filter((o) => !['已完成', '已送出', '已取消'].includes(o.status || '未完成'));
  const today = getTodayText();
  const delayedOrders = pendingOrders.filter(order => order.orderDate && daysSinceBusinessDate(order.orderDate, today) >= warningDays);
  const missingDataOrders = pendingOrders.filter((order) => !order.address || Number(order.totalPrice || 0) <= 0);
  const doneToday = state.orders.filter(order => {
    if (order.status !== '已完成') return false;
    const timestamp = order._updatedAt || Date.parse(order.updatedAt);
    return Number.isFinite(timestamp) && getTodayText(timestamp) === today;
  });
  $('opsCountScope').textContent = `以下統計依目前已載入的 ${state.orders.length} 筆工單計算。`;
  const waitingRevenue = pendingOrders.reduce((sum, order) => sum + Number(order.totalPrice || 0), 0);

  if ($('opsPendingCount')) $('opsPendingCount').textContent = String(pendingOrders.length);
  if ($('opsDelayedCount')) $('opsDelayedCount').textContent = String(delayedOrders.length);
  if ($('opsMissingDataCount')) $('opsMissingDataCount').textContent = String(missingDataOrders.length);
  if ($('opsDoneTodayCount')) $('opsDoneTodayCount').textContent = String(doneToday.length);
  if ($('opsWaitingRevenue')) $('opsWaitingRevenue').textContent = `NT$ ${money(waitingRevenue)}`;

  if ($('opsDelayedList')) {
    $('opsDelayedList').innerHTML = delayedOrders.length
      ? delayedOrders.slice(0, 8).map((order) => `<li><button class="btn ops-link-btn" data-open-order="${escapeHtml(order.id)}">${escapeHtml(order.orderNumber || '-')}｜${escapeHtml(order.downstream || order.upstream || '-')}｜${escapeHtml(order.orderDate || '-')}｜${escapeHtml(order.status || '未完成')}</button></li>`).join('')
      : '<li>目前沒有逾期待處理工單。</li>';
  }

  if ($('opsMissingDataList')) {
    $('opsMissingDataList').innerHTML = missingDataOrders.length
      ? missingDataOrders.slice(0, 8).map((order) => `<li><button class="btn ops-link-btn" data-open-order="${escapeHtml(order.id)}">${escapeHtml(order.orderNumber || '-')}｜缺少${!order.address ? '地址' : ''}${!order.address && Number(order.totalPrice || 0) <= 0 ? '、' : ''}${Number(order.totalPrice || 0) <= 0 ? '總價' : ''}</button></li>`).join('')
      : '<li>目前沒有資料不完整的工單。</li>';
  }
}

export function bindOpsCenterEvents() {
  ['opsDelayedList', 'opsMissingDataList'].forEach((id) => {
    $(id)?.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-open-order]');
      if (!btn) return;
      window.dispatchEvent(new CustomEvent('app:open-order-detail', { detail: { orderId: btn.dataset.openOrder } }));
    });
  });
}
