import { $, MODULE_DEFINITIONS, applyRuntimeBranding, getDefaultSettings, getModuleMeta, mergeSettings, isModuleEnabledInSettings } from './shared.js?v=20261203-code-improvements-4';
import { createBusyAction } from './busy-action.js?v=20261023-busy-actions-1';
import { readApiJson, writeApiJson } from './api-read.js?v=20261203-code-improvements-5';

// A masked, transient input: never persist credentials in settings or browser storage.
function askAdminPassword() {
  return new Promise((resolve, reject) => {
    const dialog = document.createElement('dialog');
    dialog.setAttribute('aria-label', '再次驗證管理員身分');
    dialog.className = 'order-actions-dialog';
    dialog.style.width = 'min(400px, calc(100% - 32px))';
    const form = document.createElement('form');
    const title = document.createElement('h3');
    title.textContent = '再次驗證管理員身分';
    const label = document.createElement('label');
    label.textContent = '請輸入目前登入的管理員密碼';
    const input = document.createElement('input');
    input.type = 'password';
    input.autocomplete = 'current-password';
    input.required = true;
    input.setAttribute('data-admin-confirm-password', '');
    label.append(input);
    const confirm = document.createElement('button');
    confirm.type = 'submit';
    confirm.className = 'btn primary';
    confirm.textContent = '確認身分';
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'btn';
    cancel.textContent = '取消';
    form.append(title, label, confirm, cancel);
    dialog.append(form);
    document.body.append(dialog);
    let password = null;
    const close = () => { if (dialog.open) dialog.close(); };
    const authChanged = () => { password = null; close(); };
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!input.value) return;
      password = input.value;
      close();
    });
    cancel.addEventListener('click', close);
    dialog.addEventListener('close', () => {
      const result = password;
      password = null;
      input.value = '';
      window.removeEventListener('app:auth-changed', authChanged);
      dialog.remove();
      if (result === null) reject(new Error('已取消身分驗證'));
      else resolve(result);
    }, { once: true });
    window.addEventListener('app:auth-changed', authChanged);
    try { dialog.showModal(); input.focus(); }
    catch (error) {
      window.removeEventListener('app:auth-changed', authChanged);
      dialog.remove();
      reject(error);
    }
  });
}

function ensureSettings(state) {
  state.settings = mergeSettings(state.settings || {});
  return state.settings;
}

let activeSettingsModuleId = null;
let settingsDraft = null;
let settingsEditBaseline = null;
let settingsEditVersions = null;

function settingsChanges(next, baseline) {
  const changes = [];
  function visit(value, previous, path) {
    if (Object.is(value, previous)) return;
    if (value && previous && typeof value === 'object' && typeof previous === 'object'
        && !Array.isArray(value) && !Array.isArray(previous)) {
      for (const [key, child] of Object.entries(value)) visit(child, previous[key], [...path, key]);
      return;
    }
    if (Array.isArray(value) && JSON.stringify(value) === JSON.stringify(previous)) return;
    const key = path.length === 1 ? path[0] : '/' + path.map(part => part.replaceAll('~', '~0').replaceAll('/', '~1')).join('/');
    changes.push([key, value]);
  }
  for (const [key, value] of Object.entries(next)) visit(value, baseline[key], [key]);
  return changes;
}
let settingsDirty = false;
let accessDirty = false;
let accessDraft = false;
const MODULES_WITH_INTERNAL_SETTINGS = ['ordersView', 'customersView', 'tripsView', 'financeView', 'inventoryView'];

function moduleSettingsHtml(settings) {
  return MODULE_DEFINITIONS.map((module) => {
    const label = settings.moduleLabels[module.id] || module.label;
    const description = settings.moduleDescriptions[module.id] || module.description;
    const icon = settings.moduleIcons[module.id] || module.icon;
    const enabled = isModuleEnabledInSettings(settings, module.id);
    return `
      <button class="settings-module-nav-card" type="button" data-settings-open-module="${module.id}">
        <span class="settings-module-nav-icon">${escapeHtml(icon)}</span>
        <span class="settings-module-nav-copy">
          <strong>${escapeHtml(label)}</strong>
          <small>${escapeHtml(description)}</small>
        </span>
        <span class="toggle-pill ${enabled ? 'on' : 'off'}">${enabled ? '啟用中' : '已停用'}</span>
        <span class="settings-module-arrow">進入設定 ›</span>
      </button>`;
  }).join('');
}

function moduleEditorHtml(settings, moduleId) {
  const module = getModuleMeta(moduleId);
  if (!module) return '';
  const label = settings.moduleLabels[moduleId] || module.label;
  const description = settings.moduleDescriptions[moduleId] || module.description;
  const icon = settings.moduleIcons[moduleId] || module.icon;
  const pageNote = settings.modulePageNotes[moduleId] || `${label} 的頁面說明`;
  const enabled = isModuleEnabledInSettings(settings, moduleId);
  return `
    <div class="settings-module-editor-head">
      <span class="settings-module-nav-icon">${escapeHtml(icon)}</span>
      <div>
        <h3>${escapeHtml(label)}</h3>
        <p class="sub">${escapeHtml(description)}</p>
      </div>
      <span class="toggle-pill ${enabled ? 'on' : 'off'}">${enabled ? '啟用中' : '已停用'}</span>
    </div>
    <div class="form-grid module-form-grid">
      <label>圖示<input data-settings-module-icon="${moduleId}" value="${escapeHtml(icon)}" maxlength="4" /></label>
      <label>名稱<input data-settings-module-label="${moduleId}" value="${escapeHtml(label)}" placeholder="模組名稱" /></label>
      <label class="span-2">描述<input data-settings-module-description="${moduleId}" value="${escapeHtml(description)}" placeholder="模組說明" /></label>
      <label class="span-2">頁面說明<input data-settings-module-page-note="${moduleId}" value="${escapeHtml(pageNote)}" placeholder="模組頁面內說明" /></label>
      <label class="settings-switch span-2">
        <input data-settings-module-enabled="${moduleId}" type="checkbox" ${enabled ? 'checked' : ''} />
        <span>顯示並開放此模組</span>
      </label>
    </div>`;
}

function renderModuleSettingsNavigator(settings) {
  const list = $('settingsModulesList');
  if (list) {
    list.innerHTML = moduleSettingsHtml(settings);
    list.classList.toggle('hidden', !!activeSettingsModuleId);
  }
  $('settingsModuleDetail')?.classList.toggle('hidden', !activeSettingsModuleId);
  if ($('settingsModuleEditor')) $('settingsModuleEditor').innerHTML = activeSettingsModuleId ? moduleEditorHtml(settings, activeSettingsModuleId) : '';
  document.querySelectorAll('[data-settings-internal-module]').forEach((section) => {
    section.classList.toggle('hidden', section.dataset.settingsInternalModule !== activeSettingsModuleId);
  });
  $('settingsModuleNoInternals')?.classList.toggle('hidden', !activeSettingsModuleId || MODULES_WITH_INTERNAL_SETTINGS.includes(activeSettingsModuleId));
}

const PERMISSION_ROLE_DEFAULTS = {
  admin: MODULE_DEFINITIONS.map((module) => module.id),
  ops: ['ordersView', 'customersView', 'tripsView', 'opsCenterView', 'inventoryView', 'notificationsView'],
  finance: ['financeView', 'notificationsView'],
  audit: ['auditView', 'notificationsView'],
  driver: ['tripsView'],
  viewer: ['notificationsView'],
};
const PERMISSION_ROLES = [
  ['ops', '作業人員'],
  ['finance', '財經人員'],
  ['audit', '稽核人員'],
  ['driver', '司機'],
  ['viewer', '唯讀人員'],
  ['admin', '管理員'],
];
const PERMISSION_MODULES = MODULE_DEFINITIONS.filter((module) => !['loginView', 'dashboardView', 'settingsView'].includes(module.id));
const CAPACITY_LABELS = {
  orders: '工單',
  customers: '客戶',
  receivables: '應收款',
  payables: '應付款',
  priceRules: '客人價格',
  inventory: '庫存',
  audits: '稽核紀錄',
  events: '通知事件',
  aiCorrections: 'AI 修正',
};

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
}

function defaultViewsForRole(role) {
  return PERMISSION_ROLE_DEFAULTS[role] || PERMISSION_ROLE_DEFAULTS.viewer;
}

function renderPermissionChecks(container, selected = []) {
  if (!container) return;
  const selectedSet = new Set(selected);
  container.innerHTML = PERMISSION_MODULES.map((module) => {
    const label = escapeHtml(module.label);
    return `<label class="permission-chip"><input type="checkbox" value="${module.id}" ${selectedSet.has(module.id) ? 'checked' : ''} /> ${label}</label>`;
  }).join('');
}

function selectedPermissionViews(container) {
  return [...(container?.querySelectorAll('input[type="checkbox"]:checked') || [])].map((input) => input.value);
}

function roleOptionsHtml(selectedRole) {
  return PERMISSION_ROLES.map(([value, label]) => `<option value="${value}" ${value === selectedRole ? 'selected' : ''}>${label}</option>`).join('');
}

function accountPermissionHtml(account) {
  const allowed = new Set(account.allowedViews || defaultViewsForRole(account.role));
  const checks = PERMISSION_MODULES.map((module) => (
    `<label class="permission-chip"><input data-account-module type="checkbox" value="${module.id}" ${allowed.has(module.id) ? 'checked' : ''} /> ${escapeHtml(module.label)}</label>`
  )).join('');
  return `
    <div class="account-permission-card" data-account-permission-row="${escapeHtml(account.id || account.username)}" data-account-version="${escapeHtml(account.accountVersion || '')}">
      <div>
        <strong>${escapeHtml(account.display || account.username)}</strong>
        <p class="sub">${escapeHtml(account.username)}｜${escapeHtml(account.role || 'viewer')}</p>
      </div>
      <label>角色
        <select data-account-role>${roleOptionsHtml(account.role || 'viewer')}</select>
      </label>
      <div class="module-permission-grid">${checks}</div>
      <button class="btn small" type="button" data-save-account-permissions>儲存權限</button>
    </div>`;
}

function renderCapacity(payload, requestMs, responseBytes) {
  const summary = $('capacitySummary');
  const metrics = $('capacityMetrics');
  const warnings = $('capacityWarnings');
  if (!summary || !metrics || !warnings) return;
  const statusText = payload.status === 'ok' ? '正常' : payload.status === 'watch' ? '需觀察' : '有錯誤';
  const queryText = payload.countMs != null ? `｜統計總耗時 ${Number(payload.countMs || 0).toLocaleString()} ms` : '';
  const start = performance.now();
  metrics.innerHTML = Object.entries(payload.counts || {}).map(([entity, count]) => {
    const timing = payload.timingsMs?.[entity];
    return `<div class="kpi"><span>${CAPACITY_LABELS[entity] || entity}</span><strong>${Number(count || 0).toLocaleString()}</strong>${timing == null ? '' : `<small>${Number(timing).toLocaleString()} ms</small>`}</div>`;
  }).join('');
  if (payload.databaseBytes != null) {
    const mb = Number(payload.databaseBytes) / 1024 / 1024;
    metrics.insertAdjacentHTML('beforeend', `<div class="kpi"><span>資料庫大小</span><strong>${mb.toLocaleString('zh-TW', { maximumFractionDigits: 2 })} MiB</strong><small>方案總容量請至資料庫服務商查詢</small></div>`);
  }
  const lines = [...(payload.warnings || [])];
  Object.entries(payload.errors || {}).forEach(([entity, message]) => lines.push(`${CAPACITY_LABELS[entity] || entity} 檢測失敗：${message}`));
  warnings.innerHTML = lines.length ? lines.map((line) => `<li>${escapeHtml(line)}</li>`).join('') : '<li>目前沒有明顯容量警訊。</li>';
  const phases = [
    payload.sourceTimingsMs?.connectionMs != null && `連線 ${payload.sourceTimingsMs.connectionMs.toFixed(1)} ms`,
    payload.sourceTimingsMs?.groupedQueryMs != null && `分組計數 ${payload.sourceTimingsMs.groupedQueryMs.toFixed(1)} ms`,
    payload.sourceTimingsMs?.loadMs != null && `資料讀取 ${payload.sourceTimingsMs.loadMs.toFixed(1)} ms`,
    `請求 ${requestMs.toFixed(1)} ms`,
    Number.isFinite(responseBytes) && `回應 ${responseBytes.toLocaleString()} 位元組`,
    `更新畫面 ${ (performance.now() - start).toFixed(1) } ms`,
  ].filter(Boolean).join('｜');
  summary.textContent = `${statusText}｜${payload.storageMode || '-'}｜總資料 ${Number(payload.totalRecords || 0).toLocaleString()} 筆${queryText}｜${phases}`;
}
function fillForm(settings) {
  settingsDraft = mergeSettings(settings);
  const pricing = settings.moduleInternals.orders.pricingRules;
  const map = {
    settingsAppTitle: settings.appTitle,
    settingsLoginTitle: settings.loginTitle,
    settingsCompanyName: settings.companyName,
    settingsCompanyAddress: settings.companyAddress,
    settingsCompanyPhone: settings.companyPhone,
    settingsCompanyIndustry: settings.companyIndustry,
    settingsCompanyEmail: settings.companyEmail,
    settingsCompanyWebsite: settings.companyWebsite,
    settingsCompanyTaxId: settings.companyTaxId,
    settingsWelcomePrefix: settings.welcomePrefix,
    settingsThemePrimary: settings.themePrimary,
    settingsThemeAccent: settings.themeAccent,
    settingsThemePanel: settings.themePanel,
    settingsOrderWarningDays: settings.orderWarningDays,
    settingsReceivableOverdueDays: settings.receivableOverdueDays,
    settingsPayableWarningDays: settings.payableWarningDays,
    settingsInventoryLowStockDefault: settings.inventoryLowStockDefault,
    settingsDefaultLandingView: settings.defaultLandingView,
    settingsPricingSizePresets: pricing.sizePresets,
    settingsPricingDivisor: pricing.divisor,
    settingsPricingSmallShortMax: pricing.dimensionThresholds.small.shortMax,
    settingsPricingSmallLongMax: pricing.dimensionThresholds.small.longMax,
    settingsPricingRegularShortMax: pricing.dimensionThresholds.regular.shortMax,
    settingsPricingRegularLongMax: pricing.dimensionThresholds.regular.longMax,
    settingsPricingBigPva: pricing.tierPrices.BIG.PVA,
    settingsPricingBigPvb: pricing.tierPrices.BIG.PVB,
    settingsPricingBigWear: pricing.tierPrices.BIG.WEAR,
    settingsPricingBigPress: pricing.tierPrices.BIG.PRESS,
    settingsPricingRegularPva: pricing.tierPrices.REGULAR.PVA,
    settingsPricingRegularPvb: pricing.tierPrices.REGULAR.PVB,
    settingsPricingRegularWear: pricing.tierPrices.REGULAR.WEAR,
    settingsPricingRegularPress: pricing.tierPrices.REGULAR.PRESS,
    settingsPricingSmallPva: pricing.tierPrices.SMALL.PVA,
    settingsPricingSmallPvb: pricing.tierPrices.SMALL.PVB,
    settingsPricingSmallWear: pricing.tierPrices.SMALL.WEAR,
    settingsPricingSmallPress: pricing.tierPrices.SMALL.PRESS,
    settingsPricingBigMinimum: pricing.minimumCharges.BIG,
    settingsPricingRegularMinimum: pricing.minimumCharges.REGULAR,
    settingsPricingSmallMinimum: pricing.minimumCharges.SMALL,
  };
  Object.entries(map).forEach(([id, value]) => {
    const el = $(id);
    if (el) el.value = value;
  });
  if ($('settingsOpenAccess')) $('settingsOpenAccess').checked = !!settings.openAccess;
  if ($('settingsOrderShowFilters')) $('settingsOrderShowFilters').checked = !!settings.moduleInternals.orders.showFilters;
  if ($('settingsOrderShowExport')) $('settingsOrderShowExport').checked = !!settings.moduleInternals.orders.showExport;
  if ($('settingsOrderShowAiTools')) $('settingsOrderShowAiTools').checked = settings.moduleInternals.orders.showAiTools !== false;
  if ($('settingsOrderStatusPending')) $('settingsOrderStatusPending').checked = !!settings.moduleInternals.orders.statuses['未完成'];
  if ($('settingsOrderStatusSent')) $('settingsOrderStatusSent').checked = !!settings.moduleInternals.orders.statuses['已送出'];
  if ($('settingsOrderStatusDone')) $('settingsOrderStatusDone').checked = !!settings.moduleInternals.orders.statuses['已完成'];
  if ($('settingsOrderQuickSent')) $('settingsOrderQuickSent').checked = !!settings.moduleInternals.orders.quickActions['已送出'];
  if ($('settingsOrderQuickDone')) $('settingsOrderQuickDone').checked = !!settings.moduleInternals.orders.quickActions['已完成'];
  if ($('settingsCustomerRoleUpstream')) $('settingsCustomerRoleUpstream').checked = !!settings.moduleInternals.customers.roles['上游'];
  if ($('settingsCustomerRoleDownstream')) $('settingsCustomerRoleDownstream').checked = !!settings.moduleInternals.customers.roles['下游'];
  if ($('settingsCustomerRoleBoth')) $('settingsCustomerRoleBoth').checked = !!settings.moduleInternals.customers.roles['兩者'];
  if ($('settingsTripTypeDelivery')) $('settingsTripTypeDelivery').checked = !!settings.moduleInternals.trips.stopTypes.delivery;
  if ($('settingsTripTypePickup')) $('settingsTripTypePickup').checked = !!settings.moduleInternals.trips.stopTypes.pickup;
  if ($('settingsTripShowManualStopForm')) $('settingsTripShowManualStopForm').checked = !!settings.moduleInternals.trips.showManualStopForm;
  if ($('settingsTripShowOrderPool')) $('settingsTripShowOrderPool').checked = !!settings.moduleInternals.trips.showOrderPool;
  if ($('settingsTripShowManualRoute')) $('settingsTripShowManualRoute').checked = !!settings.moduleInternals.trips.showManualRoute;
  if ($('settingsEnableKeyboardShortcut')) $('settingsEnableKeyboardShortcut').checked = !!settings.enableKeyboardShortcut;
  renderModuleSettingsNavigator(settings);
  updateSettingsPreview(settings);
}

function toPositiveInt(value, fallback) {
  const num = Number(value);
  return Number.isFinite(num) && num > 0 ? Math.round(num) : fallback;
}

function toPositiveNumber(value, fallback) {
  const num = Number(value);
  return Number.isFinite(num) && num > 0 ? num : fallback;
}

function optionalText(id, fallback) {
  const field = $(id);
  return field ? field.value.trim() : fallback;
}

function collectSettings() {
  const defaults = getDefaultSettings();
  const internal = (settingsDraft || defaults).moduleInternals;
  const next = mergeSettings({
    ...(settingsDraft || defaults),
    appTitle: $('settingsAppTitle')?.value.trim() || defaults.appTitle,
    loginTitle: $('settingsLoginTitle')?.value.trim() || defaults.loginTitle,
    companyName: $('settingsCompanyName')?.value.trim() || defaults.companyName,
    companyAddress: optionalText('settingsCompanyAddress', defaults.companyAddress),
    companyPhone: optionalText('settingsCompanyPhone', defaults.companyPhone),
    companyIndustry: $('settingsCompanyIndustry')?.value.trim() || defaults.companyIndustry,
    companyEmail: optionalText('settingsCompanyEmail', defaults.companyEmail),
    companyWebsite: optionalText('settingsCompanyWebsite', defaults.companyWebsite),
    companyTaxId: optionalText('settingsCompanyTaxId', defaults.companyTaxId),
    welcomePrefix: $('settingsWelcomePrefix')?.value.trim() || defaults.welcomePrefix,
    defaultLandingView: $('settingsDefaultLandingView')?.value || defaults.defaultLandingView,
    themePrimary: $('settingsThemePrimary')?.value || defaults.themePrimary,
    themeAccent: $('settingsThemeAccent')?.value || defaults.themeAccent,
    themePanel: $('settingsThemePanel')?.value || defaults.themePanel,
    openAccess: !!$('settingsOpenAccess')?.checked,
    enableKeyboardShortcut: !!$('settingsEnableKeyboardShortcut')?.checked,
    orderWarningDays: toPositiveInt($('settingsOrderWarningDays')?.value, defaults.orderWarningDays),
    receivableOverdueDays: toPositiveInt($('settingsReceivableOverdueDays')?.value, defaults.receivableOverdueDays),
    payableWarningDays: toPositiveInt($('settingsPayableWarningDays')?.value, defaults.payableWarningDays),
    inventoryLowStockDefault: toPositiveInt($('settingsInventoryLowStockDefault')?.value, defaults.inventoryLowStockDefault),
    moduleInternals: {
      orders: {
        showFilters: ($('settingsOrderShowFilters')?.checked ?? internal.orders.showFilters),
        showExport: ($('settingsOrderShowExport')?.checked ?? internal.orders.showExport),
        showAiTools: ($('settingsOrderShowAiTools')?.checked ?? internal.orders.showAiTools),
        statuses: {
          '未完成': ($('settingsOrderStatusPending')?.checked ?? internal.orders.statuses.未完成),
          '已送出': ($('settingsOrderStatusSent')?.checked ?? internal.orders.statuses.已送出),
          '已完成': ($('settingsOrderStatusDone')?.checked ?? internal.orders.statuses.已完成),
        },
        quickActions: {
          '已送出': ($('settingsOrderQuickSent')?.checked ?? internal.orders.quickActions.已送出),
          '已完成': ($('settingsOrderQuickDone')?.checked ?? internal.orders.quickActions.已完成),
        },
        pricingRules: {
          sizePresets: $('settingsPricingSizePresets')?.value.trim().slice(0, 2000) || '',
          divisor: toPositiveNumber($('settingsPricingDivisor')?.value, defaults.moduleInternals.orders.pricingRules.divisor),
          dimensionThresholds: {
            small: {
              shortMax: toPositiveNumber($('settingsPricingSmallShortMax')?.value, defaults.moduleInternals.orders.pricingRules.dimensionThresholds.small.shortMax),
              longMax: toPositiveNumber($('settingsPricingSmallLongMax')?.value, defaults.moduleInternals.orders.pricingRules.dimensionThresholds.small.longMax),
            },
            regular: {
              shortMax: toPositiveNumber($('settingsPricingRegularShortMax')?.value, defaults.moduleInternals.orders.pricingRules.dimensionThresholds.regular.shortMax),
              longMax: toPositiveNumber($('settingsPricingRegularLongMax')?.value, defaults.moduleInternals.orders.pricingRules.dimensionThresholds.regular.longMax),
            },
          },
          tierPrices: {
            BIG: {
              PVA: toPositiveNumber($('settingsPricingBigPva')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.BIG.PVA),
              PVB: toPositiveNumber($('settingsPricingBigPvb')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.BIG.PVB),
              WEAR: toPositiveNumber($('settingsPricingBigWear')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.BIG.WEAR),
              PRESS: toPositiveNumber($('settingsPricingBigPress')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.BIG.PRESS),
            },
            REGULAR: {
              PVA: toPositiveNumber($('settingsPricingRegularPva')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.REGULAR.PVA),
              PVB: toPositiveNumber($('settingsPricingRegularPvb')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.REGULAR.PVB),
              WEAR: toPositiveNumber($('settingsPricingRegularWear')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.REGULAR.WEAR),
              PRESS: toPositiveNumber($('settingsPricingRegularPress')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.REGULAR.PRESS),
            },
            SMALL: {
              PVA: toPositiveNumber($('settingsPricingSmallPva')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.SMALL.PVA),
              PVB: toPositiveNumber($('settingsPricingSmallPvb')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.SMALL.PVB),
              WEAR: toPositiveNumber($('settingsPricingSmallWear')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.SMALL.WEAR),
              PRESS: toPositiveNumber($('settingsPricingSmallPress')?.value, defaults.moduleInternals.orders.pricingRules.tierPrices.SMALL.PRESS),
            },
          },
          minimumCharges: {
            BIG: toPositiveNumber($('settingsPricingBigMinimum')?.value, defaults.moduleInternals.orders.pricingRules.minimumCharges.BIG),
            REGULAR: toPositiveNumber($('settingsPricingRegularMinimum')?.value, defaults.moduleInternals.orders.pricingRules.minimumCharges.REGULAR),
            SMALL: toPositiveNumber($('settingsPricingSmallMinimum')?.value, defaults.moduleInternals.orders.pricingRules.minimumCharges.SMALL),
          },
        },
      },
      customers: {
        roles: {
          '上游': ($('settingsCustomerRoleUpstream')?.checked ?? internal.customers.roles.上游),
          '下游': ($('settingsCustomerRoleDownstream')?.checked ?? internal.customers.roles.下游),
          '兩者': ($('settingsCustomerRoleBoth')?.checked ?? internal.customers.roles.兩者),
        },
      },
      trips: {
        stopTypes: {
          delivery: ($('settingsTripTypeDelivery')?.checked ?? internal.trips.stopTypes.delivery),
          pickup: ($('settingsTripTypePickup')?.checked ?? internal.trips.stopTypes.pickup),
        },
        showManualStopForm: ($('settingsTripShowManualStopForm')?.checked ?? internal.trips.showManualStopForm),
        showOrderPool: ($('settingsTripShowOrderPool')?.checked ?? internal.trips.showOrderPool),
        showManualRoute: ($('settingsTripShowManualRoute')?.checked ?? internal.trips.showManualRoute),
      },
    },
  });

  document.querySelectorAll('[data-settings-module-label]').forEach((input) => {
    const moduleId = input.dataset.settingsModuleLabel;
    next.moduleLabels[moduleId] = input.value.trim() || getModuleMeta(moduleId)?.label || moduleId;
  });

  document.querySelectorAll('[data-settings-module-description]').forEach((input) => {
    const moduleId = input.dataset.settingsModuleDescription;
    next.moduleDescriptions[moduleId] = input.value.trim() || getModuleMeta(moduleId)?.description || '';
  });

  document.querySelectorAll('[data-settings-module-page-note]').forEach((input) => {
    const moduleId = input.dataset.settingsModulePageNote;
    next.modulePageNotes[moduleId] = input.value.trim() || `${next.moduleLabels[moduleId] || moduleId} 的頁面說明`;
  });

  document.querySelectorAll('[data-settings-module-icon]').forEach((input) => {
    const moduleId = input.dataset.settingsModuleIcon;
    next.moduleIcons[moduleId] = input.value.trim() || getModuleMeta(moduleId)?.icon || '⚙️';
  });

  document.querySelectorAll('[data-settings-module-enabled]').forEach((input) => {
    next.moduleEnabled[input.dataset.settingsModuleEnabled] = input.checked;
  });

  settingsDraft = next;
  return next;
}

function landingLabel(viewId) {
  if (viewId === 'dashboardView') return '功能導航';
  return getModuleMeta(viewId)?.label || viewId;
}

function normalizeLandingView(settingsLike) {
  const settings = mergeSettings(settingsLike);
  const landing = settings.defaultLandingView || 'dashboardView';
  if (landing === 'dashboardView') return landing;
  return isModuleEnabledInSettings(settings, landing) ? landing : 'dashboardView';
}

function updateSettingsPreview(settingsLike) {
  const settings = mergeSettings(settingsLike);
  const enabledCount = MODULE_DEFINITIONS.filter((module) => isModuleEnabledInSettings(settings, module.id)).length;
  const landingView = normalizeLandingView(settings);
  if ($('settingsPreviewTitle')) $('settingsPreviewTitle').textContent = settings.appTitle;
  if ($('settingsPreviewCompany')) $('settingsPreviewCompany').textContent = [settings.companyName, settings.companyIndustry, settings.companyPhone].filter(Boolean).join('｜');
  if ($('settingsPreviewSummary')) $('settingsPreviewSummary').textContent = `已啟用 ${enabledCount} 個模組｜首頁 ${landingLabel(landingView)}｜${settings.openAccess ? '全員可用模式' : '角色權限模式'}`;
}

export function applyUiSettings(state) {
  const settings = ensureSettings(state);
  applyRuntimeBranding(settings);

  if ($('appLoginTitle')) $('appLoginTitle').textContent = settings.loginTitle;
  if ($('appLoginAddress')) $('appLoginAddress').textContent = [settings.companyAddress, settings.companyIndustry, settings.companyPhone].filter(Boolean).join('｜');
  if ($('welcomeText') && state.user) $('welcomeText').textContent = `${settings.welcomePrefix || '你好'}，${state.user}（${state.userRole || 'viewer'}）`;

  document.querySelectorAll('[data-module-title]').forEach((el) => {
    const moduleId = el.dataset.moduleTitle;
    el.textContent = settings.moduleLabels[moduleId] || getModuleMeta(moduleId)?.label || moduleId;
  });

  document.querySelectorAll('[data-module-note]').forEach((el) => {
    const moduleId = el.dataset.moduleNote;
    el.textContent = settings.modulePageNotes[moduleId] || settings.moduleDescriptions[moduleId] || '';
  });

  document.querySelectorAll('.nav-card').forEach((card) => {
    const moduleId = card.dataset.target;
    const module = getModuleMeta(moduleId);
    const label = settings.moduleLabels[moduleId] || module?.label || moduleId;
    const description = settings.moduleDescriptions[moduleId] || module?.description || '可於設定中自訂此模組';
    const icon = settings.moduleIcons[moduleId] || module?.icon || '⚙️';
    card.innerHTML = `<span class="nav-card-icon">${escapeHtml(icon)}</span><strong>${escapeHtml(label)}</strong>`;
    card.title = description;
  });

  updateSettingsPreview(settings);
  return settings;
}

export function renderSettings(state) {
  const settings = ensureSettings(state);
  const form = $('settingsForm');
  const focused = document.activeElement;
  const editing = !!focused && !!form?.contains?.(focused) && ['INPUT', 'TEXTAREA', 'SELECT'].includes(focused.tagName);
  if (settingsDirty || editing) {
    // Background refreshes and successful saves must not replace a focused
    // input or rebuild its module editor while someone is still working.
    if (settingsDraft) {
      applyRuntimeBranding(settingsDraft);
      updateSettingsPreview(settingsDraft);
    }
    return;
  }
  fillForm(settings);
  settingsEditBaseline = settingsDraft;
  settingsEditVersions = state.settingsFieldVersions;
  if (accessDirty && $('settingsOpenAccess')) $('settingsOpenAccess').checked = accessDraft;
}

export function bindSettingsEvents(state, saveState, renderAll) {
  // Account updates share an endpoint that writes the account list. Keep this
  // tab's refresh/create/permission requests in one lane, without locking orders.
  const accountAction = createBusyAction();
  const runAccountAction = (button, task) => accountAction({
    button,
    controls: document.querySelectorAll('#accountPermissionsList input, #accountPermissionsList select, #accountPermissionsList button, #createAccountForm input, #createAccountForm select, #createAccountForm button, #refreshAccountsBtn'),
    task,
  });
  const bindBusyClick = (id, task) => {
    const button = $(id);
    const action = createBusyAction();
    button?.addEventListener('click', () => action({ button, task }));
  };
  const withAdminConfirmation = async (payload, token) => {
    const adminPassword = await askAdminPassword();
    if (!token || state.authToken !== token) throw new Error('登入帳號已變更，請重新操作。');
    return { ...payload, adminPassword };
  };
  const adminAction = async payload => {
    try {
      const token = state.authToken;
      const sensitive = ['create_account', 'update_account_permissions', 'change_finance_password'].includes(payload.action);
      const body = sensitive ? await withAdminConfirmation(payload, token) : payload;
      return await writeApiJson('/api/users', token, body);
    } catch (error) {
      error.status = error.httpStatus;
      error.conflict ||= error.httpStatus === 409;
      throw error;
    }
  };

  // Serialize saves while keeping the draft and its field versions paired
  // with what the editor actually displayed.
  let editRevision = 0;
  let autosaveTimer = null;
  let settingsInFlight = null;
  let autosaveQueued = false;
  let settingsBlocked = false;
  let lastInputValues = new WeakMap();
  let generalStatusMessage = '尚無變更';
  const renderGlobalStatus = () => {
    if (!$('settingsAutoSaveStatus')) return;
    const access = accessDirty ? (settingsBlocked ? '｜權限儲存失敗，請到帳號與權限查看' : '｜權限變更尚未確認') : '';
    $('settingsAutoSaveStatus').textContent = generalStatusMessage + access;
  };
  const status = (message) => { generalStatusMessage = message; renderGlobalStatus(); };
  const accessStatus = (message) => { if ($('openAccessStatus')) $('openAccessStatus').textContent = message; renderGlobalStatus(); };
  const clearAutosaveTimer = () => { if (autosaveTimer !== null) clearTimeout(autosaveTimer); autosaveTimer = null; };
  const hasPendingSettings = () => settingsDirty || accessDirty || !!settingsInFlight;
  const invalidSettings = () => {
    const form = $('settingsForm');
    const numberFields = form?.querySelectorAll('input[type="number"]') || [];
    for (const input of numberFields) {
      if (input.type === 'number' && (!String(input.value).trim() || input.validity?.valid === false || !(Number(input.value) > 0))) return true;
    }
    // These fields currently fall back to defaults when blank. Do not silently
    // replace an unfinished edit with a default after the debounce expires.
    for (const id of ['settingsAppTitle', 'settingsLoginTitle', 'settingsCompanyName', 'settingsCompanyIndustry', 'settingsWelcomePrefix']) {
      const input = $(id);
      if (input && !input.value.trim()) return true;
    }
    for (const input of document.querySelectorAll('[data-settings-module-label], [data-settings-module-description], [data-settings-module-page-note], [data-settings-module-icon]')) {
      if (!input.value.trim()) return true;
    }
    return false;
  };

  const queueAutosave = () => {
    clearAutosaveTimer();
    if (settingsBlocked) return;
    status('有未儲存的修改，等待自動儲存…');
    autosaveTimer = setTimeout(() => {
      autosaveTimer = null;
      if (settingsInFlight) { autosaveQueued = true; return; }
      void persistSettings('general');
    }, 2000);
  };

  const persistSettings = async (kind = 'general') => {
    if (settingsBlocked) {
      status('無法確認儲存結果；請先複製保留修改，再重新整理核對。');
      return false;
    }
    if (settingsInFlight) {
      if (kind === 'general') autosaveQueued = true;
      return false;
    }
    if (kind === 'general' && !settingsDirty) return true;
    if (kind === 'general' && invalidSettings()) {
      status('尚未儲存：請先填妥設定中的文字及數值欄位。');
      return false;
    }
    const version = state.settingsVersion;
    const token = state.authToken;
    const revision = editRevision;
    const requestedAccess = accessDraft;
    let next;
    if (kind === 'general') {
      // Never save an unconfirmed change to the global permission switch.
      next = { ...collectSettings(), openAccess: !!state.settings.openAccess };
      next.defaultLandingView = normalizeLandingView(next);
    } else if (kind === 'access') {
      next = { ...state.settings, openAccess: requestedAccess };
    } else {
      // A general-settings reset must not change the global access permission.
      next = { ...getDefaultSettings(), openAccess: !!state.settings.openAccess };
    }
    if (kind === 'access') accessStatus('權限設定儲存中…');
    else status('儲存中…');
    const task = (async () => {
      try {
        const fieldVersions = state.settingsFieldVersions;
        let update = { action: 'update_settings', settings: next, expectedVersion: version };
        if (fieldVersions && kind !== 'reset') {
          const baseline = kind === 'access' ? state.settings : settingsEditBaseline || state.settings;
          const changes = settingsChanges(next, baseline)
            .filter(([key]) => kind === 'access' || key !== 'openAccess');
          if (!changes.length) {
            if (kind === 'general' && revision === editRevision) { settingsDirty = false; status('已儲存'); }
            return true;
          }
          const baselineVersions = kind === 'general' && settingsEditVersions ? settingsEditVersions : fieldVersions;
          update = {
            ...update,
            settings: Object.fromEntries(changes),
            expectedFieldVersions: Object.fromEntries(changes.map(([key]) => [key, baselineVersions[key] ?? null])),
          };
        }
        const result = await adminAction(update);
        if (!result.settingsVersion) throw new Error('伺服器未回傳設定版本，無法確認儲存結果。');
        if (state.authToken !== token) return false;
        state.settingsVersion = result.settingsVersion;
        state.settings = result.settings ? mergeSettings(result.settings) : next;
        if (result.settingsFieldVersions) state.settingsFieldVersions = result.settingsFieldVersions;
        else if (kind === 'reset') state.settingsFieldVersions = null;
        if (kind === 'general') {
          settingsEditBaseline = next;
          if (result.settingsFieldVersions) {
            const savedVersions = Object.fromEntries(Object.keys(update.settings)
              .map(key => [key, result.settingsFieldVersions[key]]));
            settingsEditVersions = { ...(settingsEditVersions || fieldVersions), ...savedVersions };
          }
          // renderSettings replaces the draft and its baseline together once
          // the form is idle. While focused, its controls still show this draft.
          if (revision === editRevision) { settingsDirty = false; settingsDraft = next; status('已儲存'); }
          else status('已儲存先前修改，新的修改等待儲存…');
        } else if (kind === 'access') {
          if (accessDraft === requestedAccess) accessDirty = false;
          accessStatus(accessDirty ? '權限有新修改，請再次確認。' : '權限設定已儲存');
        } else {
          settingsDirty = false;
          settingsDraft = next;
          status('已恢復預設設定');
        }
        // Server confirmation is the source of truth. UI persistence and
        // unrelated order synchronization continue independently.
        try { Promise.resolve(saveState()).catch(error => console.warn('settings local sync failed', error)); }
        catch (error) { console.warn('settings local sync failed', error); }
        renderAll();
        return true;
      } catch (error) {
        if (state.authToken !== token) return false;
        // A lost response (or 5xx) might have committed. A 409 is an explicit
        // stale version. Neither may be retried behind the user's back.
        if (!error.status || error.status >= 500 || error.conflict) settingsBlocked = true;
        const message = error.conflict
          ? '設定已由其他人更新；請先複製保留目前修改，再重新整理核對。'
          : settingsBlocked ? '儲存結果無法確認；請先複製保留目前修改，再重新整理核對。'
          : `儲存失敗：${error.message}`;
        if (kind === 'access') accessStatus(message);
        else status(message);
        return false;
      }
    })();
    settingsInFlight = task;
    try { return await task; } finally {
      if (settingsInFlight === task) settingsInFlight = null;
      if (autosaveQueued && !settingsBlocked && settingsDirty && state.authToken === token) {
        autosaveQueued = false;
        void persistSettings('general');
      } else autosaveQueued = false;
    }
  };

  const grants = new Map();
  window.addEventListener?.('app:auth-changed', () => {
    grants.clear();
    $("permissionDistribution")?.replaceChildren?.();
    if (!state.authToken) {
      clearAutosaveTimer();
      lastInputValues = new WeakMap();
      settingsDirty = false;
      accessDirty = false;
      settingsDraft = null;
      settingsEditBaseline = null;
      settingsEditVersions = null;
      settingsBlocked = false;
      autosaveQueued = false;
      activeSettingsModuleId = null;
      status('尚無變更');
      accessStatus('尚無變更');
    }
  });
  window.addEventListener?.('beforeunload', event => {
    if (!hasPendingSettings()) return;
    event.preventDefault();
    event.returnValue = '';
  });
  document.addEventListener?.('click', event => {
    if (!event.isTrusted || !event.target.closest?.('#logoutBtn') || !hasPendingSettings()) return;
    if (!window.confirm('設定仍有未儲存的修改。若現在登出，這些修改可能遺失；確定要登出嗎？')) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);

  const renderNewAccountPermissions = () => {
    const role = $('newAccountRole')?.value || 'viewer';
    renderPermissionChecks($('newAccountModules'), defaultViewsForRole(role));
  };

  function updateDistribution(rows, reset = false) {
    const root = $('permissionDistribution');
    if (reset) grants.clear();
    if (!root) return;
    for (const {id, username, role, allowedViews} of rows) grants.set(id || username, {role, allowedViews});
    const accounts = [...grants.values()];
    const summary = document.createElement('details');
    const label = document.createElement('summary');
    const admins = accounts.filter(account => account.role === 'admin').length;
    label.textContent = '檢視權限分布 · 共 ' + accounts.length + ' 個帳號，管理員 ' + admins + ' 位';
    summary.append(label);
    for (const module of PERMISSION_MODULES) {
      const granted = accounts.filter(account => account.role === 'admin' ||
        (account.allowedViews || defaultViewsForRole(account.role)).includes(module.id)).length;
      const line = document.createElement('p');
      line.textContent = module.label + ' · 已授權 ' + granted + ' 位' +
        (isModuleEnabledInSettings(state.settings, module.id) ? '' : '（模組已停用）');
      summary.append(line);
    }
    root.replaceChildren(summary);
  }

  const loadAccounts = async () => {
    if (state.userRole !== 'admin' || !$('accountPermissionsList')) return;
    const token = state.authToken;
    const data = await adminAction({ action: 'list_accounts' });
    if (!token || state.authToken !== token || state.userRole !== 'admin') return;
    const accounts = data.accounts || [];
    $('accountPermissionsList').innerHTML = accounts.map(accountPermissionHtml).join('') || '<p class="sub">目前沒有帳號資料。</p>';
    updateDistribution(accounts, true);
  };

  const loadCapacity = async () => {
    if (state.userRole !== 'admin' || !$('capacitySummary')) return;
    $('capacitySummary').textContent = '檢測中...';
    const token = state.authToken;
    const started = performance.now();
    let bytes = NaN;
    const data = await readApiJson('/api/admin/capacity', token, { onResponse: response => {
      const size = response.headers.get('Content-Length');
      if (size !== null) bytes = Number(size);
    } });
    if (state.authToken === token) renderCapacity(data, performance.now() - started, bytes);
  };

  renderNewAccountPermissions();
  runAccountAction($('refreshAccountsBtn'), () => loadAccounts().catch((err) => {
    if ($('accountPermissionsList')) $('accountPermissionsList').textContent = `載入帳號失敗：${err.message}，請按「刷新帳號」重試。`;
  }));
  const capacityAction = createBusyAction();
  const runCapacityAction = (task) => capacityAction({ button: $('refreshCapacityBtn'), task });
  runCapacityAction(() => loadCapacity().catch((err) => {
    if ($('capacitySummary')) $('capacitySummary').textContent = `容量檢測失敗：${err.message}`;
  }));

  // The event bindings are installed before login. Load once when an admin
  // first opens settings, without replacing other accounts' unsaved edits on
  // subsequent visits or background refreshes.
  let loadedAccountsToken = null;
  $('settingsBtn')?.addEventListener('click', () => {
    const token = state.authToken;
    if (!token || state.userRole !== 'admin' || token === loadedAccountsToken) return;
    return runAccountAction($('refreshAccountsBtn'), async () => {
      try {
        await loadAccounts();
        if (state.authToken === token) loadedAccountsToken = token;
      } catch (err) {
        if (state.authToken === token && $('accountPermissionsList')) $('accountPermissionsList').textContent = `載入帳號失敗：${err.message}，請按「刷新帳號」重試。`;
      }
    });
  });

  $('newAccountRole')?.addEventListener('change', renderNewAccountPermissions);
  $('settingsModulesList')?.addEventListener('click', (e) => {
    const button = e.target.closest('[data-settings-open-module]');
    if (!button) return;
    activeSettingsModuleId = button.dataset.settingsOpenModule;
    renderModuleSettingsNavigator(collectSettings());
  });
  $('settingsModulesBack')?.addEventListener('click', () => {
    const unfinished = [...document.querySelectorAll('[data-settings-module-label], [data-settings-module-description], [data-settings-module-page-note], [data-settings-module-icon]')].some(input => !input.value.trim());
    if (unfinished) { status('尚未儲存：請先填妥模組設定欄位。'); return; }
    activeSettingsModuleId = null;
    renderModuleSettingsNavigator(collectSettings());
  });
  $('refreshAccountsBtn')?.addEventListener('click', () => {
    return runAccountAction($('refreshAccountsBtn'), () => loadAccounts().catch((err) => alert(`刷新帳號失敗：${err.message}`)));
  });
  $('refreshCapacityBtn')?.addEventListener('click', () => runCapacityAction(
    () => loadCapacity().catch((err) => alert(`容量檢測失敗：${err.message}`)),
  ));
  $('accountPermissionsList')?.addEventListener('change', (e) => {
    const select = e.target.closest('[data-account-role]');
    if (!select) return;
    const row = select.closest('[data-account-permission-row]');
    const selected = defaultViewsForRole(select.value);
    row?.querySelectorAll('[data-account-module]').forEach((input) => {
      input.checked = selected.includes(input.value);
    });
  });
  $('accountPermissionsList')?.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-save-account-permissions]');
    if (!btn) return;
    const row = btn.closest('[data-account-permission-row]');
    if (!row) return;
    return runAccountAction(btn, async () => {
      try {
        const role = row.querySelector('[data-account-role]')?.value || 'viewer';
        const allowedViews = [...row.querySelectorAll('[data-account-module]:checked')].map((input) => input.value);
        const data = await adminAction({ action: 'update_account_permissions', id: row.dataset.accountPermissionRow, expectedVersion: row.dataset.accountVersion || '', role, allowedViews });
        // Refresh only the saved row; keep unfinished edits to other accounts.
        row.outerHTML = accountPermissionHtml(data.account);
        updateDistribution([data.account]);
        alert('帳號權限已更新。下次登入會套用新權限。');
      } catch (err) {
        alert(`更新帳號權限失敗：${err.message}`);
      }
    });
  });

  const downloadJson = (filename, value) => {
    const blob = new Blob([JSON.stringify(value, null, 2)], { type: 'application/json;charset=utf-8' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    link.click();
    URL.revokeObjectURL(link.href);
  };

  const clearTestData = async () => {
    const confirmText = '清空全部營運資料';
    const input = window.prompt(`將清除全部營運資料，包括正式工單、客戶、財務、價格規則及 LINE 綁定。\n帳號、財務密碼與系統設定會保留。\n\n如果確定要清空，請輸入：${confirmText}`);
    if (input !== confirmText) return;
    return maintenanceRequest('/api/admin/clear-test-data', { confirm: confirmText });
  };

  const maintenanceRequest = async (url, payload) => {
    try {
      const token = state.authToken;
      const sensitive = ['/api/admin/restore', '/api/admin/clear-test-data'].includes(url);
      const body = sensitive ? await withAdminConfirmation(payload, token) : payload;
      return body
        ? await writeApiJson(url, token, body, { timeout: 65000 })
        : await readApiJson(url, token, { timeout: 65000 });
    } catch (error) {
      if (error.httpStatus === 413) throw new Error('檔案超過網站可傳輸的大小，請聯絡系統管理員。');
      throw error;
    }
  };

  const fileInput = $('restoreBackupFile');
  const preview = $('backupPreview');
  const restoreButton = $('restoreBackupBtn');
  const pointSelect = $('restorePointSelect');
  const pointStatus = $('restorePointStatus');
  const downloadPoint = $('downloadRestorePoint');
  const entityLabels = {
    orders: '工單', customers: '客戶', receivables: '應收', payables: '應付', inventory: '庫存',
    priceRules: '價格規則', audits: '稽核', events: '通知', aiCorrections: 'AI 修正', lineDestinations: 'LINE 綁定',
    lineTaskHistory: 'LINE 待辦歷史',
  };
  let selectedBackup = null;
  let previewRevision = 0;
  const clearPreview = () => {
    ++previewRevision;
    selectedBackup = null;
    if (restoreButton) restoreButton.disabled = true;
  };
  const backupDate = value => {
    if (!value) return '日期未記錄';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '日期未記錄' : date.toLocaleString('zh-TW');
  };
  fileInput?.addEventListener('change', async () => {
    clearPreview();
    const file = fileInput.files?.[0];
    const revision = previewRevision;
    if (!file) { preview.textContent = '請選擇備份檔。'; return; }
    preview.textContent = '正在檢查備份…';
    try {
      let backup;
      try { backup = JSON.parse(await file.text()); }
      catch { throw new Error('請選擇有效的 JSON 備份檔。'); }
      if (revision !== previewRevision) return;
      // Reserve room for the confirmation and request ID in the Vercel request.
      if (new Blob([JSON.stringify({ backup })]).size > 4_490_000) {
        throw new Error('資料超過網站單次上傳上限，請由系統管理員協助還原。');
      }
      const info = await maintenanceRequest('/api/admin/restore-preview', { backup });
      if (revision !== previewRevision) return;
      const counts = Object.entries(entityLabels).map(([key, label]) =>
        key in info.counts ? `${label} ${info.counts[key]} 筆` : `${label}維持現況`);
      preview.textContent = [
        `備份日期：${backupDate(info.exportedAt)}`, counts.join('、'),
        ...Object.entries(info.adjustments || {}).map(([status, count]) => `舊工單狀態「${status}」${count} 筆將換成現行名稱`),
        `一般設定${info.settings ? '將還原' : '維持現況'}，上光選項${info.glossOptions ? '將還原' : '維持現況'}。`,
      ].join('。');
      selectedBackup = { backup, requestId: info.requestId };
      restoreButton.disabled = false;
    } catch (err) {
      if (revision === previewRevision) preview.textContent = `無法還原：${err.message}`;
    }
  });
  if (fileInput) window.addEventListener('app:auth-changed', () => {
    clearPreview();
    fileInput.value = '';
    preview.textContent = '選擇檔案後可先核對備份日期與資料筆數。';
    pointSelect.replaceChildren();
    pointSelect.hidden = downloadPoint.hidden = true;
    pointStatus.textContent = '';
  });

  bindBusyClick('refreshRestorePoints', async () => {
    const token = state.authToken;
    try {
      const data = await maintenanceRequest('/api/admin/restore-points');
      if (state.authToken !== token) return;
      pointSelect.replaceChildren(...data.points.map(point => new Option(backupDate(point.exportedAt), point.id)));
      pointSelect.hidden = downloadPoint.hidden = !data.points.length;
      pointStatus.textContent = data.points.length ? '' : '目前沒有還原前的復原檔。';
    } catch (error) {
      if (state.authToken === token) pointStatus.textContent = `讀取復原檔失敗：${error.message}`;
    }
  });
  bindBusyClick('downloadRestorePoint', async () => {
    const token = state.authToken;
    const id = pointSelect.value;
    if (!id) return;
    try {
      const data = await maintenanceRequest(`/api/admin/restore-points?id=${encodeURIComponent(id)}`);
      if (state.authToken !== token) return;
      downloadJson(`sanqing-before-restore-${data.backup.exportedAt}.json`, data.backup);
    } catch (error) {
      if (state.authToken === token) pointStatus.textContent = `下載失敗：${error.message}`;
    }
  });

  $('createAccountForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    return runAccountAction(form?.querySelector('button[type="submit"]'), async () => {
      const password = $('newAccountPassword')?.value || '';
      const confirm = $('newAccountPasswordConfirm')?.value || '';
      if (password !== confirm) return alert('兩次輸入的帳戶密碼不同。');
      try {
        const data = await adminAction({
          action: 'create_account',
          username: $('newAccountUsername')?.value.trim(),
          display: $('newAccountDisplay')?.value.trim(),
          role: $('newAccountRole')?.value,
          allowedViews: selectedPermissionViews($('newAccountModules')),
          password,
        });
        const list = $('accountPermissionsList');
        if (list) {
          if (!list.querySelector('[data-account-permission-row]')) list.innerHTML = '';
          list.insertAdjacentHTML('beforeend', accountPermissionHtml(data.account));
          updateDistribution([data.account]);
        }
        form?.reset();
        renderNewAccountPermissions();
        alert('帳戶已新增。');
      } catch (err) {
        alert(`新增帳戶失敗：${err.message}`);
      }
    });
  });

  const financePasswordAction = createBusyAction();
  $('financePasswordForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    return financePasswordAction({
      button: form?.querySelector('button[type="submit"]'),
      controls: form?.querySelectorAll('input, button') || [],
      task: async () => {
        const password = $('newFinancePassword')?.value || '';
        const confirm = $('newFinancePasswordConfirm')?.value || '';
        if (password !== confirm) return alert('兩次輸入的財經密碼不同。');
        try {
          await adminAction({ action: 'change_finance_password', password });
          form?.reset();
          alert('財經密碼已更新。');
        } catch (err) {
          alert(`更改財經密碼失敗：${err.message}`);
        }
      },
    });
  });

  bindBusyClick('clearTestDataBtn', async () => {
    try {
      const result = await clearTestData();
      if (!result) return;
      const total = Object.values(result.cleared || {}).reduce((sum, count) => sum + Number(count || 0), 0);
      alert(`營運資料已清空，共清除 ${total} 筆。系統會重新整理畫面。`);
      window.location.reload();
    } catch (err) {
      alert(`清空營運資料失敗：${err.message}`);
    }
  });

  bindBusyClick('downloadBackupBtn', async () => {
    try {
      const data = await maintenanceRequest('/api/admin/backup');
      const stamp = new Date().toISOString().slice(0, 19).replace(/[T:]/g, '-');
      downloadJson(`sanqing-backup-${stamp}.json`, data.backup);
      alert('備份檔已下載。請把它放在安全的位置。');
    } catch (err) {
      alert(`下載備份失敗：${err.message}`);
    }
  });

  let restoring = false;
  restoreButton?.addEventListener('click', async () => {
    if (!selectedBackup || restoring) return;
    const confirmText = '還原備份';
    if (window.prompt(`即將用預覽中的資料覆蓋現有紀錄。系統會先自動建立復原檔。\n請輸入「${confirmText}」以繼續。`) !== confirmText) return;
    const selection = selectedBackup;
    restoring = fileInput.disabled = restoreButton.disabled = true;
    restoreButton.textContent = '正在還原…';
    try {
      await maintenanceRequest('/api/admin/restore', { ...selection, confirm: confirmText });
      if (selectedBackup !== selection) return;
      alert('備份已還原。可在「系統維護與備份」下載還原前的復原檔。');
      window.location.reload();
    } catch (err) {
      if (selectedBackup === selection) preview.textContent = `未能確認還原結果：${err.message}。可按「查看復原檔」核對。`;
    } finally {
      restoring = fileInput.disabled = false;
      restoreButton.disabled = !selectedBackup;
      restoreButton.textContent = '確認還原備份';
    }
  });

  $('settingsForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    clearAutosaveTimer();
    if (settingsInFlight) { autosaveQueued = true; return; }
    await persistSettings('general');
  });

  const resetAction = createBusyAction();
  $('resetSettingsBtn')?.addEventListener('click', async () => {
    const form = $('settingsForm');
    return resetAction({ button: $('resetSettingsBtn'), controls: form?.querySelectorAll('input, select, textarea, button') || [], task: async () => {
      clearAutosaveTimer();
      autosaveQueued = false;
      while (settingsInFlight) await settingsInFlight;
      if (settingsBlocked) { status('請先複製保留修改，再重新整理核對後恢復預設。'); return; }
      await persistSettings('reset');
    } });
  });

  const accessAction = createBusyAction();
  $('saveOpenAccessBtn')?.addEventListener('click', async () => {
    const button = $('saveOpenAccessBtn');
    return accessAction({ button, controls: [$('settingsOpenAccess')], task: async () => {
      while (settingsInFlight) await settingsInFlight;
      if (settingsBlocked) { accessStatus('請先複製保留修改，再重新整理核對。'); return; }
      if (accessDirty) await persistSettings('access');
      else accessStatus('權限設定沒有變更');
    } });
  });

  $('settingsForm')?.addEventListener('settings:leave-category', (event) => {
    const unfinished = [...document.querySelectorAll('[data-settings-module-label], [data-settings-module-description], [data-settings-module-page-note], [data-settings-module-icon]')].some(input => !input.value.trim());
    if (unfinished) {
      status('尚未儲存：請先填妥模組設定欄位。');
      event.preventDefault();
      return;
    }
    if (settingsDirty) collectSettings();
  });

  const trackSettingEdit = (event) => {
    if (event.target?.id === 'settingsOpenAccess') {
      accessDraft = !!event.target.checked;
      accessDirty = accessDraft !== !!state.settings.openAccess;
      accessStatus(accessDirty ? '權限已變更，請按「確認權限設定」。' : '權限設定沒有變更');
      return;
    }
    settingsDirty = true;
    editRevision++;
    const preview = collectSettings();
    applyRuntimeBranding(preview);
    updateSettingsPreview(preview);
    queueAutosave();
  };
  // Browsers commonly dispatch `change` only on blur, even after the same
  // `input` value has already been saved. Track each control independently so
  // that blur does not resend it, while change-only controls still save.
  const settingControlValue = (target) => (
    target?.type === 'checkbox' || target?.type === 'radio'
      ? `checked:${!!target.checked}` : `value:${target?.value}`
  );
  $('settingsForm')?.addEventListener('input', (event) => {
    if (event.target && typeof event.target === 'object') lastInputValues.set(event.target, settingControlValue(event.target));
    trackSettingEdit(event);
  });
  $('settingsForm')?.addEventListener('change', (event) => {
    const target = event.target;
    const duplicate = !!target && typeof target === 'object' && lastInputValues.has(target)
      && lastInputValues.get(target) === settingControlValue(target);
    if (target && typeof target === 'object') lastInputValues.delete(target);
    if (!duplicate) trackSettingEdit(event);
    if (event.target?.id !== 'settingsOpenAccess' && !activeSettingsModuleId) renderModuleSettingsNavigator(collectSettings());
  });
}
