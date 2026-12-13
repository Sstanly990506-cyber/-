import { writeApiJson } from './api-read.js?v=20261203-code-improvements-4';
import { calculateOrderQuote, coatingTypeCode, toTaiInch } from './pricing.js?v=20261203-code-improvements-4';
import { $ } from './shared.js?v=20261203-code-improvements-4';
import { saveOrderConfirmed, verifyOrderSave, readOrderForReview, acceptReviewedOrder } from './store.js?v=20261203-code-improvements-4';
import { createOrderDraftVault } from './order-drafts.js?v=20261126-workflow-1';
import { renderOrderReview, selectedOrderFields, fillReviewedFields } from './order-review.js?v=20261126-workflow-1';

let activeReview = null;
let candidate = null;

function hintSpec(row) {
  const fields = ['billingCustomer','orderDate','glossType','sizeUnit','sheetCount','sizeLength','sizeWidth'];
  return Object.fromEntries(fields.map(key => [key, row[key]]));
}

function clearCandidate() {
  clearTimeout(candidate?.timer);
  candidate?.controller.abort();
  candidate = null;
  const hint = $('orderDuplicateHint');
  if (hint) { hint.hidden = true; hint.textContent = ''; }
}

function closeOrderReview() {
  activeReview = null;
  const panel = $('orderReviewPanel');
  if (panel) {
    panel.hidden = true;
    panel.querySelector('[data-order-review-fields]').replaceChildren();
  }
}

export let orderFormGeneration = 0;
let orderSaveInFlight = false;
let orderDraftVault = null;
let unprotectedOrderForm = false;
let draftProtectionPending = false;

export function canLeaveOrderForm() {
  if (!unprotectedOrderForm) return true;
  alert(draftProtectionPending
    ? '草稿正在保存，請稍候再切換或清空。工單列表仍可查看和移動。'
    : '此裝置目前無法保存工單草稿，為避免資料遺失，請先完成儲存並保留此畫面。工單列表仍可查看和移動。');
  return false;
}

export function notifyOrderDraftChange() {
  $('orderForm')?.dispatchEvent(new CustomEvent('order:draft-change'));
}

export function updateOrderSaveStatus(message = '') {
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
  if ($('saveNextOrder')) $('saveNextOrder').disabled = orderSaveInFlight || !!blocked;
  const verifyButton = $('orderVerifySaveBtn');
  verifyButton?.classList.toggle('hidden', !blocked);
  if (verifyButton) verifyButton.textContent = blocked === 'conflict' ? '比對最新工單' : '核對儲存結果';
  if (verifyButton) verifyButton.disabled = orderSaveInFlight;
}

export function orderFormFingerprint() {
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

export function openOrderFormVersion(version = 0) {
  closeOrderReview();
  orderDraftVault?.detach();
  clearCandidate();
  orderFormGeneration += 1;
  const { dataset } = $('orderForm');
  delete dataset.reviewedFields;
  delete dataset.saveBlocked;
  delete dataset.pendingPayload;
  delete dataset.pendingVersion;
  dataset.expectedVersion = String(version);
}

export function hasOrderDraft() {
  return !!orderDraftVault?.revision();
}

export function resetOrderFormProtection() {
  unprotectedOrderForm = false;
  draftProtectionPending = false;
}

export function bindOrderPersistence(state, {
  currentOrderFields, buildOrderFromForm, clearOrderForm, renderAll, refreshForm, resetPrice, updateTaiInchPreview,
}) {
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
  const hintInputs = ['billingCustomerInput','orderDate','glossType','sizeUnit','sheetCount','sizeLength','sizeWidth'];
  function formHint() {
    return hintSpec({billingCustomer: $('billingCustomerInput').value.trim(), orderDate: $('orderDate').value,
      glossType: $('glossType').value, sizeUnit: $('sizeUnit').value || 'mm', sheetCount: Number($('sheetCount').value),
      sizeLength: Number($('sizeLength').value), sizeWidth: Number($('sizeWidth').value)});
  }
  function suggestDuplicate() {
    if ($('orderId').value || !state.authToken || state.orderScreen !== 'form') return clearCandidate();
    const spec = formHint();
    const key = JSON.stringify(spec);
    if (candidate?.key === key && candidate.token === state.authToken) return;
    clearCandidate();
    if (!Object.values(spec).every(Boolean)) return;
    const request = { key, token: state.authToken, controller: new AbortController() };
    candidate = request;
    request.timer = setTimeout(async () => {
      try {
        const result = await writeApiJson('/api/orders/hint', request.token, spec,
          { signal: request.controller.signal, timeout: 4000 });
        if (candidate !== request || state.authToken !== request.token || !result.number ||
            key !== JSON.stringify(formHint())) return;
        request.orderNumber = result.number;
        const hint = $('orderDuplicateHint');
        hint.textContent = '有相同規格與交期的未完成工單 ' + result.number + '，請核對。';
        hint.hidden = false;
      } catch {
        // Optional hint only. Offline entry and the authoritative number check still work.
        if (candidate === request) clearCandidate();
      }
    }, 400);
  }
  for (const event of ['input', 'change', 'order:draft-restored']) {
    form?.addEventListener(event, e => {
      if (event !== 'input' || hintInputs.includes(e.target.id) || e.target.id === 'sheetCountText') {
        queueMicrotask(suggestDuplicate);
      }
    });
  }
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
  $('orderForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = $('orderForm');
    if (orderSaveInFlight || form.dataset.saveBlocked || state.orderScreen !== 'form') return;
    const nextOrder = e.submitter?.id === 'saveNextOrder';
    const carry = nextOrder ? [...document.querySelectorAll('#carryOptions input:checked')]
      .flatMap(box => box.value.split(' ')).map(id => [id, $(id).value]) : [];
    const finishEntry = () => {
      if (!clearOrderForm()) return;
      const again = nextOrder && state.orderScreen === 'form' && !$('ordersView').classList.contains('hidden');
      state.orderScreen = again ? 'form' : 'list';
      if (again) {
        for (const [id, value] of carry) $(id).value = value;
        refreshForm();
        if (carry.some(([, value]) => value)) notifyOrderDraftChange();
      }
      renderAll();
      if (again) $('orderNumber').focus();
    };
    const id = $('orderId').value || crypto.randomUUID();
    const existing = state.orders.find((o) => o.id === id);
    const payload = {
      id,
      ...currentOrderFields(state),
      sortOrder: existing?.sortOrder ?? Math.min(0, ...state.orders.map((order) => Number(order.sortOrder) || 0)) - 1,
      updatedAt: new Date().toISOString(),
    };

    if (!existing && payload.billingCustomer && payload.sheetCount > 0 && payload.sizeLength && payload.sizeWidth) {
      const similar = state.orders.filter(row => row.billingCustomer === payload.billingCustomer
        && row.glossType === payload.glossType && Number(row.sheetCount) === Number(payload.sheetCount)
        && row.sizeUnit === payload.sizeUnit && Number(row.sizeLength) === payload.sizeLength
        && Number(row.sizeWidth) === payload.sizeWidth);
      const warnings = [];
      const remote = candidate?.orderNumber && candidate.token === state.authToken &&
        candidate.key === JSON.stringify(hintSpec(payload)) ? candidate : null;
      const duplicate = remote || similar.find(row => row.orderDate === payload.orderDate && row.status === '未完成');
      if (duplicate) warnings.push('與未完成工單 ' + duplicate.orderNumber + ' 的客戶、交期、上光、尺寸與張數相同。');
      const prices = similar.map(row=>Number(row.totalPrice)).filter(value=>value>0).sort((a,b)=>a-b);
      if (prices.length >= 3 && payload.totalPrice > 0 && payload.totalPrice < prices[Math.floor(prices.length/2)] * 0.8)
        warnings.push('總價比目前載入的同規格工單中位數低逾兩成。');
      if (warnings.length && !confirm(warnings.join('\n') + '\n仍要新增嗎？')) return;
    }
    const oldCoating = coatingTypeCode(existing?.glossType) || String(existing?.glossType || '').trim();
    const newCoating = coatingTypeCode(payload.glossType) || String(payload.glossType || '').trim();
    const quote = calculateOrderQuote(state, payload);
    const oldCustomer = String(existing?.billingCustomer || existing?.upstream || '').trim();
    const newCustomer = String(payload.billingCustomer || payload.upstream || '').trim();
    const sameDimensions = existing && ['sizeLength', 'sizeWidth'].every(field =>
      Math.abs(toTaiInch(existing[field], existing.sizeUnit || 'tai-inch') -
        toTaiInch(payload[field], payload.sizeUnit || 'tai-inch')) < 0.000001);
    const pricingChanged = existing && (oldCoating !== newCoating || oldCustomer !== newCustomer ||
      (existing.machineType || 'BIG') !== payload.machineType || !sameDimensions ||
      Number(existing.sheetCount || 0) !== Number(payload.sheetCount || 0) ||
      (quote && existing.unitPrice != null && Number(existing.unitPrice) !== quote.unitPrice));
    if (pricingChanged) {
      const unit = quote?.pricingMode === 'sheet' ? '元／張' : '元／令';
      if (quote && window.confirm(`報價條件已變更。建議單價為 ${quote.unitPrice} ${unit}，總價 ${quote.finalPrice} 元。按確定採用建議報價，按取消核對原價。`)) {
        payload.unitPrice = quote.unitPrice;
        payload.pricingMode = quote.pricingMode;
        payload.totalPrice = quote.finalPrice;
      } else {
        const oldUnit = existing.pricingMode === 'sheet' ? '元／張'
          : existing.pricingMode === 'ream' ? '元／令' : '（單位未記錄）';
        const compatible = !existing.pricingMode || existing.pricingMode === payload.pricingMode;
        if (!compatible) {
          alert('計價單位已變更，請先確認尺寸及上光種類以取得新單價。');
          return;
        }
        if (!window.confirm(`保留原單價 ${existing.unitPrice ?? '待確認'} ${oldUnit} 及目前總價 ${payload.totalPrice} 元，確認儲存？`)) return;
        payload.unitPrice = existing.unitPrice ?? null;
      }
    }
    const priorMode = existing?.pricingMode || $('originalPricingMode')?.value;
    if (priorMode && priorMode !== payload.pricingMode) {
      const unit = payload.pricingMode === 'sheet' ? '元／張' : '元／令';
      if (!window.confirm(`計價方式已變更。單價：${payload.unitPrice ?? '待確認'} ${unit}，總價：${payload.totalPrice} 元。確認儲存？`)) return;
    }
    const number = String(payload.orderNumber || '').trim();
    const numberKey = number.toLowerCase();
    const numberChanged = String(existing?.orderNumber || '').trim() !== number;
    const duplicated = numberChanged && numberKey && state.orders.some(o => o.id !== id && String(o.orderNumber || '').trim().toLowerCase() === numberKey);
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
    const draftStarted = performance.now();
    notifyOrderDraftChange();
    const draftRevision = orderDraftVault?.revision();
    let draftProtected = false;
    try {
      draftProtected = orderDraftVault ? await orderDraftVault.flush(draftRevision) : false;
      if (generation === orderFormGeneration) unprotectedOrderForm = !draftProtected;
      if (!draftProtected && generation === orderFormGeneration) updateOrderSaveStatus('無法在裝置保存草稿；儲存中請勿關閉本頁。');
      performance.clearMeasures('sanqing:draft-wait');
      performance.measure('sanqing:draft-wait', { start: draftStarted, end: performance.now() });
      const saveStarted = performance.now();
      if (generation !== orderFormGeneration) return;
      const send = row => saveOrderConfirmed(row, expectedVersion);
      const unchangedForm = () => generation === orderFormGeneration && orderFormFingerprint() === fingerprint;
      const result = draftProtected && state.outbox && unchangedForm()
        ? await state.outbox.submit('orders', payload, expectedVersion, send, unchangedForm)
        : await send(payload);
      performance.clearMeasures('sanqing:order-save');
      performance.measure('sanqing:order-save', { start: saveStarted, end: performance.now() });
      // A local cleanup failure must never be reported as a failed server write.
      try { await orderDraftVault?.clearIfRevision(draftRevision); } catch (error) { console.warn('清理工單草稿失敗', error); }
      if (generation !== orderFormGeneration) return;
      delete form.dataset.saveBlocked;
      delete form.dataset.pendingPayload;
      delete form.dataset.pendingVersion;
      if (result.pending) {
        if (orderFormFingerprint() === fingerprint) {
          resetOrderFormProtection();
          finishEntry();
        } else {
          form.dataset.saveBlocked = 'conflict';
          notifyOrderDraftChange();
          updateOrderSaveStatus('原工單正在背景儲存，後續修改已保留，完成後請比對。');
        }
        return;
      }
      form.dataset.expectedVersion = String(result.updatedAt);
      const unchanged = orderFormFingerprint() === fingerprint;
      if (unchanged) unprotectedOrderForm = false;
      if (!payload.orderNumber && result.orderNumber && !$('orderNumber').value.trim()) $('orderNumber').value = result.orderNumber;
      if (unchanged && state.orderScreen === 'form') {
        finishEntry();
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
        await state.outbox?.confirmed('orders', id);
        if (generation !== orderFormGeneration) return;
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
    resetPrice();
    refreshForm();
    closeOrderReview();
    notifyOrderDraftChange();
    updateOrderSaveStatus('已將選擇的內容放回表單。確認後請按「儲存工單」。');
    $('saveOrderBtn').focus();
  });
  $('orderForm')?.addEventListener('order:draft-restored', () => {
    closeOrderReview();
    clearCandidate();
  orderFormGeneration += 1;
    updateTaiInchPreview();
    updateOrderSaveStatus();
    trackDraftProtection();
  });
  $('orderForm')?.addEventListener('order:before-draft-restore', (event) => {
    if (!canLeaveOrderForm()) event.preventDefault();
  });
}
