import { $, escapeHtml } from './shared.js?v=20261203-code-improvements-4';
import { readCustomerDirectory } from './customer-directory.js?v=20261203-code-improvements-4';
import { DEFAULT_FACTORY } from './trips/constants.js?v=20260714-factory-address-1';
import { optimizeTrip, evaluateRoute, buildGoogleMapsUrl, validateBusinessRoute } from './trips/core.js?v=20261015-audit-fixes-1';
import { formatDistance, formatDuration, renderCustomerOptions, renderResult, renderManualRoute } from './trips/ui.js?v=20261015-audit-fixes-1';

let manualStops = [];
let orderStopTypes = {};
let manualRoute = [];
let lastResult = null;
let manualRouteConfirmed = false;
let plannedSignature = null;
let routeRevision = 0;
let tripPool = { items: [], page: 1, pages: 1, total: 0 };
let selectedOrders = new Map();
let tripListRequest = 0;
let tripExecuting = false;

function stopSignature(state) {
  return JSON.stringify(allStops(state));
}

function invalidateRoute() {
  routeRevision += 1;
  manualRoute = [];
  lastResult = null;
  manualRouteConfirmed = false;
  plannedSignature = null;
}

function getTripModuleSettings(state) {
  return state.settings?.moduleInternals?.trips || { stopTypes: { delivery: true, pickup: true }, showManualRoute: true, showManualStopForm: true, showOrderPool: true };
}

function getEnabledTripTypes(state) {
  const types = getTripModuleSettings(state).stopTypes || { delivery: true, pickup: true };
  const items = ['delivery', 'pickup'].filter((type) => types[type] !== false);
  return items.length ? items : ['delivery'];
}

function renderTripTypeOptions(state) {
  const select = $('tripStopType');
  if (!select) return;
  const current = select.value;
  const types = getEnabledTripTypes(state);
  select.innerHTML = types.map((type) => `<option value="${escapeHtml(type)}">${escapeHtml(typeLabel(type))}</option>`).join('');
  select.value = types.includes(current) ? current : types[0];
}

function findCustomer(customers, keyword) {
  const key = (keyword || '').trim().toLowerCase();
  if (!key) return null;
  const matches = customers.filter(customer =>
    customer.active !== false && (customer.name || '').trim().toLowerCase() === key);
  return matches.length === 1 ? matches[0] : null;
}

export async function loadTripOrders(state, page = 1, cursor = null) {
  if (!state.authToken) return;
  const token = state.authToken;
  const request = ++tripListRequest;
  const status = $('tripOrdersPageStatus');
  if (status) status.textContent = '正在載入待配送工單…';
  const query = new URLSearchParams({
    page, q: $('tripOrderSearch')?.value.trim() || '', selected: [...selectedOrders.keys()].join(','),
  });
  if (cursor) {
    query.set('afterTick', cursor[0]);
    query.set('afterId', cursor[1]);
  }
  try {
    const response = await fetch(`/api/trips/orders?${query}`, {
      headers: { Authorization: `Bearer ${token}` }, cache: 'no-store',
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || '讀取失敗');
    if (token !== state.authToken || request !== tripListRequest) return;
    const pageCursors = page === 1 || tripPool.query !== query.get('q') ? {} : { ...tripPool.pageCursors };
    pageCursors[page] = cursor;
    tripPool = { ...data, pageCursors, query: query.get('q') };
    // Selection belongs to this trip, even when a selected row is on another page.
    for (const row of [...data.items, ...data.selected]) {
      if (selectedOrders.has(row.id)) selectedOrders.set(row.id, row);
    }
    const freshIds = new Set(data.selected.map(row => row.id));
    const unavailable = query.get('selected').split(',').filter(id => selectedOrders.has(id) && !freshIds.has(id));
    for (const id of unavailable) {
      selectedOrders.delete(id);
      delete orderStopTypes[id];
    }
    if (status) status.textContent = `第 ${data.page} / ${Math.max(1, data.pages)} 頁・共 ${data.total} 筆${unavailable.length ? `，${unavailable.length} 筆原選取工單已不在待配送清單` : ''}`;
    renderAll(state);
  } catch (error) {
    if (token === state.authToken && request === tripListRequest && status) {
      status.textContent = `待配送清單載入失敗：${error.message}。可重新搜尋或開啟車趟頁面。`;
    }
  }
}

function getOrderStopType(orderId, state) {
  return orderStopTypes[orderId] || getEnabledTripTypes(state)[0];
}

function typeLabel(type) {
  return type === 'pickup' ? '載貨' : '送貨';
}

function selectedOrderStops(state) {
  return [...selectedOrders.values()]
    .map((o) => ({
      id: o.id,
      name: o.downstream || o.upstream || o.orderNumber || '未命名站點',
      address: o.address || '-',
      type: getOrderStopType(o.id, state),
      relatedOrderId: o.orderNumber || '',
      note: 'from-order-pool',
      version: o._updatedAt,
    }));
}

function allStops(state) {
  return [...selectedOrderStops(state), ...manualStops];
}

function renderOrdersPool(state) {
  const body = $('tripOrdersTbody');
  if (!body) return;
  body.innerHTML = '';
  const types = getEnabledTripTypes(state);
  const orders = tripPool.items;
  const prev = $('tripOrdersPrev');
  const next = $('tripOrdersNext');
  if (prev) prev.disabled = tripPool.page <= 1;
  if (next) next.disabled = !tripPool.nextCursor && tripPool.page >= tripPool.pages;
  if (!orders.length) {
    body.innerHTML = '<tr><td colspan="6">目前沒有尚未送出的工單</td></tr>';
    return;
  }
  orders.forEach((order) => {
    const checked = selectedOrders.has(order.id) ? 'checked' : '';
    const status = String(order.status || '未完成').trim();
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><input type="checkbox" data-trip-order-check="${escapeHtml(order.id)}" ${checked} /></td>
      <td>${escapeHtml(order.orderNumber || '-')}</td>
      <td>${escapeHtml(order.downstream || order.upstream || '-')}</td>
      <td>${escapeHtml(order.address || '-')}</td>
      <td>
        <select data-trip-order-type="${escapeHtml(order.id)}">
          ${types.map((type) => `<option value="${escapeHtml(type)}" ${getOrderStopType(order.id, state) === type ? 'selected' : ''}>${escapeHtml(typeLabel(type))}</option>`).join('')}
        </select>
      </td>
      <td>${escapeHtml(status)}</td>`;
    body.append(tr);
  });
}

function renderSelectedStops(state) {
  const body = $('tripStopsTbody');
  if (!body) return;
  body.innerHTML = '';
  const stops = allStops(state);
  stops.forEach((s, idx) => {
    const canDelete = s.note === 'from-order-pool'
      ? `<button class="btn" data-unselect-trip-order="${escapeHtml(s.id)}">取消勾選</button>`
      : `<button class="btn" data-del-stop="${escapeHtml(s.id)}">刪除</button>`;
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${idx + 1}</td><td>${escapeHtml(s.name)}</td><td>${escapeHtml(typeLabel(s.type))}</td><td>${escapeHtml(s.relatedOrderId || '-')}</td><td>${escapeHtml(s.address || '-')}</td><td>${canDelete}</td>`;
    body.append(tr);
  });
  $('tripStopsCount').textContent = String(stops.length);
  $('tripStopsTypeSummary').textContent = `送貨 ${stops.filter((s) => s.type === 'delivery').length} / 載貨 ${stops.filter((s) => s.type === 'pickup').length}`;
}

function updateManualHint() {
  if (!manualRoute.length) {
    $('tripManualHint').textContent = '手動調整後會顯示預估時間';
    return;
  }
  const score = evaluateRoute(manualRoute);
  const confirmNote = manualRouteConfirmed ? '（已確認）' : '（尚未確認）';
  $('tripManualHint').textContent = `手動路線${confirmNote}；距離與時間請確認路線後查看道路服務結果。`;
}

function renderAll(state) {
  if (plannedSignature !== null && plannedSignature !== stopSignature(state)) invalidateRoute();
  renderCustomerOptions(state.customers);
  renderTripTypeOptions(state);
  const settings = getTripModuleSettings(state);
  const hideManualStopForm = settings.showManualStopForm === false;
  const hideOrderPool = settings.showOrderPool === false;
  const hideManualRoute = settings.showManualRoute === false;

  $('tripManualStopCard')?.classList.toggle('hidden', hideManualStopForm);
  $('tripOrderPoolCard')?.classList.toggle('hidden', hideOrderPool);
  $('tripRouteCard')?.classList.toggle('hidden', hideManualRoute);

  if (hideOrderPool) {
    selectedOrders.clear();
    orderStopTypes = {};
  }
  if (hideManualRoute) {
    manualRoute = [];
    lastResult = null;
    manualRouteConfirmed = false;
  }
  renderOrdersPool(state);
  renderSelectedStops(state);
  renderResult(lastResult);
  renderManualRoute(manualRoute, manualRouteConfirmed);
  updateManualHint();
}

function createManualStop(state, customer) {
  if (!customer) return alert('請從客戶系統已有資料選擇客戶'), null;

  const relatedOrderId = $('tripRelatedOrderId').value.trim();
  if (!relatedOrderId) return alert('請填寫工號'), null;
  if (allStops(state).some((s) => (s.relatedOrderId || '').trim() === relatedOrderId)) {
    return alert('此工號已存在於車趟站點，請勿重複新增'), null;
  }

  const address = customer.address || '';
  if (!address || address === '-') return alert('請先填寫客戶的真實地址'), null;
  return {
    id: crypto.randomUUID(),
    name: customer.name,
    address,
    type: $('tripStopType').value || getEnabledTripTypes(state)[0],
    relatedOrderId,
    note: 'manual-trip-stop',
  };
}

async function runOptimize(state) {
  const stops = allStops(state);
  if (!stops.length) return alert('請先勾選工單或新增站點');
  const payload = { factory: DEFAULT_FACTORY, stops };
  const signature = stopSignature(state);
  const revision = ++routeRevision;
  let result;
  try {
    const res = await fetch('/api/trips/optimize', { method: 'POST', headers: { 'Content-Type': 'application/json', ...(state.authToken ? { Authorization: `Bearer ${state.authToken}` } : {}) }, body: JSON.stringify(payload) });
    const data = await res.json();
    if (!res.ok) return alert(data.error || '路線計算失敗，請檢查地址與導航設定');
    result = data;
  } catch {
    result = optimizeTrip(DEFAULT_FACTORY, stops);
  }
  if (revision !== routeRevision || signature !== stopSignature(state)) return;
  lastResult = result;
  plannedSignature = signature;
  manualRoute = (lastResult.bestRoute.orderedStops || []).map((r) => ({ ...r }));
  manualRouteConfirmed = false;
}

async function confirmManualRoute(state) {
  if (plannedSignature !== stopSignature(state)) { invalidateRoute(); return alert('站點已變更，請重新產生路線。'); }
  if (!manualRoute.length) return alert('請先點「最佳化車輛」產生路線');
  if (!validateBusinessRoute(manualRoute)) return alert('路線需先完成所有送貨，再安排取貨。');

  try {
    const revision = routeRevision;
    const response = await fetch('/api/trips/optimize', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.authToken}` }, body: JSON.stringify({ factory: manualRoute[0], stops: manualRoute.slice(1,-1), preserveOrder: true }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '無法確認道路路線');
    if (revision !== routeRevision || plannedSignature !== stopSignature(state)) return;
    lastResult = result;
    manualRouteConfirmed = true;
    renderResult(result);
    alert(`已確認手動路線：${result.notice}`);
  } catch (error) { alert(error.message); }

}

async function executeSelectedOrders(state, renderAllApp) {
  if (tripExecuting) return;
  const orders = [...selectedOrders.values()];
  if (!orders.length) return alert('請勾選一筆「未完成」或「已完成」的工單後再執行車趟。已送出的工單不能重複送出。');
  if (!manualRoute.length || !manualRouteConfirmed || plannedSignature !== stopSignature(state)) return alert('請先產生路線，並按「確認手動路線」後再執行。');

  tripExecuting = true;
  const token = state.authToken;
  const button = $('tripExecuteBtn');
  const originalText = button?.textContent || '執行車趟並標記已送出';
  if (button) {
    button.disabled = true;
    button.textContent = '執行中…';
  }

  try {
    const response = await fetch('/api/trips/execute', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(state.authToken ? { Authorization: `Bearer ${state.authToken}` } : {}) },
      body: JSON.stringify({
        orderIds: orders.map(order => order.id),
        expectedVersions: Object.fromEntries(orders.map(order => [order.id, order._updatedAt])),
      }),
    });
    const data = await response.json().catch(() => null);
    if (token !== state.authToken) return;
    if (response.status === 409) {
      invalidateRoute();
      await loadTripOrders(state, tripPool.page, tripPool.pageCursors?.[tripPool.page]);
    }
    if (!response.ok || !data?.ok) throw new Error(data?.error || `HTTP ${response.status}`);

    if (!data.updated) {
      const details = [];
      if (data.alreadySent) details.push(`${data.alreadySent} 筆已送出`);
      if (data.missing?.length) details.push(`${data.missing.length} 筆找不到`);
      throw new Error(`沒有可標記為已送出的工單${details.length ? `（${details.join('、')}）` : ''}`);
    }

    manualStops = [];
    selectedOrders.clear();
    orderStopTypes = {};
    lastResult = null;
    manualRoute = [];
    manualRouteConfirmed = false;
    plannedSignature = null;
    renderAllApp();
    void loadTripOrders(state, tripPool.page, tripPool.pageCursors?.[tripPool.page]);
    alert(`車趟已執行，${data.updated} 筆工單已改成「已送出」。`);
  } catch (error) {
    if (token === state.authToken) alert(`未能完成車趟：${error.message}。請核對待配送清單後再試。`);
  } finally {
    tripExecuting = false;
    const currentButton = $('tripExecuteBtn');
    if (currentButton) {
      currentButton.disabled = false;
      currentButton.textContent = originalText;
    }
  }
}

export function renderTrips(state) {
  renderAll(state);
}

export function bindTripEvents(state, _saveState, renderAllApp) {
  let customerRequest;
  let addingStop = false;
  let identity = state.accountId;
  globalThis.window?.addEventListener('app:auth-changed', () => {
    if (identity === state.accountId) return;
    identity = state.accountId;
    tripListRequest += 1;
    tripPool = { items: [], page: 1, pages: 1, total: 0 };
    manualStops = [];
    selectedOrders.clear();
    orderStopTypes = {};
    invalidateRoute();
    if ($('tripOrderSearch')) $('tripOrderSearch').value = '';
    $('tripAddStopForm')?.reset();
    customerRequest = null;
  });
  let searchTimer;
  $('tripOrderSearch')?.addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadTripOrders(state), 250);
  });
  $('tripOrdersPrev')?.addEventListener('click', () => loadTripOrders(state, tripPool.page - 1, tripPool.pageCursors?.[tripPool.page - 1]));
  $('tripOrdersNext')?.addEventListener('click', () => loadTripOrders(state, tripPool.page + 1, tripPool.nextCursor));
  const customerName = $('tripCustomerName');
  const customerAddress = $('tripCustomerAddress');
  const lookupCustomer = () => {
    const name = customerName.value.trim();
    const token = state.authToken;
    if (!name || !token) return Promise.resolve(null);
    if (customerRequest?.name === name && customerRequest.token === token) return customerRequest.promise;
    const entry = { name, token };
    customerRequest = entry;
    entry.promise = readCustomerDirectory(state, name).then(rows => findCustomer(rows, name)).finally(() => {
      if (customerRequest === entry) customerRequest = null;
    });
    return entry.promise;
  };
  const fillAddress = async () => {
    const name = customerName.value;
    const token = state.authToken;
    try {
      const customer = await lookupCustomer();
      if (token === state.authToken && name === customerName.value) customerAddress.value = customer?.address || '';
    } catch {
      if (token === state.authToken && name === customerName.value) customerAddress.value = '';
    }
  };

  customerName?.addEventListener('input', () => { customerAddress.value = ''; });
  customerName?.addEventListener('change', fillAddress);

  $('tripAddStopForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (addingStop) return;
    const name = customerName.value;
    const token = state.authToken;
    addingStop = true;
    const button = e.submitter;
    const label = button?.textContent;
    if (button) { button.disabled = true; button.textContent = '核對中…'; }
    try {
      const customer = await lookupCustomer();
      if (token !== state.authToken || name !== customerName.value) return;
      const stop = createManualStop(state, customer);
      if (!stop) return;
      manualStops.push(stop);
      invalidateRoute();
      e.target.reset();
      customerAddress.value = '';
      renderAll(state);
    } catch (error) {
      if (token === state.authToken && name === customerName.value) alert(error.message);
    } finally {
      addingStop = false;
      if (button) { button.disabled = false; button.textContent = label; }
    }
  });

  $('tripOrdersTbody')?.addEventListener('change', (e) => {
    const typeSelect = e.target.closest('select[data-trip-order-type]');
    if (typeSelect) {
      orderStopTypes[typeSelect.dataset.tripOrderType] = typeSelect.value;
      invalidateRoute();
      renderAll(state);
      return;
    }

    const cb = e.target.closest('input[data-trip-order-check]');
    if (!cb) return;
    const id = cb.dataset.tripOrderCheck;
    if (cb.checked) {
      if (selectedOrders.size >= 200) {
        cb.checked = false;
        return alert('每趟最多選擇 200 張工單。');
      }
      const order = tripPool.items.find(row => row.id === id);
      if (!order) return;
      selectedOrders.set(id, order);
    } else {
      selectedOrders.delete(id);
      delete orderStopTypes[id];
    }
    invalidateRoute();
    renderAll(state);
  });

  $('tripStopsTbody')?.addEventListener('click', (e) => {
    const deselect = e.target.closest('button[data-unselect-trip-order]');
    if (deselect) {
      const id = deselect.dataset.unselectTripOrder;
      selectedOrders.delete(id);
      delete orderStopTypes[id];
      invalidateRoute();
      renderAll(state);
      return;
    }
    const del = e.target.closest('button[data-del-stop]');
    if (!del) return;
    manualStops = manualStops.filter((s) => s.id !== del.dataset.delStop);
    invalidateRoute();
    renderAll(state);
  });

  $('tripOptimizeBtn')?.addEventListener('click', async () => {
    await runOptimize(state);
    renderAll(state);
  });

  $('tripConfirmManualBtn')?.addEventListener('click', async () => {
    await confirmManualRoute(state);
    renderAll(state);
  });

  $('tripClearBtn')?.addEventListener('click', () => {
    manualStops = [];
    selectedOrders.clear();
    orderStopTypes = {};
    invalidateRoute();
    renderAll(state);
  });

  $('tripExecuteBtn')?.addEventListener('click', async () => {
    await executeSelectedOrders(state, renderAllApp);
  });

  $('tripManualRoute')?.addEventListener('click', (e) => {
    const up = e.target.closest('button[data-route-up]');
    const down = e.target.closest('button[data-route-down]');
    if (!up && !down) return;
    const idx = Number((up || down).dataset.routeUp || (up || down).dataset.routeDown);
    const target = up ? idx - 1 : idx + 1;
    if (target <= 0 || target >= manualRoute.length - 1) return;
    [manualRoute[idx], manualRoute[target]] = [manualRoute[target], manualRoute[idx]];
    routeRevision += 1;
    manualRouteConfirmed = false;
    updateManualHint();
    renderManualRoute(manualRoute, manualRouteConfirmed);
  });
}
