import { formatTs, getTodayText, getDefaultSettings, mergeSettings } from './shared.js?v=20261203-code-improvements-4';
import { requestApiJson } from './api-read.js?v=20261203-code-improvements-5';

const ENTITY_MAP = {
  customers:'customers',
  orders:'orders',
  audits:'audits',
  receivables:'receivables',
  payables:'payables',
  priceRules:'priceRules',
  inventoryItems:'inventory',
  systemEvents:'events',
  lineDestinations:'lineDestinations',
};

const REVERSE_ENTITY = Object.fromEntries(
  Object.entries(ENTITY_MAP).map(([key, value]) => [value, key]),
);
const WRITE_VIEWS = {
  customers: 'customersView', orders: 'ordersView', audits: 'auditView',
  receivables: 'financeView', payables: 'financeView', priceRules: 'ordersView',
  inventoryItems: 'inventoryView', systemEvents: 'notificationsView',
  lineDestinations: 'notificationsView',
};

const ROLE_KEYS = {
  admin: Object.keys(ENTITY_MAP),
  ops: ['customers', 'orders', 'priceRules', 'inventoryItems', 'systemEvents', 'lineDestinations'],
  finance: ['receivables', 'payables', 'systemEvents', 'lineDestinations'],
  audit: ['audits', 'systemEvents', 'lineDestinations'],
  driver:['customers','orders'],
  viewer: [],
};

const VIEW_KEYS = {
  ordersView: ['customers', 'orders', 'priceRules'],
  customersView: ['customers'],
  tripsView:['customers','orders'],
  opsCenterView: ['orders', 'systemEvents'],
  inventoryView: ['inventoryItems'],
  notificationsView: ['systemEvents', 'lineDestinations'],
  financeView: ['receivables', 'payables', 'systemEvents'],
  auditView: ['audits', 'systemEvents'],
};

const PAGER_ANCHORS = {
  customers: 'customersTbody',
  orders: 'ordersTbody',
  inventoryItems: 'inventoryTbody',
};

const SEARCH_INPUTS = {
  customers: 'customerSearch',
  orders: 'orderSearch',
  inventoryItems: 'inventorySearch',
};

export const state = {
  user: null,
  accountId: null,
  userRole: 'viewer',
  allowedViews: null,
  glossOptions: [],
  customers: [],
  orders: [],
  audits: [],
  receivables: [],
  payables: [],
  priceRules: [],
  systemEvents: [],
  lineDestinations: [],
  settings: getDefaultSettings(),
  settingsVersion: null,
  settingsFieldVersions: null,
  inventoryItems: [],
  pagination: {},
  serverReport: null,
  dashboardSummary: null,
  reportRange: { start: '', end: '' },
  financeScreen: 'main',
  logRevisions: { audits: 0, events: 0 },
  orderStatusFilter: '全部',
  orderScreen: 'list',
  authToken: null,
  financeUntil: 0,
  financeRecords: null,
  financeSnapshotCursor: 0,
  financeOverview: null,
  financeRevision: 0,
  financeInvoiceRevision: 0,
  customerRevision: 0,
  lineTaskRevision: 0,
};

let onRefresh = () => {};
let onInitialPage = () => {};
let onSyncUi = () => {};
let onDashboardRefresh = () => {};
let syncTimer = null;
let changeCursor = 0;
let initializedRemote = false;
let searchBound = false;
let saveQueue = Promise.resolve();
let financeDataRequest;
let sessionVersion = 0;
let pullRequest = null;
let dashboardRequest = null;
let dashboardRevision = 0;
const dashboardEntities = new Set(['orders', 'inventory', 'receivables', 'payables', 'audits']);
let quietPulls = 0;
let initialOrderDeletes = null;
let inventoryRevision = 0;
let inventoryPageRequest = null;

const snapshots = {};
const pageRequests = {};
const conflictNotices = new Map();

// Shared-device storage is for login-page branding only, not module configuration.
const LOGIN_UI_FIELDS = ['appTitle', 'loginTitle', 'companyName', 'companyAddress',
  'companyIndustry', 'companyPhone', 'loginMessage', 'themePrimary', 'themeAccent', 'themePanel'];
function loginUiSettings(settings) {
  return Object.fromEntries(LOGIN_UI_FIELDS
    .filter(key => typeof settings?.[key] === 'string')
    .map(key => [key, settings[key]]));
}

function cacheLoginUiSettings(settings) {
  try {
    localStorage.setItem('uiSettings', JSON.stringify(loginUiSettings(settings)));
  } catch {
    // Optional branding storage must not interrupt authentication or writes.
  }
}

function headers(json = false) {
  return {
    ...(json ? { 'Content-Type': 'application/json' } : {}),
    ...(state.authToken ? { Authorization: `Bearer ${state.authToken}` } : {}),
  };
}

async function jsonRequest(url, options = {}) {
  const requestVersion = sessionVersion;
  try {
    return await requestApiJson(url, options);
  } catch (error) {
    if (error.httpStatus === 401 && state.authToken && requestVersion === sessionVersion) window.dispatchEvent(new Event('app:session-expired'));
    if (error.financeLocked && requestVersion === sessionVersion) expireFinanceData();
    throw error;
  }
}

function setUi(text, source, ok = true) {
  onSyncUi({
    badgeText: text,
    detailText: `${text}：${formatTs(Date.now())}（${source}）`,
    ok,
  });
}

function cleanRecord(row) {
  const result = { ...row };
  delete result._updatedAt;
  return result;
}

function snapshot(key) {
  snapshots[key] = new Map(
    (state[key] || [])
      .filter((row) => row?.id)
      .map((row) => [row.id, JSON.stringify(row)]),
  );
}

function hasUnsavedChanges() {
  return Object.keys(ENTITY_MAP).some(key => {
    if (['receivables', 'payables'].includes(key) && Date.now() >= state.financeUntil) return false;
    if (state.userRole !== 'admin' && (key === 'lineDestinations'
      || Array.isArray(state.allowedViews) && !state.allowedViews.includes(WRITE_VIEWS[key]))) return false;
    const before = snapshots[key] || new Map();
    const rows = (state[key] || []).filter(row => row?.id);
    return rows.length !== before.size || rows.some(row => before.get(row.id) !== JSON.stringify(row));
  });
}

function setIdleSyncUi(source) {
  const pending = hasUnsavedChanges();
  setUi(pending ? '修改尚未儲存' : '已儲存', source, !pending);
}

function normalizeMoney(value) {
  const number = Number(value || 0);
  return Number.isFinite(number) ? Math.max(0, number) : 0;
}

function normalizeSortOrder(value) {
  if (value === null || value === undefined || value === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function unique(rows) {
  return [
    ...new Map((rows || []).filter((row) => row?.id).map((row) => [row.id, row])).values(),
  ];
}

function normalizeOrder(o) {
  return {
    ...o, billingCustomer:String(o.billingCustomer??''), upstream:String(o.upstream??''),
    machineType:['BIG','REGULAR','SMALL'].includes(o.machineType)?o.machineType:'BIG',
    sortOrder:normalizeSortOrder(o.sortOrder), totalPrice:normalizeMoney(o.totalPrice),
    sheetCount:normalizeMoney(o.sheetCount), sheetCountText:String(o.sheetCountText??o.sheetCount??''),
  };
}

function sameOrderBusiness(a,b) {
  const keys = new Set([...Object.keys(a),...Object.keys(b)]);
  for (const key of ['_updatedAt','sortOrder','updatedAt']) keys.delete(key);
  return [...keys].every(key=>JSON.stringify(a[key])===JSON.stringify(b[key]));
}

function normalizeCustomer(customer) {
  return { ...customer, taxId: String(customer.taxId ?? '') };
}

function normalizePriceRule(rule) {
  return {
    ...rule,
    customer: String(rule.customer ?? ''),
    glossType: String(rule.glossType ?? ''),
    machineType: ['BIG', 'REGULAR', 'SMALL'].includes(rule.machineType) ? rule.machineType : 'ANY',
    pricingMode: rule.pricingMode || 'legacy-per-sheet',
    sizeLength: normalizeMoney(rule.sizeLength),
    sizeWidth: normalizeMoney(rule.sizeWidth),
    sizeLengthTai: normalizeMoney(rule.sizeLengthTai),
    sizeWidthTai: normalizeMoney(rule.sizeWidthTai),
    sizeUnit: rule.sizeUnit || 'mm',
    unitPrice: normalizeMoney(rule.unitPrice),
  };
}

function normalizeStateData() {
  state.customers = unique(state.customers).map(normalizeCustomer);
  state.orders = unique(state.orders).map(normalizeOrder);
  state.receivables = unique(state.receivables);
  state.payables = unique(state.payables);
  state.priceRules = unique(state.priceRules).map(normalizePriceRule);

  state.inventoryItems = unique(state.inventoryItems);
  state.settings = mergeSettings(state.settings || {});
}

function renderAllPagers(changedKeys = null) {
  for (const [key, anchor] of Object.entries(PAGER_ANCHORS)) {
    if (!changedKeys || changedKeys.has(key)) renderPager(key, anchor);
  }
}

function refresh(changedKeys = null) {
  const clock = globalThis.performance;
  const start = clock?.now();
  onRefresh(changedKeys);
  if (clock?.measure && clock.clearMeasures) {
    clock.clearMeasures('sanqing:render');
    clock.measure('sanqing:render', { start, end:clock.now() });
  }
  queueMicrotask(() => renderAllPagers(changedKeys));
}

export function setAuthToken(token, accountId = null) {
  const nextToken = token || null;
  const nextAccountId = nextToken && accountId ? String(accountId) : null;
  if (state.authToken !== nextToken || state.accountId !== nextAccountId) {
    sessionVersion += 1;
    initializedRemote = false;
    conflictNotices.clear();
    changeCursor = 0;
    for (const key of Object.keys(ENTITY_MAP)) {
      state[key] = [];
      snapshots[key] = new Map();
    }
    state.pagination = {};
    state.settings = mergeSettings(loginUiSettings(state.settings));
    state.settingsVersion = null;
    state.settingsFieldVersions = null;
    cacheLoginUiSettings(state.settings);
    initialOrderDeletes = null;
    quietPulls = 0;
    state.customerRevision++;
    state.orderPageStatus = '';
    state.orderStatusFilter = '全部';
    const search = document.getElementById('orderSearch');
    if (search) search.value = '';
    state.serverReport = null;
    state.dashboardSummary = null;
    state.financeUntil = 0;
    state.financeRecords = null;
    state.financeSnapshotCursor = 0;
    state.financeOverview = null;
    state.financeRevision = 0;
    state.financeInvoiceRevision = 0;
    state.lineTaskRevision = 0;
    state.logRevisions = { audits: 0, events: 0 };
  }
  state.authToken = nextToken;
  state.accountId = nextAccountId;
  window.dispatchEvent(new Event('app:auth-changed'));
}

export async function unlockFinanceSession(token, until) {
  const version = sessionVersion;
  await saveQueue;
  if (version !== sessionVersion) throw new Error('登入已變更，請重新解鎖財務。');
  sessionVersion++;
  state.authToken = token;
  state.financeUntil = until * 1000;
  window.dispatchEvent(new Event('app:auth-changed'));
  if (state.orderPageStatus === 'loading') {
    void loadEntityPage('orders', 1, document.getElementById('orderSearch')?.value || '')
      .catch(error => setUi('工單載入失敗', error.message, false));
  }
  refreshDashboardInBackground();
}

export function isRecordDirty(entity, row) { return snapshots[entity]?.get(row.id) !== JSON.stringify(row); }

export function expireFinanceData(notify = true) {
  const wasLoaded = !!(state.financeRecords || state.financeOverview || state.financeUntil);
  state.financeUntil = 0;
  state.financeRecords = null;
  state.financeSnapshotCursor = 0;
  state.financeOverview = null;
  for (const key of ['receivables', 'payables']) { state[key] = []; snapshots[key] = new Map(); }
  if (notify && wasLoaded) window.dispatchEvent(new Event('app:finance-locked'));
}

export function loadFinanceData() {
  if (Date.now() >= state.financeUntil) {
    expireFinanceData();
    return Promise.resolve();
  }
  if (state.financeRecords) return Promise.resolve();
  if (financeDataRequest?.version === sessionVersion) return financeDataRequest.promise;
  const entry = { version: sessionVersion, changes: [] };
  financeDataRequest = entry;
  entry.promise = fetchFinanceData(entry).finally(() => {
    if (financeDataRequest === entry) financeDataRequest = null;
  });
  return entry.promise;
}

async function fetchFinanceData(entry) {
  const version = sessionVersion;
  const data = await jsonRequest('/api/finance/data', {
    headers: headers(), cache: 'no-store', timeout: 25000,
  });
  if (version !== sessionVersion || Date.now() >= state.financeUntil) return;
  state.financeRecords = data.records;
  const cursor = Number(data.cursor || 0);
  state.financeSnapshotCursor = cursor;
  const changes = entry.changes.filter(change => Number(change.updatedAt) > cursor);
  updateFinanceSnapshot(changes);
  for (const key of ['receivables', 'payables']) {
    const baseline = snapshots[key] || new Map();
    const current = new Map(state[key].map(row => [row.id, row]));
    const server = new Map((state.financeRecords[key] || []).map(row => [row.id, row]));
    const tombstones = new Set();
    for (const change of changes) {
      if (change.entity !== key || Number(server.get(change.id)?._updatedAt || 0) >= Number(change.updatedAt)) continue;
      if (change.deleted) {
        server.delete(change.id);
        tombstones.add(change.id);
      } else {
        server.set(change.id, { ...change.data, id: change.id, _updatedAt: change.updatedAt });
        tombstones.delete(change.id);
      }
    }
    for (const [id, encoded] of baseline) {
      const row = JSON.parse(encoded);
      const cutoff = Math.max(cursor, Number(server.get(id)?._updatedAt || 0));
      if (Number(row._updatedAt || 0) > cutoff && !tombstones.has(id)) server.set(id, row);
    }
    const rows = new Map(server);
    for (const id of baseline.keys()) if (!current.has(id)) rows.delete(id);
    for (const [id, row] of current) if (baseline.get(id) !== JSON.stringify(row)) rows.set(id, row);
    state[key] = [...rows.values()];
    snapshots[key] = new Map([...server].map(([id, row]) => [id, JSON.stringify(row)]));
  }
  refreshDashboardInBackground();
}

export async function loadFinanceOverview(start, end) {
  const version = sessionVersion;
  const params = new URLSearchParams({ start, end });
  const data = await jsonRequest(`/api/finance/overview?${params}`, {
    headers: headers(), cache: 'no-store', timeout: 20000,
  });
  if (version !== sessionVersion || Date.now() >= state.financeUntil) return null;
  return data.summary;
}

export async function loadDashboardSummary() {
  const version = sessionVersion;
  try {
    const data = await jsonRequest('/api/dashboard', { headers: headers(), cache: 'no-store' });
    if (version !== sessionVersion) return;
    state.dashboardSummary = data?.summary || null;
  } catch {
    if (version === sessionVersion) state.dashboardSummary = null;
  }
}

function refreshDashboardInBackground() {
  const version = sessionVersion;
  dashboardRevision++;
  if (dashboardRequest?.version === version) return;
  const entry = { version };
  dashboardRequest = entry;
  entry.promise = (async () => {
    let revision;
    do {
      revision = dashboardRevision;
      await loadDashboardSummary();
      if (version !== sessionVersion) return;
    } while (revision !== dashboardRevision);
    onDashboardRefresh();
  })().finally(() => {
    if (dashboardRequest === entry) dashboardRequest = null;
  });
}

export function configureStore({ refreshFn, syncUiFn, dashboardRefreshFn = () => {}, initialPageFn = () => {} }) {
  onInitialPage = initialPageFn;
  onRefresh = refreshFn;
  onSyncUi = syncUiFn;
  onDashboardRefresh = dashboardRefreshFn;
}

export function initializeStore() {
  try {
    state.settings = mergeSettings(loginUiSettings(JSON.parse(localStorage.getItem('uiSettings') || 'null')));
  } catch {
    state.settings = getDefaultSettings();
  }

  // Replace legacy caches that may contain module-specific configuration.
  cacheLoginUiSettings(state.settings);
  const today = getTodayText();
  state.reportRange.start = today.slice(0, 8) + '01';
  state.reportRange.end = today;
  setUi('已儲存', '等待登入');
}

export async function loadEntityPage(key, page = 1, query = '', refreshUi = true, cursor = null) {
  const version = sessionVersion;
  await saveQueue;
  if (version !== sessionVersion) return;
  if (['receivables','payables'].includes(key)) {
    await loadFinanceData();
    if (refreshUi) refresh();
    return;
  }
  const entity = ENTITY_MAP[key] || key;
  const stateKey = REVERSE_ENTITY[entity] || key;
  const request = (pageRequests[stateKey] || 0) + 1;
  pageRequests[stateKey] = request;
  const localBefore = JSON.stringify(state[stateKey]);
  const status = stateKey === 'orders' && state.orderStatusFilter !== '全部' ? state.orderStatusFilter : '';
  const statusQuery = status ? `&status=${encodeURIComponent(status)}` : '';
  const inventorySort = stateKey === 'inventoryItems' ? document.getElementById('inventorySort')?.value : '';
  const sortQuery = inventorySort ? `&sort=${encodeURIComponent(inventorySort)}` : '';
  const afterQuery = cursor ? `&afterTick=${encodeURIComponent(cursor[0])}&afterId=${encodeURIComponent(cursor[1])}` : '';
  const url = `/api/data/${entity}?page=${page}&pageSize=100&q=${encodeURIComponent(query)}${statusQuery}${sortQuery}${afterQuery}`;
  const firstOrders = stateKey === 'orders' && !state.pagination.orders;
  // A failed save may have left local edits before this request even starts.
  const baseline = snapshots[stateKey] || new Map();
  if (!firstOrders && (state[stateKey].length !== baseline.size || state[stateKey].some(row => isRecordDirty(stateKey, row)))) {
    setUi('保留本機變更', '請先儲存或備份修改，再重新搜尋', false);
    return;
  }
  const current = () => version === sessionVersion && pageRequests[stateKey] === request;
  const inventoryRead = stateKey === 'inventoryItems' ? {version, revision: inventoryRevision} : null;
  if (inventoryRead) inventoryPageRequest = inventoryRead;
  let data;
  if (firstOrders) {
    state.orderPageStatus = 'loading';
    if (refreshUi) refresh(new Set(['orders']));
  }
  try {
    for (let attempt = 0; ; attempt++) {
      if (firstOrders) initialOrderDeletes = new Set();
      data = await jsonRequest(url, { headers: headers() });
      if (!current()) return data;
      if (!firstOrders) {
        if (JSON.stringify(state[stateKey]) !== localBefore) {
          setUi('保留本機變更', '請稍後重新搜尋', false);
          return data;
        }
        break;
      }
      // A delta can arrive before the login page. Only unsaved changes
      // differ from the snapshots maintained by applyChange.
      const baseline = snapshots.orders || new Map();
      if (state.orders.length !== baseline.size || state.orders.some(row => isRecordDirty('orders', row))) {
        throw new Error('請先保留尚未儲存的工單修改，再重新載入。');
      }
      const versions = new Map(data.items.map(row => [row.id, Number(row._updatedAt || 0)]));
      const stale = (attempt === 0 && !query && !status && !data.nextCursor &&
        state.orders.some(row => !versions.has(row.id))) || [...initialOrderDeletes].some(id => versions.has(id)) ||
        state.orders.some(row => versions.has(row.id) && versions.get(row.id) < Number(row._updatedAt || 0));
      if (!stale) break;
      if (attempt) throw new Error('工單持續更新，請重新載入。');
    }
  } catch (error) {
    if (firstOrders && current()) {
      state.orderPageStatus = 'error';
      refresh(new Set(['orders']));
    }
    throw error;
  } finally {
    if (firstOrders && current()) initialOrderDeletes = null;
    if (inventoryRead && inventoryPageRequest === inventoryRead) inventoryPageRequest = null;
  }
  if (firstOrders) state.orderPageStatus = '';

  state[stateKey] = data.items || [];
  const previous = state.pagination[stateKey];
  const sameSearch = previous?.query === query && previous?.status === status && previous?.sort === inventorySort;
  const pageCursors = page === 1 || !sameSearch ? {} : { ...previous.pageCursors };
  pageCursors[page] = cursor;
  state.pagination[stateKey] = {
    page: data.page,
    pages: data.pages,
    total: data.total,
    query,
    nextCursor: data.nextCursor,
    pageCursors,
    status,
    sort: inventorySort,
    ...(data.summary && (inventoryRead && inventoryRead.revision !== inventoryRevision
      ? {summaryStale: true} : {summary: data.summary})),
  };

  normalizeStateData();
  snapshot(stateKey);
  if (refreshUi) refresh();
  return data;
}

export function renderPager(key, anchorId) {
  const anchor = document.getElementById(anchorId);
  if (!anchor) return;

  let pager = anchor.parentElement?.querySelector(`.data-pager[data-key="${key}"]`);
  if (key === 'orders' && state.orderPageStatus) {
    pager?.remove();
    return;
  }
  if (!pager) {
    pager = document.createElement('div');
    pager.className = 'filter-row data-pager';
    pager.dataset.key = key;
    anchor.parentElement?.append(pager);
  }

  const meta = state.pagination[key] || { page: 1, pages: 1, total: (state[key] || []).length };
  const localTotal = (state[key] || []).length;
  const displayTotal=Number(meta.pages || 1) <= 1
    ? localTotal
    : Math.max(Number(meta.total || 0), localTotal);

  const prev = document.createElement('button');
  prev.className = 'btn';
  prev.textContent = '上一頁';
  prev.disabled = meta.page <= 1;
  prev.onclick = () => loadEntityPage(key, meta.page - 1, meta.query || '', true, meta.pageCursors?.[meta.page - 1]);

  const text = document.createElement('span');
  text.className = 'sync-detail';
  text.textContent = `第 ${meta.page} / ${Math.max(meta.pages, 1)} 頁，共 ${displayTotal} 筆`;

  const next = document.createElement('button');
  next.className = 'btn';
  next.textContent = '下一頁';
  next.disabled = !meta.nextCursor && meta.page >= meta.pages;
  next.onclick = () => {
    const sameSort = key !== 'inventoryItems' || meta.sort === document.getElementById('inventorySort')?.value;
    const sameStatus = key !== 'orders' || meta.status === (state.orderStatusFilter === '全部' ? '' : state.orderStatusFilter);
    return loadEntityPage(key, meta.page + 1, meta.query || '', true, sameSort && sameStatus ? meta.nextCursor : null);
  };

  pager.replaceChildren(prev, text, next);
}

function bindServerSearch() {
  if (searchBound) return;
  searchBound = true;

  for (const [key, inputId] of Object.entries(SEARCH_INPUTS)) {
    const input = document.getElementById(inputId);
    if (!input) continue;

    let timer;
    input.addEventListener('input', () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        loadEntityPage(key, 1, input.value).catch((err) => setUi('搜尋失敗', err.message, false));
      }, 300);
    });
  }
}

async function loadEntityPagesInBackground(keys, concurrency = 2) {
  let complete = true;
  let cursor = 0;
  const version = sessionVersion;

  async function worker() {
    while (cursor < keys.length && version === sessionVersion) {
      const key = keys[cursor];
      cursor += 1;
      try {
        await loadEntityPage(key, 1, '', false);
        if (version === sessionVersion && state.pagination[key]) {
          onInitialPage(key);
          if (PAGER_ANCHORS[key]) renderPager(key, PAGER_ANCHORS[key]);
        }
      } catch (err) {
        complete = false;
        console.warn(`背景載入 ${key} 失敗`, err);
      }
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, keys.length) }, worker));
  return complete;
}

function applyInitialPages(initialPages = {}) {
  for (const [entity, data] of Object.entries(initialPages || {})) {
    const stateKey = REVERSE_ENTITY[entity] || entity;
    if (!stateKey || !(stateKey in state)) continue;

    state[stateKey] = data.items || [];
    state.pagination[stateKey] = {
      page: data.page || 1,
      pages: data.pages || 1,
      total: data.total || 0,
      query: '',
      status: '',
      sort: '',
      nextCursor: data.nextCursor,
    };
    snapshot(stateKey);
  }
}

function dataKeysForAccount() {
  if (Array.isArray(state.allowedViews)) {
    return [...new Set(state.allowedViews.flatMap((viewId) => VIEW_KEYS[viewId] || []))];
  }
  return ROLE_KEYS[state.userRole] || [];
}

export function hydrateBootstrap(base = {}, source = '登入預載', refreshUi = true) {
  state.settingsVersion = base.settingsVersion ?? null;
  state.settingsFieldVersions = base.settingsFieldVersions ?? null;
  state.dashboardSummary = base.dashboardSummary || null;
  state.glossOptions = base.glossOptions || ['PVA光', 'PVB光/油', '耐磨', '壓光', '其他'];
  state.settings = mergeSettings(base.settings || loginUiSettings(state.settings));
  changeCursor = Number(base.syncTick || 0);
  initializedRemote = true;

  const keys = dataKeysForAccount().filter(key => !['receivables', 'payables'].includes(key));
  state.orderPageStatus = keys.includes('orders') && !base.initialPages?.orders ? 'loading' : '';
  applyInitialPages(base.initialPages || {});
  normalizeStateData();
  for (const entity of Object.keys(base.initialPages || {})) snapshot(REVERSE_ENTITY[entity] || entity);
  if (refreshUi) refresh();
  else queueMicrotask(renderAllPagers);
  bindServerSearch();

  const loadedKeys = new Set(
    Object.keys(base.initialPages || {}).map((entity) => REVERSE_ENTITY[entity] || entity),
  );
  const missingKeys = keys.filter((key) => !loadedKeys.has(key));
  if (missingKeys.length) {
    const version = sessionVersion;
    setUi('載入中', '背景資料', false);
    loadEntityPagesInBackground(missingKeys).then((complete) => {
      if (version !== sessionVersion) return;
      normalizeStateData();
      refresh();
      if (complete) setIdleSyncUi('分頁資料庫');
      else setUi('部分資料未載入', '請檢查連線後重新整理', false);
    });
  } else {
    setUi('已儲存', source);
  }
}

async function loadBootstrap() {
  const version = sessionVersion;
  setUi('載入中', '伺服器資料', false);
  const base = await jsonRequest('/api/bootstrap', { headers: headers() });
  if (version !== sessionVersion) return;
  hydrateBootstrap(base, '伺服器資料');
}

export async function loadServerReport() {
  const version = sessionVersion;
  try {
    const data = await jsonRequest('/api/reports/summary', { headers: headers() });
    if (version !== sessionVersion) return null;
    state.serverReport = data.summary || null;
    return state.serverReport;
  } catch {
    return null;
  }
}

async function pushChanges() {
  if (!state.authToken) return;
  const version = sessionVersion;

  const jobs = [];
  const changedEntities = new Set();
  for (const [key, entity] of Object.entries(ENTITY_MAP)) {
    if (['receivables','payables'].includes(key) && Date.now() >= state.financeUntil) continue;
    if (state.userRole !== 'admin') {
      if (key === 'lineDestinations') continue;
      if (Array.isArray(state.allowedViews) && !state.allowedViews.includes(WRITE_VIEWS[key])) continue;
    }
    const before = snapshots[key] || new Map();
    const current = new Set();

    for (const row of state[key] || []) {
      if (!row?.id) continue;

      current.add(row.id);
      const encoded = JSON.stringify(row);
      if (before.get(row.id) !== encoded) {
        changedEntities.add(entity);
        jobs.push(jsonRequest(
          `/api/data/${entity}/${encodeURIComponent(row.id)}`,
          {
            method: 'PUT',
            headers: headers(true),
            body: JSON.stringify({ ...cleanRecord(row), _expectedVersion: JSON.parse(before.get(row.id) || 'null')?._updatedAt || 0 }),
          },
        ).then((result) => {
          if (version === sessionVersion) {
            snapshots[key] ||= new Map();
            const saved = JSON.parse(encoded);
            if (Number.isFinite(result?.updatedAt)) {
              saved._updatedAt = result.updatedAt;
              // Normalization may replace row objects while the request is in
              // flight. Advance the live record's version, retaining newer edits.
              const live = (state[key] || []).find(item => item.id === row.id);
              if (live) live._updatedAt = result.updatedAt;
            }
            // The server owns creation time; include it in both snapshots even
            // if later business edits were made while this write was in flight.
            if (key === 'orders' && Object.prototype.hasOwnProperty.call(result || {}, 'createdAt')) {
              saved.createdAt = result.createdAt;
              const live = (state[key] || []).find(item => item.id === row.id);
              if (live) live.createdAt = result.createdAt;
            }
            snapshots[key].set(row.id, JSON.stringify(saved));
            conflictNotices.delete(`${key}:${row.id}`);
          }
        }).catch(error => {
          if (error.conflict) {
            error.recordKey = `${key}:${row.id}`;
            error.recordLabel = row.orderNumber || row.name || row.id;
            const fingerprint = cleanRecord(JSON.parse(encoded));
            delete fingerprint.updatedAt;
            error.draftFingerprint = JSON.stringify(fingerprint);
          }
          throw error;
        }));
      }
    }

    for (const id of before.keys()) {
      if (!current.has(id)) {
        changedEntities.add(entity);
        jobs.push(jsonRequest(
          `/api/data/${entity}/${encodeURIComponent(id)}?expectedVersion=${JSON.parse(before.get(id))._updatedAt || 0}`,
          { method: 'DELETE', headers: headers() },
        ).then(() => {
          if (version === sessionVersion) snapshots[key]?.delete(id);
        }).catch(error => {
          if (version === sessionVersion && error.conflict) {
            const original = JSON.parse(before.get(id));
            if (!state[key].some(row => row.id === id)) state[key].push(original);
            error.recordKey = `${key}:${id}`;
            error.recordLabel = original.orderNumber || original.name || original.material || id;
            error.draftFingerprint = `delete:${original._updatedAt || 0}`;
            refresh();
          }
          throw error;
        }));
      }
    }
  }

  if (!jobs.length) return;

  setUi('儲存中', '送出變更', false);
  const results = await Promise.allSettled(jobs);
  if (version !== sessionVersion) return;
  const failed = results.find((result) => result.status === 'rejected');
  if (failed) throw failed.reason;
  if (changedEntities.has('customers')) state.customerRevision++;
  refresh();
  setIdleSyncUi('單筆同步');
  // A committed write must release the save queue immediately. Recomputing
  // dashboard totals is a separate read and must not delay saves or movement.
  if ([...changedEntities].some(entity => dashboardEntities.has(entity))) refreshDashboardInBackground();
}

const pendingRecords = new Set();
export async function saveRecordConfirmed(key, record, expectedVersion) {
  const id = JSON.stringify([sessionVersion,key,record.id]);
  if (pendingRecords.has(id)) throw new Error('這筆資料正在儲存中。');
  pendingRecords.add(id);
  const started = globalThis.performance?.now?.();
  try {
    return await sendConfirmedRecord(key, record, expectedVersion);
  } finally {
    pendingRecords.delete(id);
    if (started != null) {
      globalThis.performance.clearMeasures?.('sanqing:record');
      globalThis.performance.measure?.('sanqing:record',{start:started});
    }
  }
}

async function sendConfirmedRecord(key, record, expectedVersion) {
  const version = sessionVersion;
  const result = await requestWithTimeout(`/api/data/${ENTITY_MAP[key]}/${encodeURIComponent(record.id)}`, {
    method: 'PUT', headers: headers(true),
    body: JSON.stringify({ ...cleanRecord(record), _expectedVersion: expectedVersion }),
  }, '儲存逾時，請先核對列表再試。');
  if (version !== sessionVersion) return false;
  if (!result?.ok || result.id !== record.id || !Number.isSafeInteger(result.updatedAt) || result.updatedAt <= expectedVersion) {
    throw new Error('目前無法確認儲存結果，請先核對列表。');
  }
  const index = state[key].findIndex(item => item.id === record.id);
  const latest = state[key][index];
  if (!latest || Number(latest._updatedAt || 0) <= result.updatedAt) {
    const saved = { ...record, _updatedAt: result.updatedAt };
    delete saved._operationId;
    if (index < 0) state[key].unshift(saved);
    else state[key][index] = saved;
    snapshots[key] ||= new Map();
    snapshots[key].set(record.id, JSON.stringify(saved));
  }
  if (key === 'customers') state.customerRevision++;
  try { orderChannel?.postMessage('changed'); } catch { /* polling remains active */ }
  if (!record._operationId) refresh(new Set([key]));
  if (dashboardEntities.has(ENTITY_MAP[key])) refreshDashboardInBackground();
  return true;
}

// A form draft is sent independently and is never inserted into the global
// mutable state until confirmed. Other saveState() calls cannot replay it.
function canSaveOrders() {
  if (!state.authToken) return false;
  if (state.userRole === 'admin') return true;
  return Array.isArray(state.allowedViews)
    ? state.allowedViews.includes('ordersView')
    : state.userRole === 'ops';
}

const orderSavesInFlight = new Set();
const ORDER_SAVE_TIMEOUT_MS = 20000;

async function requestWithTimeout(url, options, timeoutMessage = '工單儲存逾時，請先核對結果。') {
  const controller = new AbortController();
  let timer;
  try {
    return await Promise.race([
      jsonRequest(url, { ...options, signal: controller.signal }),
      new Promise((_, reject) => {
        timer = setTimeout(() => {
          controller.abort();
          reject(new Error(timeoutMessage));
        }, ORDER_SAVE_TIMEOUT_MS);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

function updateOrderSnapshot(row) {
  const incoming = normalizeOrder(row);
  const id = incoming.id;
  snapshots.orders ||= new Map();
  const baseline = JSON.parse(snapshots.orders.get(id) || 'null');
  // A later pull may already have applied a more recent server version.
  if (Number(baseline?._updatedAt || 0) > Number(incoming._updatedAt || 0)) return;
  const index = state.orders.findIndex(item => item.id === id);
  const live = index < 0 ? null : state.orders[index];
  const merged = { ...incoming };
  if (live && baseline && JSON.stringify(live) !== JSON.stringify(baseline)) {
    // Preserve local edits made while the server write was pending.
    for (const key of Object.keys({ ...baseline, ...live })) {
      if (['_updatedAt', 'createdAt'].includes(key) || JSON.stringify(live[key]) === JSON.stringify(baseline[key])) continue;
      if (key in live) merged[key] = live[key]; else delete merged[key];
    }
  }
  snapshots.orders.set(id, JSON.stringify(incoming));
  if (index >= 0) state.orders[index] = merged;
  else state.orders.unshift(merged);
}

let orderChannel;
function recordOrderConfirmation(row, queued = false) {
  try { orderChannel?.postMessage('changed'); } catch { /* periodic pull remains active */ }
  updateOrderSnapshot(row);
  if (!queued) refresh(new Set(['orders']));
  setIdleSyncUi('工單已確認');
  refreshDashboardInBackground();
}

export function saveOrderConfirmed(payload, expectedVersion) {
  const version = sessionVersion;
  const order = JSON.parse(JSON.stringify(payload || {}));
  const expected = Number(expectedVersion);
  const saveKey = `${version}:${order.id}`;
  if (orderSavesInFlight.has(saveKey)) return Promise.reject(new Error('此工單正在儲存，請稍候。'));
  orderSavesInFlight.add(saveKey);
  const operation = (async () => {
    if (version !== sessionVersion || !canSaveOrders()) throw new Error('登入或工單權限已變更，無法儲存。');
    if (!order.id || !Number.isSafeInteger(expected) || expected < 0) throw new Error('工單資料或版本不完整。');
    const baseline = JSON.parse(snapshots.orders?.get(order.id) || 'null');
    const live = state.orders.find(item => item.id === order.id);
    if ((!baseline && expected !== 0) || (baseline && !live) ||
        (baseline && Number(baseline._updatedAt || 0) !== expected) ||
        (live && baseline && isRecordDirty('orders', live)) || (live && !baseline)) {
      const error = new Error('工單已有其他修改，請先保留草稿並核對最新資料。');
      error.conflict = true;
      throw error;
    }
    const sent = cleanRecord(order);
    delete sent.createdAt;
    delete sent._expectedVersion;
    // Form edits never update a saved order's position, even for an unranked
    // legacy row. The reorder endpoint owns changes to existing positions.
    if (expected > 0) delete sent.sortOrder;
    setUi('儲存中', '工單', false);
    let result;
    try {
      result = await requestWithTimeout(`/api/data/orders/${encodeURIComponent(order.id)}`, {
        method: 'PUT', headers: headers(true), body: JSON.stringify({ ...sent, _expectedVersion: expected }),
      });
      if (!result?.ok || result.id !== order.id || !Number.isSafeInteger(result.updatedAt) || result.updatedAt <= expected) throw new Error('伺服器回覆不完整。');
    } catch (error) {
      // Only errors known to be raised before the order transaction commits
      // are definite. An intermediary or unknown response can be ambiguous.
      if (![400, 401, 403, 404, 409].includes(error.httpStatus)) error.uncertain = true;
      if (error.httpStatus === 409) error.conflict = true;
      if (version === sessionVersion) setUi(error.uncertain ? '工單儲存結果待核對' : '工單未儲存', error.message, false);
      throw error;
    }
    if (version !== sessionVersion) {
      const error = new Error('登入已變更，請核對剛才的工單。'); error.uncertain = true; throw error;
    }
    const saved = { ...(baseline || {}), ...sent, id: order.id, _updatedAt: result.updatedAt };
    delete saved._operationId;
    if (Object.prototype.hasOwnProperty.call(result, 'createdAt')) saved.createdAt = result.createdAt;
    if (Object.prototype.hasOwnProperty.call(result, 'completedAt')) saved.completedAt = result.completedAt;
    for (const [field, value] of Object.entries(result.customerRelations || {})) {
      if (value) saved[field] = value;
      else delete saved[field];
    }
    if (result.orderNumber) saved.orderNumber = result.orderNumber;
    recordOrderConfirmation(saved, !!sent._operationId);
    return { ...result, order: saved };
  })();
  return operation.finally(() => orderSavesInFlight.delete(saveKey));
}

const orderReviews = new WeakMap();

export async function readOrderForReview(id) {
  const version = sessionVersion;
  if (!canSaveOrders()) throw new Error('請先登入有工單權限的帳號。');
  if (!id) throw new Error('缺少工單資料，請重新核對。');
  const wasListed = snapshots.orders?.has(id);
  let result;
  try {
    result = await requestWithTimeout(`/api/data/orders/${encodeURIComponent(id)}`,
      { headers: headers(), cache: 'no-store' }, '讀取工單逾時，請再核對一次。');
  } catch (error) {
    if (version !== sessionVersion) throw new Error('登入已變更，請重新核對。');
    if (error.httpStatus === 404) return null;
    throw error;
  }
  if (version !== sessionVersion || !canSaveOrders()) throw new Error('登入或工單權限已變更，請重新核對。');
  const item = result?.item;
  if (!result?.ok || item?.id !== id || !Number.isSafeInteger(item._updatedAt) || item._updatedAt <= 0) {
    throw new Error('無法確認伺服器回覆。');
  }
  orderReviews.set(item, { version, original: JSON.stringify(item), wasListed });
  return item;
}

function canApplyReview(item) {
  const review = orderReviews.get(item);
  if (!review || review.version !== sessionVersion || !canSaveOrders() || review.original !== JSON.stringify(item)) return false;
  const baseline = JSON.parse(snapshots.orders?.get(item.id) || 'null');
  const live = state.orders.find(row => row.id === item.id);
  if (!baseline) return !live && !review.wasListed;
  return live && !isRecordDirty('orders', live) && baseline._updatedAt <= item._updatedAt;
}

// Adopt only the server row actually displayed for comparison. Local form
// values remain outside shared state until the next conditional PUT succeeds.
export function acceptReviewedOrder(item) {
  if (!canApplyReview(item)) {
    const error = new Error('核對期間工單或登入狀態已變更，請重新比對。');
    error.conflict = true;
    throw error;
  }
  updateOrderSnapshot(item);
  return item._updatedAt;
}

export async function verifyOrderSave(payload, expectedVersion) {
  const version = sessionVersion;
  if (!payload?.id || !Number.isSafeInteger(Number(expectedVersion)) || Number(expectedVersion) < 0) throw new Error('工單資料或版本不完整。');
  const item = await readOrderForReview(payload.id);
  if (version !== sessionVersion) throw new Error('登入已變更，請重新核對。');
  if (!item) return { status: 'missing' };
  const ignored = new Set(['_updatedAt', '_expectedVersion', 'createdAt', 'sortOrder', 'updatedAt']);
  if (Number(expectedVersion) === 0 && !payload.orderNumber && /^WO-\d{8}-\d{3,}$/.test(item.orderNumber)) ignored.add('orderNumber');
  const matches = Object.keys(payload).filter(key => !ignored.has(key)).every(key => JSON.stringify(item[key]) === JSON.stringify(payload[key]));
  if (matches && item._updatedAt > Number(expectedVersion)) {
    if (!canApplyReview(item)) return { status: 'different', item };
    recordOrderConfirmation(item);
    return { status: 'saved', item };
  }
  return { status: 'different', item };
}

export function saveOrderSortOrder(ids, expectedVersions) {
  const version = sessionVersion;
  const operation = saveQueue.then(async () => {
    if (version !== sessionVersion) throw new Error('登入已變更，排序未儲存。');
    const orders = ids.map(id => {
      const row = state.orders.find(item => item.id === id);
      if (!row || isRecordDirty('orders', row)) throw new Error('工單仍有未儲存的修改，請先完成儲存再排序。');
      return { id, _expectedVersion: expectedVersions[id] ?? 0 };
    });
    setUi('排序儲存中', '整批同步', false);
    const result = await jsonRequest('/api/orders/reorder', {
      method:'POST', headers:headers(true), body:JSON.stringify({orders}),
    });
    if (version !== sessionVersion) return;
    for (const item of result.orders) {
      const row = state.orders.find(row => row.id === item.id);
      const baseline = JSON.parse(snapshots.orders.get(item.id) || 'null');
      // An incremental pull can already have applied a later version.
      if (!baseline || Number(baseline._updatedAt || 0) > Number(result.updatedAt)) continue;
      baseline.sortOrder = item.sortOrder;
      baseline._updatedAt = result.updatedAt;
      snapshots.orders.set(item.id, JSON.stringify(baseline));
      if (row) { row.sortOrder = item.sortOrder; row._updatedAt = result.updatedAt; }
    }
    refresh();
    setIdleSyncUi('整批排序');
  });
  saveQueue = operation.catch(error => {
    if (version === sessionVersion) setUi('排序未儲存', error.message, false);
  });
  return operation;
}

let queuedMove;
export function moveOrder(id, targetId, after = false) {
  const version = sessionVersion;
  // Only collapse consecutive unsent moves for the same row. Moves of
  // other rows can depend on the previous relative position.
  if (queuedMove?.id === id && queuedMove.version === version) queuedMove.superseded = true;
  const intent = queuedMove = {id, version};
  const operation = saveQueue.then(async () => {
    if (version !== sessionVersion) throw new Error('登入已變更，移動未儲存。');
    if (intent.superseded) return;
    if (intent === queuedMove) queuedMove = null;
    setUi('移動儲存中', '同步位置', false);
    let result;
    try {
      result = await jsonRequest('/api/orders/move', {
        method:'POST', headers:headers(true), body:JSON.stringify({id,targetId,after}),
      });
      if (!result || !Array.isArray(result.orders)) throw new Error('回應不完整');
    } catch (error) {
      // The server may have committed before a connection or server error.
      if (!error.httpStatus || error.httpStatus >= 500) error.uncertainMove = true;
      throw error;
    }
    if (version !== sessionVersion) return;
    for (const incoming of result.orders || []) {
      const index = state.orders.findIndex(row => row.id === incoming.id);
      if (index < 0) continue;
      const row = state.orders[index];
      const baseline = JSON.parse(snapshots.orders.get(row.id) || 'null');
      const remote = normalizeOrder(incoming);
      if (Number(baseline?._updatedAt || 0) > Number(remote._updatedAt || 0)) continue;
      const equal = (a,b) => JSON.stringify(a) === JSON.stringify(b);
      const unchanged = baseline && sameOrderBusiness(baseline,remote);
      if (equal(row,baseline) || unchanged) {
        const merged = {...remote};
        if (baseline) for (const key of Object.keys({...baseline,...row})) {
          if (['_updatedAt','sortOrder'].includes(key) || equal(row[key],baseline[key])) continue;
          if (key in row) merged[key]=row[key]; else delete merged[key];
        }
        state.orders[index]=merged;
        snapshots.orders.set(row.id,JSON.stringify(remote));
      } else if (baseline) {
        // Keep the old business version for an unresolved edit. A move must
        // never silently grant permission to overwrite somebody else's fields.
        row.sortOrder=remote.sortOrder;
        baseline.sortOrder=remote.sortOrder;
        snapshots.orders.set(row.id,JSON.stringify(baseline));
      }
    }
    refresh(new Set(['orders']));
    setIdleSyncUi('位置已同步');
  });
  saveQueue = operation.catch(error => {
    if (version === sessionVersion) setUi(error.uncertainMove ? '移動結果待核對' : '移動未儲存',error.message,false);
  });
  return operation;
}

function applyChange(change, loadedRows) {
  const key = REVERSE_ENTITY[change.entity];
  if (!key) return;
  if (['receivables', 'payables'].includes(key) && Number(change.updatedAt) <= state.financeSnapshotCursor) return;

  if (!loadedRows.has(key)) loadedRows.set(key, new Map((state[key] || []).map(row => [row.id, row])));
  const rows = loadedRows.get(key);
  const existing = rows.get(change.id);
  const baseline = snapshots[key] || new Map();
  const knownVersion = JSON.parse(baseline.get(change.id) || 'null')?._updatedAt || 0;
  // A pull started before our save can finish after it. Never downgrade a
  // snapshot or apply an older deletion from that delayed response.
  if (Number(change.updatedAt) <= Number(knownVersion)) return;
  const local = existing ? JSON.stringify(existing) : undefined;
  if (local !== baseline.get(change.id)) {
    if (key==='orders' && existing && !change.deleted && baseline.has(change.id)) {
      const remote=normalizeOrder({...change.data,id:change.id,_updatedAt:change.updatedAt});
      if (sameOrderBusiness(JSON.parse(baseline.get(change.id)),remote)) {
        existing.sortOrder=remote.sortOrder;
        existing._updatedAt=remote._updatedAt;
        baseline.set(change.id,JSON.stringify(remote));
      }
    }
    return;
  }
  if (change.deleted) {
    rows.delete(change.id);
    baseline.delete(change.id);
    return key;
  }

  if (!existing && rows.size >= 100 && !(['receivables', 'payables'].includes(key) && state.financeRecords)) return;
  let next = { ...(change.data || {}), id: change.id, _updatedAt: change.updatedAt };
  if (key === 'orders') next = normalizeOrder(next);
  if (key === 'customers') next = normalizeCustomer(next);
  if (key === 'priceRules') next = normalizePriceRule(next);
  rows.set(change.id, next);
  baseline.set(change.id, JSON.stringify(next));
  snapshots[key] = baseline;
  return key;
}

function updateFinanceSnapshot(changes) {
  if (!state.financeRecords) return;
  const updated = new Map();
  for (const change of changes) {
    const key = change.entity;
    if (!['orders', 'customers', 'audits'].includes(key) || Number(change.updatedAt) <= state.financeSnapshotCursor) continue;
    if (!updated.has(key)) updated.set(key, new Map((state.financeRecords[key] || []).map(row => [row.id, row])));
    const rows = updated.get(key);
    const previous = rows.get(change.id);
    if (previous && Number(previous._updatedAt) >= Number(change.updatedAt)) continue;
    if (change.deleted) rows.delete(change.id);
    else rows.set(change.id, { ...change.data, id: change.id, _updatedAt: change.updatedAt });
  }
  for (const [key, rows] of updated) state.financeRecords[key] = [...rows.values()];
}

export function pullServerState() {
  if (!state.authToken) return Promise.resolve();
  if (pullRequest?.version === sessionVersion) return pullRequest.promise;
  const entry = { version: sessionVersion };
  pullRequest = entry;
  entry.promise = pullServerChanges().catch(error => {
    if (entry.version === sessionVersion) setUi('同步失敗', error.message, false);
  }).finally(() => {
    if (pullRequest === entry) pullRequest = null;
  });
  return entry.promise;
}

async function pullServerChanges() {
  if (!state.authToken) return;
  const version = sessionVersion;
  if (!initializedRemote) {
    await saveQueue;
    if (version !== sessionVersion) return;
    await loadBootstrap();
    return;
  }

  try {
    const data = await jsonRequest(`/api/changes?since=${changeCursor}&limit=5000`, { headers: headers() });
    if (version !== sessionVersion) return;
    const timing = globalThis.performance;
    quietPulls = data.changes?.length ? 0 : quietPulls + 1;
    if (data.changes?.some(change => change.entity === 'customers')) state.customerRevision++;
    const mergeStart = timing?.now();
    const loadedRows = new Map();
    const changedKeys = new Set();
    for (const change of data.changes || []) {
      const key = applyChange(change, loadedRows);
      if (key) changedKeys.add(key);
      if (key === 'orders' && initialOrderDeletes) {
        if (change.deleted) initialOrderDeletes.add(change.id);
        else initialOrderDeletes.delete(change.id);
      }
    }
    for (const [key, rows] of loadedRows) {
      if (!changedKeys.has(key)) continue;
      const existingIds = new Set(state[key].map(row => row.id));
      const added = [];
      const retained = [];
      for (const [id, row] of rows) (existingIds.has(id) ? retained : added).push(row);
      state[key] = [...added.reverse(), ...retained];
    }
    changeCursor = Math.max(changeCursor, Number(data.cursor || 0));
    const financeUnlocked = Date.now() < state.financeUntil;
    if (financeUnlocked) {
      const changes = data.changes || [];
      if (financeDataRequest?.version === version) {
        for (const change of changes) {
          if (['orders', 'customers', 'receivables', 'payables', 'audits'].includes(change.entity)) {
            financeDataRequest.changes.push(change);
          }
        }
      }
      updateFinanceSnapshot(changes);
      if (changes.some(change => ['orders', 'receivables', 'payables', 'audits'].includes(change.entity))) state.financeRevision++;
      if (changes.some(change => ['orders', 'customers'].includes(change.entity))) state.financeInvoiceRevision++;
    } else if (state.financeUntil || state.financeRecords || state.financeOverview) {
      expireFinanceData();
    }
    if (version !== sessionVersion) return;
    if ((data.changes || []).some(change => change.entity === 'inventory')) {
      inventoryRevision++;
      const page = state.pagination.inventoryItems;
      if (page?.summary || page?.summaryStale) {
        delete page.summary;
        page.summaryStale = true;
      }
    }
    if (data.changes?.length) {
      timing?.measure?.('sanqing:sync-merge', { start: mergeStart, end: timing.now(), detail: { records: data.changes.length } });
      const entities = new Set(data.changes.map(change => change.entity));
      for (const entity of ['audits', 'events']) if (entities.has(entity)) state.logRevisions[entity]++;
      if (data.changes.some(change => change.entity === 'events' && (change.deleted || change.data?.kind === 'line_task'))) {
        state.lineTaskRevision++;
      }
      const renderStart = timing?.now();
      refresh(new Set([...entities].map(entity => REVERSE_ENTITY[entity] || entity)));
      timing?.measure?.('sanqing:sync-render', { start: renderStart, end: timing.now(), detail: { records: data.changes.length } });
      for (const name of ['sanqing:sync-merge', 'sanqing:sync-render']) {
        if (timing?.getEntriesByName?.(name).length >= 50) timing.clearMeasures(name);
      }
    }
    const inventoryPage = state.pagination.inventoryItems;
    // Retry a failed summary read on a later poll. Never show stale totals or
    // supersede a user's in-flight search, sort or unsaved local changes.
    if (inventoryPage?.summaryStale && inventoryPageRequest?.version !== version) {
      const inventory = document.getElementById('inventoryView');
      const query = document.getElementById('inventorySearch')?.value || '';
      const sort = document.getElementById('inventorySort')?.value;
      const baseline = snapshots.inventoryItems || new Map();
      const clean = state.inventoryItems.length === baseline.size &&
        state.inventoryItems.every(row => !isRecordDirty('inventoryItems', row));
      if (inventory && !inventory.classList.contains('hidden') && clean &&
          inventoryPage.query === query && inventoryPage.sort === sort) {
        void loadEntityPage('inventoryItems', inventoryPage.page, query, true,
          inventoryPage.pageCursors?.[inventoryPage.page]).catch(error => {
          if (version === sessionVersion) setUi('庫存摘要更新失敗', error.message, false);
        });
      }
    }
    setIdleSyncUi('增量同步');
    if ((!state.dashboardSummary && dashboardRequest?.version !== version) || (data.changes || []).some(change => dashboardEntities.has(change.entity))) {
      refreshDashboardInBackground();
    }
  } catch (err) {
    if (version === sessionVersion) setUi('同步失敗', err.message, false);
  }
}

// Polling remains active for writes outside the batch API and missed events.
let lastLiveSignal = 0;
function startLiveUpdates() {
  if (typeof window === 'undefined' || !window.TextDecoderStream) return;
  let active, retry, pending;
  async function connect() {
    clearTimeout(retry);
    clearTimeout(pending);
    active?.abort();
    lastLiveSignal = 0;
    const token = state.authToken;
    if (!token || document.hidden || !navigator.onLine) return;
    const controller = active = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 55000);
    let delay = 15000;
    try {
      const res = await fetch('/api/live', {headers:{Authorization:'Bearer ' + token},
        signal:controller.signal, cache:'no-store'});
      if ([204,401,403,404].includes(res.status)) { delay = 0; return; }
      if (!res.ok || !res.headers.get('Content-Type')?.includes('text/event-stream')) return;
      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = '', connected = false;
      while (controller === active) {
        const {value,done} = await reader.read();
        if (done) break;
        if (controller !== active) break;
        connected = true;
        lastLiveSignal = Date.now();
        buffer += value;
        const events = buffer.split('\n\n');
        buffer = events.pop();
        if (events.includes('data: changed') && controller === active) {
          clearTimeout(pending);
          pending = setTimeout(() => {
            if (controller === active && token === state.authToken) void pullServerState();
          }, 100);
        }
      }
      if (connected) delay = 1500;
    } catch { /* normal on disconnect */ }
    finally {
      clearTimeout(timeout);
      if (active === controller) lastLiveSignal = 0;
      if (delay && active === controller) retry = setTimeout(connect, delay);
    }
  }
  window.addEventListener('app:auth-changed', connect);
  window.addEventListener('online', connect);
  document.addEventListener('visibilitychange', connect);
  void connect();
}

export function startStoreSync() {
  bindServerSearch();
  if (syncTimer) return;
  startLiveUpdates();
  // Other tabs receive no record data and fetch under their own permissions.
  if (typeof window !== 'undefined' && window.BroadcastChannel) {
    try {
      orderChannel = new window.BroadcastChannel('sanqing-orders-v1');
      let timer;
      orderChannel.onmessage = event => {
        if (event.data !== 'changed' || document.hidden || !state.authToken) return;
        clearTimeout(timer);
        timer = setTimeout(() => { if (!document.hidden) void pullServerState(); }, 160);
      };
    } catch { /* private browsing can disable channels */ }
  }
  // Foreground tabs check sooner; one in-flight pull per session prevents a
  // slow connection from accumulating overlapping requests. Hidden tabs rest.
  let skippedIdleTick = false, lastCheck = 0;
  let lastActivity = Date.now();
  const active = () => { lastActivity = Date.now(); };
  document.addEventListener?.('pointerdown', active, { passive: true });
  document.addEventListener?.('keydown', active);
  syncTimer = setInterval(() => {
    const now = Date.now();
    const idle = quietPulls && now - lastActivity >= 3000 && !state.collaborating;
    if (document.hidden) return;
    if (idle && lastLiveSignal && now - lastLiveSignal < 12000) {
      if (now - lastCheck < 11500) return;
    } else if (idle && !skippedIdleTick) { skippedIdleTick = true; return; }
    skippedIdleTick = false;
    lastCheck = now;
    void pullServerState();
  }, 3000);
  document.addEventListener?.('visibilitychange', () => {
    if (!document.hidden) { active(); skippedIdleTick = false; void pullServerState(); }
  });
}

export function saveState() {
  normalizeStateData();
  cacheLoginUiSettings(state.settings);
  const version = sessionVersion;
  saveQueue = saveQueue.then(() => {
    if (version === sessionVersion) return pushChanges();
  }).catch((err) => {
    if (version !== sessionVersion) return;
    setUi(err.conflict ? '資料衝突，修改尚未儲存' : '儲存失敗', err.message, false);
    if (err.conflict) {
      const key = err.recordKey || err.message;
      const fingerprint = err.draftFingerprint || err.message;
      if (conflictNotices.get(key) !== fingerprint) {
        conflictNotices.set(key, fingerprint);
        window.alert?.(`${err.recordLabel ? `資料「${err.recordLabel}」：\n` : ''}${err.message}\n目前頁面的修改仍保留，請先複製備份，再重新整理並核對最新資料。`);
      }
    }
  });
  return saveQueue;
}

export function appendSystemEvent(message, level = 'info', meta = {}) {
  if (
    state.userRole !== 'admin'
    && Array.isArray(state.allowedViews)
    && !state.allowedViews.includes('notificationsView')
  ) {
    return;
  }

  state.systemEvents.unshift({
    id: crypto.randomUUID(),
    at: new Date().toISOString(),
    user: state.user || 'system',
    level,
    message,
    meta,
  });
}

export function getIntegrityReport() {
  const { duplicateNumbers: critical, missingNumbers: warning } = state.dashboardSummary || {};
  if (Number.isInteger(critical) && Number.isInteger(warning)) {
    return { total: critical + warning, critical, warning, info: 0, issues: [] };
  }
  const issues = [];
  const seen = new Set();

  state.orders.forEach((order) => {
    const no = (order.orderNumber || '').trim();
    if (!no) issues.push({ level: 'warning', text: '有工單缺少編號' });
    if (no && seen.has(no)) issues.push({ level: 'critical', text: `工單編號重複：${no}` });
    seen.add(no);
  });

  return {
    total: issues.length,
    critical: issues.filter((item) => item.level === 'critical').length,
    warning: issues.filter((item) => item.level === 'warning').length,
    info: 0,
    issues: issues.slice(0, 10),
  };
}

export function getOrderReceivableKey(order) {
  return (order.orderNumber || '').trim() || `ORDER-${order.id}`;
}

export function syncOrderToReceivables(order) {
  // The order API writes linked receivables using server permissions.
}
