import { $, money, escapeHtml } from './shared.js?v=20261126-workflow-1';

let latestRequest = 0;

export async function renderOpsCenter(state) {
  const token = state.authToken;
  const request = ++latestRequest;
  const scope = $('opsCountScope');
  scope.textContent = '正在更新工單統計…';
  let summary;
  try {
    const response = await fetch('/api/operations/summary', {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(20000),
    });
    summary = await response.json();
    if (!response.ok || !summary.ok) throw new Error(summary.error || `HTTP ${response.status}`);
  } catch (error) {
    if (request === latestRequest && token === state.authToken) scope.textContent = `無法更新統計：${error.message}`;
    return;
  }
  if (request !== latestRequest || token !== state.authToken) return;
  scope.textContent = `統計範圍共 ${summary.total} 筆工單。`;
  const { delayed: delayedOrders, incomplete: missingDataOrders } = summary;

  $('opsPendingCount').textContent = String(summary.pending);
  $('opsDelayedCount').textContent = String(summary.delayedCount);
  $('opsMissingDataCount').textContent = String(summary.incompleteCount);
  $('opsDoneTodayCount').textContent = String(summary.completedToday);
  $('opsWaitingRevenue').textContent = `NT$ ${money(summary.waitingRevenue)}`;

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
