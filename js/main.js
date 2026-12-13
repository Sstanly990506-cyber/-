import { bindWorkspaceTools } from './workspace-tools.js';
import { rememberMarker, setRememberMarker, logoutPending, setLogoutPending, rememberedSessionRequest, takeSessionRestore } from './browser-session.js';
import { $, daysSinceBusinessDate, getTodayText, COMPANY_INFO, MODULE_DEFINITIONS, isModuleEnabledInSettings } from './shared.js?v=20261203-code-improvements-4';
import { bindSettingsNavigation } from './settings-navigation.js?v=20261116-settings-1';
import { initializePresence } from './presence.js?v=20261023-collaboration-1';
import { applyUiSettings, bindSettingsEvents, renderSettings } from './settings.js?v=20261203-code-improvements-4';
import {
  state,
  configureStore,
  initializeStore,
  startStoreSync,
  saveState,
  saveRecordConfirmed,
  loadEntityPage,
  readOrderForReview,
  acceptReviewedOrder,
  pullServerState,
  hydrateBootstrap,
  setAuthToken,
  getIntegrityReport,
  appendSystemEvent,
} from './store.js?v=20261203-code-improvements-4';
import { renderCustomers, renderCustomerOptions, bindCustomerEvents } from './customers.js?v=20261128-operations-1';
import { startSaveQueue } from './save-queue.js';
import { withLoginDraftKey } from './order-drafts.js?v=20261126-workflow-1';
import { renderOrders, renderOrderScreen, clearOrderForm, bindOrderEvents, openOrderForEdit, prepareOrderLogout, resetOrderFormForAccountChange, cancelOrderRecognition } from './orders.js?v=20261203-code-improvements-4';
import { unlockFinanceSession } from './store.js?v=20261203-code-improvements-4';
function proactiveNotify() {
  return buildSystemAlerts();
}
const APP_BUILD = '20261203-code-improvements-4';
import { initializeLocalAi } from './local-ai.js?v=20261203-code-improvements-4';
const views = ['loginView', 'dashboardView', 'ordersView', 'customersView', 'tripsView', 'opsCenterView', 'inventoryView', 'notificationsView', 'financeView', 'auditView', 'settingsView'];
let internalViewsFragment = null;
let internalViewsMounted = true;
let storeSyncStarted = false;
let financeUnlockedUntil = 0;
let financeGatePending = false;
let activeViewId = 'loginView';
const moduleImports = {
  tripsView: () => import('./trips.js?v=20261203-code-improvements-4'),
  inventoryView: () => import('./inventory.js?v=20261203-code-improvements-5'),
  notificationsView: () => import('./notifications.js?v=20261203-code-improvements-4'),
  financeView: () => import('./finance.js?v=20261203-code-improvements-4'),
  auditView: () => import('./audit.js?v=20261003-system-audit-1'),
  opsCenterView: () => import('./ops-center.js?v=20261203-code-improvements-4'),
};
const lazyViews = {
  tripsView: async () => {
    const trips = await moduleImports.tripsView();
    trips.bindTripEvents(state, saveState, renderAll);
    viewEntries.set('tripsView', trips.loadTripOrders);
    return trips.renderTrips;
  },
  inventoryView: async () => {
    const inventory = await moduleImports.inventoryView();
    inventory.bindInventoryEvents(state, saveRecordConfirmed, loadEntityPage);
    return inventory.renderInventory;
  },
  notificationsView: async () => {
    const notifications = await moduleImports.notificationsView();
    notifications.bindNotificationEvents(state);
    viewEntries.set('notificationsView', notifications.refreshLineStatus);
    return notifications.renderNotifications;
  },
  financeView: async () => {
    const controls = [...$('financeView').querySelectorAll('button[data-finance-screen]')];
    for (const button of controls) button.disabled = true;
    const finance = await moduleImports.financeView();
    finance.bindFinanceEvents(state);
    for (const button of controls) button.disabled = false;
    return finance.renderFinance;
  },
  auditView: async () => {
    const audit = await moduleImports.auditView();
    audit.bindAuditEvents(state);
    return audit.renderAudits;
  },
  opsCenterView: async () => {
    const ops = await moduleImports.opsCenterView();
    ops.bindOpsCenterEvents();
    return ops.renderOpsCenter;
  },
};
const lazyRenders = new Map();
const lazyLoads = new Map();
const viewEntries = new Map();

function renderLazyView(view) {
  if (!isModuleEnabled(view)) return;
  if (lazyRenders.has(view)) {
    void lazyRenders.get(view)(state);
    return;
  }
  if (lazyLoads.has(view)) return;
  const status = $(view)?.querySelector('[data-module-load-status]') || document.createElement('p');
  status.dataset.moduleLoadStatus = '';
  status.className = 'sub';
  status.setAttribute('role', 'status');
  status.textContent = '載入中…';
  $(view)?.prepend(status);
  const load = lazyViews[view]().then(render => {
    lazyRenders.set(view, render);
    status.remove();
    if (activeViewId === view && state.authToken && hasViewPermission(view)) {
      renderAll();
      void viewEntries.get(view)?.(state);
    }
  }).catch(error => {
    console.error(error);
    status.textContent = '載入失敗，';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'btn';
    retry.textContent = '重試';
    retry.addEventListener('click', () => renderLazyView(view), { once: true });
    status.append(retry);
  }).finally(() => lazyLoads.delete(view));
  lazyLoads.set(view, load);
}
let loginInFlight = false;
let loginAttemptId = 0;
// Non-sensitive marker only; credentials are never placed in JS storage.
let rememberedCookiePossible = rememberMarker() !== false;
let logoutInFlight = false;
const ROLE_PERMS = {
  admin: ['dashboardView', 'ordersView', 'customersView', 'tripsView', 'opsCenterView', 'inventoryView', 'notificationsView', 'financeView', 'auditView'],
  ops: ['dashboardView', 'ordersView', 'customersView', 'tripsView', 'opsCenterView', 'inventoryView', 'notificationsView'],
  finance: ['dashboardView', 'financeView', 'notificationsView'],
  audit: ['dashboardView', 'auditView', 'notificationsView'],
  driver: ['dashboardView', 'tripsView'],
  viewer: ['dashboardView', 'notificationsView'],
};

function setBuildVersion() {
  const el = $('buildVersion');
  if (el) el.textContent = `版本：${APP_BUILD}`;
}

function applySyncUi({ badgeText, detailText, ok }) {
  const badges = [$('syncBadge'), ...document.querySelectorAll('.sync-badge-global')].filter(Boolean);
  badges.forEach((b) => {
    b.textContent = badgeText;
    b.classList.toggle('ok', !!ok);
  });
  const detail = $('syncDetail');
  if (detail) detail.textContent = detailText;
  document.querySelectorAll('.sync-detail-global').forEach((el) => {
    el.textContent = detailText;
  });
}

function getRolePerms() {
  if (state.userRole === 'admin') return [...ROLE_PERMS.admin, 'settingsView'];
  if (Array.isArray(state.allowedViews)) return ['dashboardView', ...state.allowedViews];
  return ROLE_PERMS[state.userRole || 'viewer'] || ROLE_PERMS.viewer;
}

function isModuleEnabled(viewId) {
  if (!viewId || !viewId.endsWith('View') || viewId === 'settingsView' || viewId === 'dashboardView' || viewId === 'loginView') return true;
  return isModuleEnabledInSettings(state.settings, viewId);
}

function hasViewPermission(viewId) {
  if (viewId === 'loginView' || viewId === 'dashboardView') return true;
  if (viewId === 'settingsView') return state.userRole === 'admin';
  if (!isModuleEnabled(viewId)) return false;
  if (!Array.isArray(state.allowedViews) && state.settings?.openAccess) return true;
  return getRolePerms().includes(viewId);
}

async function callUserApi(payload) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 30000);
  let res;
  try {
    res = await fetch(payload.remember ? '/api/session/remember' : '/api/users', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
  } catch (err) {
    if (err?.name === 'AbortError') throw new Error('登入逾時，伺服器超過 30 秒沒有回應，請重新按一次。');
    throw err;
  } finally {
    window.clearTimeout(timeout);
  }
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok || !data?.ok) {
    const err = new Error(data?.error || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return { account: data.account, token: data.token || '', bootstrap: data.bootstrap || null };
}

function enterAuthenticatedSession(account, token, bootstrap) {
  resetAuthenticatedSync();
  state.user = account.display || account.username;
  state.userRole = account.role || 'viewer';
  state.allowedViews = Array.isArray(account.allowedViews) ? account.allowedViews : null;
  mountInternalViews();
  const key = bootstrap?.orderDraftKey;
  if (bootstrap) delete bootstrap.orderDraftKey;
  withLoginDraftKey(key, () => setAuthToken(token, account.id));
  startSaveQueue(state, bootstrap?.saveQueue, renderAll, pullServerState);
  if (bootstrap) delete bootstrap.saveQueue;
  if (bootstrap) hydrateBootstrap(bootstrap, '登入預載', false);
  const prefix = state.settings?.welcomePrefix || '你好';
  $('welcomeText').textContent = `${prefix}，${state.user}（${state.userRole}）`;
  const landing = state.settings?.defaultLandingView || 'dashboardView';
  showView(hasViewPermission(landing) ? landing : 'dashboardView');
}

async function restoreRememberedSession() {
  if (!logoutPending() && rememberMarker() !== true) return;
  const attemptId = ++loginAttemptId;
  loginInFlight = true;
  setLoginBusy(true);
  try {
    if (logoutPending()) {
      // A reload or network loss interrupted logout. Clear the cookie first;
      // never restore it, even when it is still valid on the server.
      await rememberedSessionRequest('logout');
      if (attemptId === loginAttemptId) { rememberedCookiePossible = false; setLogoutPending(false); setRememberMarker(false); }
      return;
    }
    const session = await takeSessionRestore();
    if (attemptId !== loginAttemptId) return;
    rememberedCookiePossible = true;
    enterAuthenticatedSession(session.account, session.token, session.bootstrap);
    startAuthenticatedSync().catch(err => applySyncUi({ badgeText: '同步失敗', detailText: err?.message || '背景載入失敗', ok: false }));
  } catch (error) {
    if (attemptId !== loginAttemptId) return;
    if (error.status === 401 || error.status === 403) { rememberedCookiePossible = false; setRememberMarker(false); }
  } finally {
    if (attemptId === loginAttemptId) { loginInFlight = false; setLoginBusy(false); }
  }
}

let shortcutsDirty = true;
function viewCounts(visit) {
  if (!state.accountId || !state.authToken) return {};
  try {
    const key = 'sanqing.favorites.' + state.accountId;
    const counts = JSON.parse(localStorage.getItem(key) || '{}');
    if (visit) {
      counts[visit] = (Number(counts[visit]) || 0) + 1;
      localStorage.setItem(key,JSON.stringify(counts));
      shortcutsDirty = true;
    }
    return counts || {};
  } catch { return {}; }
}

function renderShortcuts() {
  const visibleModules = MODULE_DEFINITIONS.filter(module =>
    !['loginView','dashboardView','settingsView'].includes(module.id) && hasViewPermission(module.id));
  const counts = viewCounts();
  const shortcuts = $('frequentViews');
  const favorites = visibleModules.filter(m => counts[m.id] >= 2)
    .sort((a,b) => counts[b.id] - counts[a.id]).slice(0,3);
  shortcuts.hidden = !favorites.length;
  shortcuts.replaceChildren(...favorites.map(module => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn small';
    button.textContent = '常用 · ' + (state.settings?.moduleLabels?.[module.id] || module.label);
    button.onclick = () => { if (hasViewPermission(module.id)) openDashboardTarget(module.id); };
    return button;
  }));
}

function renderDashboardNavCards() {
  const grid = $('dashboardNavGrid');
  if (!grid) return;
  const visibleModules = MODULE_DEFINITIONS
    .filter((module) => module.id !== 'settingsView' && module.id !== 'dashboardView' && module.id !== 'loginView')
    .filter((module) => isModuleEnabled(module.id) && hasViewPermission(module.id));

  grid.replaceChildren(...visibleModules.map((module) => {
    const label = state.settings?.moduleLabels?.[module.id] || module.label;
    const icon = state.settings?.moduleIcons?.[module.id] || module.icon || '⚙️';
    const button = document.createElement('button');
    button.className = 'nav-card';
    button.type = 'button';
    button.dataset.target = module.id;
    button.addEventListener('click', () => openDashboardTarget(module.id));
    const iconNode = document.createElement('span');
    iconNode.className = 'nav-card-icon';
    iconNode.textContent = icon;
    const labelNode = document.createElement('strong');
    labelNode.textContent = label;
    button.append(iconNode, labelNode);
    return button;
  }));
}

function applyRoleUi() {
  renderDashboardNavCards();
  shortcutsDirty = true;
  $('settingsBtn')?.classList.toggle('hidden', state.userRole !== 'admin');
  $('dashboardPriorities')?.classList.toggle('hidden', state.userRole === 'driver');
  document.querySelectorAll('.nav-card').forEach((card) => {
    const targetView = card.dataset.target;
    const enabled = isModuleEnabled(targetView);
    const allowed = hasViewPermission(targetView);
    card.hidden = !enabled || !allowed;
    card.disabled = !enabled;
    card.classList.toggle('is-locked', !allowed);
    card.classList.toggle('is-hidden-module', !enabled);
    card.title = !enabled ? '此模組已在設定中停用' : allowed ? '' : '目前帳號沒有此模組權限';
    card.style.opacity = enabled ? (allowed ? '1' : '0.5') : '0';
    card.style.cursor = enabled ? 'pointer' : 'not-allowed';
  });

  MODULE_DEFINITIONS.forEach((module) => {
    const enabled = isModuleEnabled(module.id);
    document.querySelectorAll(`[data-open-view="${module.id}"]`).forEach((btn) => {
      const allowed = hasViewPermission(module.id);
      btn.classList.toggle('hidden', !enabled || !allowed);
      if ('disabled' in btn) btn.disabled = !enabled || !allowed;
    });
    if (!enabled) $(module.id)?.classList.add('hidden');
  });
}


function unmountInternalViews() {
  if (!internalViewsMounted) return;
  internalViewsFragment = document.createDocumentFragment();
  views.filter((viewId) => viewId !== 'loginView').forEach((viewId) => {
    const el = $(viewId);
    if (el) internalViewsFragment.appendChild(el);
  });
  internalViewsMounted = false;
}

function mountInternalViews() {
  if (internalViewsMounted || !internalViewsFragment) return;
  const main = document.querySelector('main');
  if (!main) return;
  main.appendChild(internalViewsFragment);
  internalViewsMounted = true;
}

function setLoginBusy(isBusy) {
  const form = $('loginForm');
  if (!form) return;
  form.setAttribute('aria-busy', isBusy ? 'true' : 'false');
  form.querySelectorAll('input, button').forEach((el) => {
    el.disabled = isBusy;
  });
  const submit = form.querySelector('button[type="submit"]');
  if (submit) {
    if (!submit.dataset.idleText) submit.dataset.idleText = submit.textContent || '登入';
    submit.textContent = isBusy ? '登入中...' : submit.dataset.idleText;
  }
}

function resetAuthenticatedSync() {
  storeSyncStarted = false;
}

async function startAuthenticatedSync() {
  if (!storeSyncStarted) {
    startStoreSync();
    storeSyncStarted = true;
  }
  await pullServerState();
}

function buildSystemAlerts() {
  const alerts = [];
  const openOrders = state.orders.filter((o) => !['已完成', '已送出', '已取消'].includes(o.status || '未完成'));

  const orderWarningDays = Number(state.settings?.orderWarningDays || 3);
  const receivableOverdueDays = Number(state.settings?.receivableOverdueDays || 30);
  const payableWarningDays = Number(state.settings?.payableWarningDays || 14);

  openOrders.filter((o) => daysSinceBusinessDate(o.orderDate) >= orderWarningDays).slice(0, 5)
    .forEach((o) => alerts.push({ level: 'warning', module: '工單', text: `工單 ${o.orderNumber || '-'} 已超過交貨日期 ${daysSinceBusinessDate(o.orderDate)} 天（門檻 ${orderWarningDays} 天）` }));

  openOrders.filter((o) => !o.address || Number(o.totalPrice || 0) <= 0).slice(0, 5)
    .forEach((o) => alerts.push({ level: 'info', module: '工單', text: `工單 ${o.orderNumber || '-'} 建議補齊${!o.address ? '地址' : ''}${!o.address && Number(o.totalPrice || 0) <= 0 ? '、' : ''}${Number(o.totalPrice || 0) <= 0 ? '總價' : ''}` }));

  state.receivables
    .map((r) => ({ ...r, remain: Math.max(0, Number(r.amount || 0) - Number(r.received || 0)) }))
    .filter((r) => r.remain > 0 && daysSinceBusinessDate(r.date) >= receivableOverdueDays).slice(0, 5)
    .forEach((r) => alerts.push({ level: 'critical', module: '財經', text: `應收逾期 ${daysSinceBusinessDate(r.date)} 天：${r.customer || '-'} / ${r.orderNumber || '-'} / 未收 ${r.remain.toLocaleString()}` }));

  state.payables
    .map((p) => ({ ...p, unpaid: Math.max(0, Number(p.amount || 0) - Number(p.paid || 0)) }))
    .filter((p) => p.unpaid > 0 && daysSinceBusinessDate(p.date) >= payableWarningDays).slice(0, 5)
    .forEach((p) => alerts.push({ level: 'warning', module: '財經', text: `應付待付款：${p.vendor || '-'} / ${p.item || '-'} / 未付 ${p.unpaid.toLocaleString()}` }));

  const inactiveNames = new Set(state.customers.filter((c) => c.active === false).map((c) => (c.name || '').trim()));
  openOrders
    .filter((o) => inactiveNames.has((o.upstream || '').trim()) || inactiveNames.has((o.downstream || '').trim()))
    .slice(0, 5)
    .forEach((o) => alerts.push({ level: 'warning', module: '客戶', text: `工單 ${o.orderNumber || '-'} 使用了停用客戶` }));

  const inventoryWarnings = state.inventoryItems.filter((item) => Number(item.stock || 0) <= Number(item.safetyStock || 0));
  inventoryWarnings.slice(0, 5).forEach((item) => alerts.push({ level: 'warning', module: '庫存', text: `${item.material || '-'} 庫存偏低：${item.stock || 0} / 安全量 ${item.safetyStock || 0}` }));

  const today = getTodayText();
  const priceChangesToday = state.audits.filter((a) => a.field === '總價' && Number.isFinite(Date.parse(a.changedAt)) && getTodayText(new Date(a.changedAt)) === today);
  if (priceChangesToday.length >= 3) alerts.push({ level: 'critical', module: '稽核', text: `今日總價異動 ${priceChangesToday.length} 筆` });

  const integrity = getIntegrityReport();
  if (integrity.critical > 0) alerts.push({ level: 'critical', module: '資料完整性', text: `完整性問題 ${integrity.critical} 筆` });

  return alerts;
}

const taipeiClock = new Intl.DateTimeFormat('zh-TW', {
  timeZone: 'Asia/Taipei', hourCycle: 'h23',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
});

function updateDashboardClock() {
  const clock = $('dashboardClock');
  if (!clock) return;
  const now = new Date();
  const dateTime = `${getTodayText(now)}T${taipeiClock.format(now)}+08:00`;
  if (clock.dateTime === dateTime) return;
  clock.dateTime = dateTime;
  clock.textContent = `${dateTime.slice(0, 10)} ${dateTime.slice(11, 19)}`;
}

function renderDashboard() {
  updateDashboardClock();
  const summary = state.dashboardSummary;
  const pending = summary?.pendingOrders ?? '—';
  const financeLocked = Date.now() >= state.financeUntil || summary?.financeLocked !== false;
  const pendingReceivables = financeLocked ? '待解鎖' : (summary?.pendingReceivables ?? '—');
  const pendingPayables = financeLocked ? '待解鎖' : (summary?.pendingPayables ?? '—');
  const alerts = proactiveNotify();
  const integrity = getIntegrityReport();
  const moduleCount = MODULE_DEFINITIONS.filter((module) => isModuleEnabled(module.id) && hasViewPermission(module.id)).length;
  const summaries = {
    admin: [
      ['未完成工單', pending, 'ordersView'],
      ['低庫存', summary?.lowInventory ?? '—', 'inventoryView'],
      ['重要提醒', alerts.length, 'notificationsView'],
    ],
    ops: [
      ['未完成工單', pending, 'ordersView'],
      ['低庫存', summary?.lowInventory ?? '—', 'inventoryView'],
      ['重要提醒', alerts.length, 'notificationsView'],
    ],
    finance: [
      ['待收款項', pendingReceivables, 'financeView'],
      ['待付款項', pendingPayables, 'financeView'],
      ['重要提醒', alerts.length, 'notificationsView'],
    ],
    audit: [
      ['完整性問題', integrity.total, 'auditView'],
      ['稽核紀錄', summary?.auditCount ?? '—', 'auditView'],
      ['重要提醒', alerts.length, 'notificationsView'],
    ],
    viewer: [
      ['今日交貨工單', summary?.todayOrders ?? '—', null],
      ['重要提醒', alerts.length, 'notificationsView'],
      ['可用功能', moduleCount, null],
    ],
  };
  summaries.driver = [
    ['車趟系統', '可使用', 'tripsView'],
    ['可用功能', moduleCount, null],
    ['工單資訊', '已隱藏', null],
  ];
  (summaries[state.userRole] || summaries.viewer).forEach(([label, value, target], index) => {
    const position = index + 1;
    if ($(`dashPriorityLabel${position}`)) $(`dashPriorityLabel${position}`).textContent = label;
    if ($(`dashPriorityValue${position}`)) $(`dashPriorityValue${position}`).textContent = String(value);
    const button = document.querySelectorAll('[data-dashboard-target]')[index];
    if (button) {
      button.dataset.dashboardTarget = target || '';
      button.disabled = !target || !hasViewPermission(target);
    }
  });

}

let appliedUiSettings = '';

const viewRecords = {
  customersView: ['customers'], ordersView: ['orders', 'customers', 'priceRules', 'aiCorrections'],
  tripsView: ['orders', 'customers'], inventoryView: ['inventoryItems'], opsCenterView: ['orders'],
  financeView: ['orders', 'customers', 'receivables', 'payables', 'audits'],
  notificationsView: ['systemEvents', 'lineDestinations'], auditView: ['audits'],
};

function renderAll(changedKeys = null) {
  if (!state.user) return;
  mountInternalViews();
  const uiSettings = JSON.stringify([state.user, state.userRole, state.allowedViews, state.settings]);
  if (appliedUiSettings !== uiSettings) {
    applyUiSettings(state);
    applyRoleUi();
    appliedUiSettings = uiSettings;
  }
  if (activeViewId && activeViewId !== 'loginView' && !hasViewPermission(activeViewId)) {
    views.forEach((viewId) => $(viewId)?.classList.add('hidden'));
    $('dashboardView')?.classList.remove('hidden');
    activeViewId = 'dashboardView';
  }
  if (changedKeys instanceof Set && !viewRecords[activeViewId]?.some(key => changedKeys.has(key))) return;
  switch (activeViewId) {
    case 'dashboardView':
      if (shortcutsDirty) { renderShortcuts(); shortcutsDirty = false; }
      renderDashboard();
      break;
    case 'customersView':
      if (isModuleEnabled('customersView')) renderCustomers(state);
      break;
    case 'ordersView':
      if (isModuleEnabled('ordersView')) {
        // A background confirmation must not rebuild the next order's form.
        if (changedKeys?.size === 1 && changedKeys.has('orders') && state.orderScreen !== 'list') break;
        renderOrders(state, renderCustomerOptions);
        if (!changedKeys || state.orderScreen !== 'list') renderOrderScreen(state);
      }
      break;
    case 'auditView':
      renderLazyView('auditView');
      break;
    case 'financeView':
      if (Date.now() < financeUnlockedUntil) renderLazyView('financeView');
      break;
    case 'tripsView':
    case 'opsCenterView':
    case 'inventoryView':
    case 'notificationsView':
      renderLazyView(activeViewId);
      break;
    case 'settingsView':
      if (state.userRole === 'admin') renderSettings(state);
      break;
  }
  applyViewMotion();
}

function applyViewMotion() {
  const panel = activeViewId ? $(activeViewId) : null;
  if (!panel || panel.classList.contains('hidden')) return;
  const motionItems = panel.querySelectorAll([
    '.card',
    '.nav-card',
    '.dashboard-priority',
    '.kpi',
    '.finance-action-card',
    '.settings-module-nav-card',
    '.permission-chip',
    '.list li',
    '.table-wrap tbody tr',
  ].join(','));
  motionItems.forEach((item, index) => {
    item.classList.add('motion-item');
    item.style.setProperty('--motion-index', String(Math.min(index, 18)));
  });
}

function showView(id) {
  if (id !== 'loginView' && !state.user) {
    alert('請先登入系統。');
    return;
  }
  if (id !== 'loginView' && !hasViewPermission(id)) {
    appendSystemEvent(`權限拒絕：嘗試進入 ${id}`, 'warning', { role: state.userRole || 'viewer' });
    saveState();
    alert('此帳號沒有此模組權限。');
    return;
  }
  if (id !== 'loginView') mountInternalViews();
  if (activeViewId === 'ordersView' && id !== 'ordersView') cancelOrderRecognition();
  const started = performance.now();
  if (activeViewId !== id && !['loginView','dashboardView','settingsView'].includes(id)) viewCounts(id);
  activeViewId = id;
  if (id === 'dashboardView') shortcutsDirty = true;
  views.forEach((v) => $(v)?.classList.add('hidden'));
  const panel = $(id);
  panel?.classList.remove('hidden');
  panel?.classList.remove('view-entering');
  if (panel && id !== 'loginView') {
    window.requestAnimationFrame(() => {
      if (activeViewId !== id) return;
      panel.classList.add('view-entering');
      performance.clearMeasures('sanqing:page');
      performance.measure('sanqing:page',{start:started});
    });
  }
  if (id === 'ordersView') {
    state.orderScreen = 'list';
  }
  if (id === 'financeView') {
    state.financeScreen = 'main';
  }
  renderAll();
  if (isModuleEnabled(id)) void viewEntries.get(id)?.(state);
  if (id === 'inventoryView' && isModuleEnabled('inventoryView')) {
    const owner = state.authToken;
    void loadEntityPage('inventoryItems', 1, $('inventorySearch')?.value || '').catch(error => {
      if (state.authToken === owner) $('inventoryOperationStatus').textContent = `庫存載入失敗：${error.message}`;
    });
  }
}

function openDashboardTarget(id) {
  if (!id) return;
  if (id === 'financeView') openFinanceGate();
  else showView(id);
}

async function verifyFinancePassword(password) {
  const token = state.authToken;
  const res = await fetch('/api/users', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(state.authToken ? { Authorization: `Bearer ${state.authToken}` } : {}) },
    body: JSON.stringify({ action: 'verify_finance_password', password }),
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok || !data?.ok) throw new Error(data?.error || `HTTP ${res.status}`);
  if (token !== state.authToken) throw new Error('登入已變更，請重新解鎖財務。');
  await unlockFinanceSession(data.token, data.financeUntil);
  financeUnlockedUntil = state.financeUntil;
}

async function openFinanceGate() {
  if (financeGatePending) return;
  if (!hasViewPermission('financeView')) return alert(isModuleEnabled('financeView') ? '此帳號沒有財經模組權限。' : '財經模組目前已停用。');
  if (Date.now() >= financeUnlockedUntil) {
    const password = window.prompt('請輸入財經系統額外密碼');
    if (!password) return;
    financeGatePending = true;
    try {
      await verifyFinancePassword(password);
      financeUnlockedUntil = state.financeUntil;
      appendSystemEvent('財經系統額外密碼驗證成功', 'info', { role: state.userRole || 'viewer' });
      saveState();
    } catch (err) {
      appendSystemEvent('財經系統額外密碼驗證失敗', 'warning', { role: state.userRole || 'viewer' });
      saveState();
      return alert(err?.message === 'finance role required' ? '此帳號沒有財經模組權限。' : err?.message === 'invalid finance password' ? '財經系統密碼錯誤或尚未設定。' : err?.message || '財務資料讀取失敗，請稍後重試。');
    } finally {
      financeGatePending = false;
    }
  }
  showView('financeView');
}

function bindCoreEvents() {
  // Warm code only after an intentional hover or keyboard focus. Never fetch records here.
  const warmed = new Set();
  let warmTimer;
  const selector = '#dashboardView [data-target], #dashboardView [data-dashboard-target]';
  const warm = event => {
    const link = event.target.closest?.(selector);
    if (!link || link.contains(event.relatedTarget) || navigator.connection?.saveData) return;
    const view = link.dataset.target || link.dataset.dashboardTarget;
    if (!Object.hasOwn(moduleImports, view) || warmed.has(view)) return;
    clearTimeout(warmTimer);
    warmTimer = setTimeout(() => {
      if (!state.authToken || activeViewId !== 'dashboardView' || !hasViewPermission(view)
        || !link.matches(':hover,:focus-within') || lazyLoads.has(view) || lazyRenders.has(view)) return;
      warmed.add(view);
      moduleImports[view]().catch(() => warmed.delete(view));
    }, 140);
  };
  document.addEventListener('pointerover', warm);
  document.addEventListener('focusin', warm);
  state.canOpenOrders = () => hasViewPermission('ordersView');
  bindWorkspaceTools(state, hasViewPermission, openDashboardTarget, pullServerState);
  $('loginForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (loginInFlight) return;
    const username = $('username').value.trim();
    const password = $('password').value;
    const remember = !!$('rememberLogin')?.checked;
    if (!username || !password) return alert('請輸入帳號與密碼');
    const loginStarted = performance.now();

    let account = null;
    let token = '';
    let bootstrap = null;
    loginInFlight = true;
    const attemptId = ++loginAttemptId;
    setLoginBusy(true);
    try {
      if (remember) {
        // Mark cleanup before touching the cookie. If the request is lost or a
        // different account's old cookie survives, reload must not restore it.
        if (!setLogoutPending(true)) throw new Error('瀏覽器未允許儲存裝置設定，無法記住登入；請取消勾選後重新登入。');
        if (!setRememberMarker(true)) throw new Error('瀏覽器未允許儲存裝置設定，無法記住登入；請取消勾選後重新登入。');
      }
      const session = await callUserApi({ action: 'login', username, password, remember });
      account = session.account;
      token = session.token;
      bootstrap = session.bootstrap;
      if (remember) {
        const verified = await rememberedSessionRequest('restore?verify=1');
        if (verified.token !== token) throw new Error('瀏覽器未接受這次的記住登入，請檢查瀏覽器設定後重試。');
        rememberedCookiePossible = true;
        setLogoutPending(false);
      } else if (rememberedCookiePossible || logoutPending()) {
        // An old or unreachable cookie must never silently restore a different
        // account after a later login that did not select remember.
        await rememberedSessionRequest('logout');
        rememberedCookiePossible = false;
        setLogoutPending(false);
        setRememberMarker(false);
      }
    } catch (err) {
      if (attemptId === loginAttemptId) {
        loginInFlight = false;
        setLoginBusy(false);
      }
      if (err?.status === 401 || err?.status === 403) return alert('伺服器拒絕登入或權限不足，請確認帳號權限設定。');
      return alert(err?.message || '登入失敗，請確認帳號密碼');
    }

    if (attemptId !== loginAttemptId) return;
    enterAuthenticatedSession(account, token, bootstrap);
    performance.clearMeasures('sanqing:login-to-view');
    performance.measure('sanqing:login-to-view', { start: loginStarted, end: performance.now() });
    loginInFlight = false;
    setLoginBusy(false);
    startAuthenticatedSync().then(() => {
      if (attemptId !== loginAttemptId) return;
      appendSystemEvent(`使用者登入：${state.user}`, 'info', { role: state.userRole });
      saveState();
    }).catch((err) => {
      if (attemptId !== loginAttemptId) return;
      applySyncUi({ badgeText: '同步失敗', detailText: err?.message || '背景載入失敗', ok: false });
    });
  });

  document.querySelectorAll('[data-dashboard-target]').forEach((button) => {
    button.addEventListener('click', () => openDashboardTarget(button.dataset.dashboardTarget));
  });
  document.querySelectorAll('[data-open-view]').forEach((button) => {
    button.addEventListener('click', () => showView(button.dataset.openView));
  });

  $('logoutBtn')?.addEventListener('click', async () => {
    if (logoutInFlight) return;
    logoutInFlight = true;
    const wasPending = logoutPending();
    const needsCleanup = rememberedCookiePossible || wasPending;
    const marked = needsCleanup && setLogoutPending(true);
    let draftReady = false;
    try { draftReady = await prepareOrderLogout(); } catch { draftReady = false; }
    if (!draftReady && !window.confirm('目前無法保存工單草稿。若現在登出，畫面上的未儲存內容可能遺失；確定仍要登出嗎？')) {
      if (marked && !wasPending) setLogoutPending(false);
      logoutInFlight = false;
      return;
    }
    let pendingCleanup = false;
    if (needsCleanup) {
      try { await rememberedSessionRequest('logout'); rememberedCookiePossible = false; setLogoutPending(false); setRememberMarker(false); }
      catch {
        if (!marked) { logoutInFlight = false; return alert('無法清除這台裝置的記住登入，請確認網路後再按登出。'); }
        pendingCleanup = true;
      }
    }
    appendSystemEvent(`使用者登出：${state.user || 'unknown'}`, 'info', { role: state.userRole || 'viewer' });
    saveState();
    loginAttemptId += 1;
    loginInFlight = false;
    setLoginBusy(false);
    resetAuthenticatedSync();
    state.user = null;
    state.userRole = 'viewer';
    state.allowedViews = null;
    financeUnlockedUntil = 0;
    resetOrderFormForAccountChange();
    setAuthToken(null);
    showView('loginView');
    unmountInternalViews();
    logoutInFlight = false;
    if (pendingCleanup) alert('已在此頁登出。網路恢復後會清除記住登入；完成前不會自動登入。');
  });

  document.querySelectorAll('[data-back]').forEach((btn) => btn.addEventListener('click', () => showView('dashboardView')));

  window.addEventListener('keydown', (e) => {
    if (!state.settings?.enableKeyboardShortcut) return;
    if (typeof e.key !== 'string' || e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey) return;
    if (e.target instanceof Element && e.target.closest('input, textarea, select, [contenteditable]')) return;
    if (e.key.toLowerCase() === 'a' && $('dashboardView') && !$('dashboardView').classList.contains('hidden')) showView('auditView');
  });
}

window.addEventListener('app:session-expired', () => { if (state.user) $('logoutBtn')?.click(); });
window.addEventListener('app:finance-locked', () => {
  financeUnlockedUntil = 0;
  state.financeRecords = null;
  if (state.user) showView('dashboardView');
});

try {
  initializeLocalAi({
    onDemoLogin: async ({ account, token, bootstrap }) => {
      resetAuthenticatedSync();
      state.user = account.display;
      state.userRole = account.role;
      state.allowedViews = account.allowedViews;
      mountInternalViews();
      setAuthToken(token, account.id);
      hydrateBootstrap(bootstrap, '本機假資料');
      $('welcomeText').textContent = '本機假資料示範（不是正式資料）';
      showView('dashboardView');
      await startAuthenticatedSync();
    },
    onDataChanged: async () => { await pullServerState(); renderAll(); },
  });
  configureStore({
    refreshFn: renderAll, syncUiFn: applySyncUi,
    initialPageFn: (key) => {
      if (key === 'orders' && activeViewId === 'ordersView' && state.orderScreen === 'list') renderAll();
    },
    dashboardRefreshFn: () => { if (activeViewId === 'dashboardView') renderDashboard(); },
  });
  initializePresence({state,getView:()=>activeViewId});
  setBuildVersion();
  initializeStore();
  clearOrderForm();
  bindCoreEvents();
  bindCustomerEvents(state, saveRecordConfirmed, renderAll);
  bindOrderEvents(state, saveState, renderAll);
  bindSettingsEvents(state, saveState, renderAll);
  bindSettingsNavigation();
  window.addEventListener('app:open-order-detail', async (e) => {
    const orderId = e.detail?.orderId;
    if (!orderId) return;
    if (!hasViewPermission('ordersView')) { alert('此帳號沒有工單模組權限。'); return; }
    const owner = state.authToken;
    const origin = activeViewId;
    const current = () => state.authToken === owner && activeViewId === origin;
    try {
      if (!state.orders.some(order => order.id === orderId)) {
        const order = await readOrderForReview(orderId);
        if (!current()) return;
        if (!order) throw new Error('這張工單已不存在，請更新營運中心後再試。');
        acceptReviewedOrder(order);
      }
      if (!current()) return;
      showView('ordersView');
      openOrderForEdit(state, orderId);
    } catch (error) {
      if (current()) alert(error.message);
    }
  });
  window.__appBootstrapped = true;
  unmountInternalViews();
  showView('loginView');
  setLoginBusy(false);
  restoreRememberedSession();

  setInterval(() => {
    if (activeViewId === 'dashboardView' && !document.hidden) updateDashboardClock();
  }, 1000);
  document.addEventListener('visibilitychange', () => {
    if (activeViewId === 'dashboardView' && !document.hidden) updateDashboardClock();
  });
  setInterval(() => {
    if (!$('dashboardView')?.classList.contains('hidden')) renderDashboard();
  }, 60000);
} catch (err) {
  window.__appBootstrapped = false;
  throw err;
}
