import { createOrderDragPreview } from './orders-drag.js?v=20261016-drag-preview-1';
import { bindOrderDeleteHold } from './orders-delete-hold.js?v=20261017-mobile-delete-1';

export function bindOrderRowInteractions(orderBody, { orderById, openOrder, copyOrder, removeOrder, moveOrder, quickStatus, renderAll }) {
  let pendingRowClick = null;
  let pendingRowId = null;
  let armedRow = null;
  let releasedTap = false;
  const cancelRowClick = () => {
    clearTimeout(pendingRowClick);
    armedRow?.classList.remove('is-tap-armed');
    releasedTap = false;
    armedRow = null;
    pendingRowClick = null;
    pendingRowId = null;
  };
  function requestDeleteOrder(id) {
    cancelRowClick();
    const order = orderById(id);
    if (!order) return;
    const label = order.orderNumber || '未命名工單';
    if (window.confirm(`確認刪除此工單「${label}」？刪除後 30 天內可由管理員核對復原。`)) removeOrder(id);
  }
  bindOrderDeleteHold(orderBody, orderById, requestDeleteOrder, cancelRowClick);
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
      openOrder(id);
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
      if (orderById(finished.id) && orderById(finished.targetId)) {
        // Send only movement intent; the server uses the latest list and never
        // writes business fields from a stale browser snapshot.
        let settled = false;
        moveOrder(finished.id, finished.targetId, finished.after)
          .catch(error => {
            restoreList();
            window.alert(error.uncertainMove
            ? '無法確認排序是否已儲存。請先保留其他未儲存的資料，再重新整理並核對順序。'
            : `排序未儲存：${error.message}`);
          }).finally(() => { settled = true; });
        // The placeholder already occupies the requested position. Avoid
        // repainting the old order while the write is still in flight.
        finished.preview.drop(() => {
          if (settled) restoreList();
          else Array.from(orderBody.rows).forEach((row, i) => {
            const index = row.querySelector('.order-sequence');
            if (index) index.textContent = String(i + 1);
          });
        });
        return;
      }
      finished.preview.drop(restoreList);
    } else if (!cancelled && !finished.held) {
      if (finished.fromHandle) restoreList();
      else copyOrder(finished.id);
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
      && Date.now() - tap.startedAt < 700) {
      scheduleRowEdit(tap.row, 500);
      releasedTap = true;
    }
  });
  document.addEventListener('touchcancel', () => { touchTap = null; cancelRowClick(); finishRowHold(true); });
  document.addEventListener('scroll', () => {
    touchTap = null;
    // Browser scroll anchoring can move the list after a stationary tap.
    // A real swipe cancels during touchmove or the next gesture.
    if (!drag && !releasedTap) cancelRowClick();
  }, true);
  document.addEventListener('wheel', cancelRowClick, { passive: true });
  document.addEventListener('touchstart', event => {
    if (releasedTap && event.target.closest?.('tr[data-edit]') !== armedRow) cancelRowClick();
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
  orderBody?.addEventListener('click', (e) => {
    if (Date.now() < suppressRowClickUntil) return;
    if (e.target.closest('button')) cancelRowClick();
    const deleteBtn = e.target.closest('button[data-delete-order]');
    if (deleteBtn) {
      requestDeleteOrder(deleteBtn.dataset.deleteOrder);
      return;
    }
    const quickBtn = e.target.closest('button[data-quick-status]');
    if (quickBtn) {
      quickStatus(quickBtn);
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
      copyOrder(orderId);
      return;
    }
    cancelRowClick();
    scheduleRowEdit(row, 350);
  });
}
