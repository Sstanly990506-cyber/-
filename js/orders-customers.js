import { readCustomerDirectory, readCompanySuggestions } from './customer-directory.js?v=20261203-code-improvements-4';
import { $ } from './shared.js?v=20261203-code-improvements-4';

const ORDER_COMPANY_FIELDS = {
  billingCustomerInput: { label: '客人', role: '兩者' },
  upstreamInput: { label: '上游客戶', role: '上游' },
  downstreamInput: { label: '下游客戶', role: '下游' },
};

let dismissedMissingCustomerKey = '';

function normalizeCompanyName(value) {
  return String(value || '').trim().replace(/\s+/g, '').toLowerCase();
}

function findExactCustomerByName(state, name) {
  const key = normalizeCompanyName(name);
  if (!key) return null;
  const matches = state.customers.filter(customer => normalizeCompanyName(customer.name) === key);
  return matches.length === 1 ? matches[0] : null;
}

function normalizeCustomerRole(role) {
  return role === '客人' ? '兩者' : String(role || '兩者');
}

function customerMatchesField(customer, fieldId) {
  const role = normalizeCustomerRole(customer.role);
  if (fieldId === 'downstreamInput') return ['下游', '兩者'].includes(role);
  return ['上游', '兩者'].includes(role);
}

function ensureCompanySuggestionList(input, fieldId) {
  const listId = `${fieldId}Suggestions`;
  let list = document.getElementById(listId);
  if (!list) {
    list = document.createElement('div');
    list.id = listId;
    list.className = 'order-company-suggestions hidden';
    list.setAttribute('role', 'listbox');
    input.parentElement?.classList.add('order-company-input-wrap');
    input.insertAdjacentElement('afterend', list);
  }
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', listId);
  input.setAttribute('aria-expanded', String(!list.classList.contains('hidden')));
  return list;
}

function hideCompanySuggestions(input, list) {
  list.classList.add('hidden');
  list.dataset.activeIndex = '-1';
  input.setAttribute('aria-expanded', 'false');
  input.removeAttribute('aria-activedescendant');
}

function renderCompanySuggestions(customers, input, list, append = false) {
  if (!append) {
    list.replaceChildren();
    list.dataset.activeIndex = '-1';
    input.removeAttribute('aria-activedescendant');
  }
  const offset = list.querySelectorAll('.order-company-suggestion').length;
  list.append(...customers.map((customer, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.id = `${list.id}Option${offset + index}`;
    button.className = 'order-company-suggestion';
    button.dataset.customerAddress = customer.address || '';
    button.dataset.customerName = customer.name || '';
    button.setAttribute('role', 'option');
    const name = document.createElement('strong');
    name.textContent = customer.name || '-';
    const detail = document.createElement('span');
    detail.textContent = [customer.phone, customer.address].filter(Boolean).join(' / ') || normalizeCustomerRole(customer.role);
    button.append(name, detail);
    return button;
  }));
  if (!list.childElementCount) return hideCompanySuggestions(input, list);
  list.classList.remove('hidden');
  if (!append) list.scrollTop = 0;
  input.setAttribute('aria-expanded', 'true');
}

function selectCompanySuggestion(input, list, button) {
  if (!button?.dataset.customerName) return;
  input.value = button.dataset.customerName;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.dispatchEvent(new Event('change', { bubbles: true }));
  if (input.id === 'downstreamInput' && button.dataset.customerAddress) {
    const address = $('orderAddress');
    const master = button.dataset.customerAddress;
    if (!address.value.trim() || address.value === master ||
        window.confirm(`目前送貨地址為「${address.value}」。要改用「${button.dataset.customerName}」的主檔地址「${master}」嗎？`)) {
      address.value = master;
    }
    address.dispatchEvent(new Event('input', { bubbles: true }));
  }
  input.focus({ preventScroll: true });
  hideCompanySuggestions(input, list);
}

function moveCompanySuggestion(input, list, direction) {
  const options = [...list.querySelectorAll('.order-company-suggestion')];
  if (!options.length) return;
  const current = Number(list.dataset.activeIndex ?? -1);
  const next = Math.max(0, Math.min(options.length - 1, current + direction));
  options.forEach((option, index) => {
    const active = index === next;
    option.classList.toggle('is-active', active);
    option.setAttribute('aria-selected', String(active));
  });
  list.dataset.activeIndex = String(next);
  input.setAttribute('aria-activedescendant', options[next].id);
  options[next].scrollIntoView({ block: 'nearest' });
}

function bindCompanyAutocomplete(state, input, fieldId) {
  const list = ensureCompanySuggestionList(input, fieldId);
  const role = fieldId === 'downstreamInput' ? '下游' : '上游';
  let timer, controller, cursor, loading;
  const seen = new Set();

  function cancel() {
    clearTimeout(timer);
    controller?.abort();
    cursor = null;
    loading = false;
    list.removeAttribute('aria-busy');
  }

  async function loadPage() {
    if (loading || controller.signal.aborted) return;
    const { signal } = controller;
    const token = state.authToken;
    const query = normalizeCompanyName(input.value);
    const append = !!cursor;
    loading = true;
    list.setAttribute('aria-busy', 'true');
    try {
      const page = await readCompanySuggestions(state, query, role, cursor, signal);
      if (signal.aborted || token !== state.authToken || document.activeElement !== input ||
          normalizeCompanyName(input.value) !== query) return;
      cursor = page.nextCursor;
      const rows = page.items.filter(row => {
        if (seen.has(row.id)) return false;
        seen.add(row.id);
        return true;
      });
      renderCompanySuggestions(rows, input, list, append);
      if (seen.size) {
        let summary = list.querySelector('small');
        if (!summary) {
          summary = document.createElement('small');
          summary.setAttribute('role', 'presentation');
          list.prepend(summary);
        }
        summary.textContent = cursor ? `已顯示 ${seen.size} / ${page.total} 家，往下滑看更多` : `共 ${seen.size} 家`;
      }
    } catch {
      if (signal.aborted || token !== state.authToken || document.activeElement !== input) return;
      if (!append) {
        const local = state.customers.filter(row => row.active !== false &&
          customerMatchesField(row, fieldId) && [row.name, row.aliases || ''].some(value => normalizeCompanyName(value).includes(query)));
        renderCompanySuggestions(local, input, list);
      }
      const warning = list.querySelector('small') || document.createElement('small');
      warning.textContent = '清單載入失敗，結果可能不完整。請重新搜尋。';
      list.append(warning);
      list.classList.remove('hidden');
      input.setAttribute('aria-expanded', 'true');
      cursor = null;
    } finally {
      if (!signal.aborted) {
        loading = false;
        list.removeAttribute('aria-busy');
      }
    }
  }

  function refreshSuggestions() {
    cancel();
    hideCompanySuggestions(input, list);
    seen.clear();
    controller = new AbortController();
    timer = setTimeout(loadPage, input.value.trim() ? 200 : 0);
  }

  list.addEventListener('scroll', () => {
    if (cursor && list.scrollTop + list.clientHeight >= list.scrollHeight - 100) loadPage();
  });
  input.addEventListener('focus', refreshSuggestions);
  input.addEventListener('input', refreshSuggestions);
  input.addEventListener('click', () => {
    if (controller?.signal.aborted) refreshSuggestions();
  });
  input.addEventListener('blur', () => {
    cancel();
    window.setTimeout(() => {
      if (document.activeElement !== input) hideCompanySuggestions(input, list);
    }, 120);
  });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (list.classList.contains('hidden')) return refreshSuggestions();
      moveCompanySuggestion(input, list, event.key === 'ArrowDown' ? 1 : -1);
      return;
    }
    if (event.key === 'Enter' && Number(list.dataset.activeIndex) >= 0) {
      event.preventDefault();
      event.stopImmediatePropagation();
      selectCompanySuggestion(input, list, list.querySelectorAll('.order-company-suggestion')[Number(list.dataset.activeIndex)]);
      cancel();
      return;
    }
    if (event.key === 'Escape') {
      cancel();
      hideCompanySuggestions(input, list);
    }
  }, { capture: true });
  // Keep focus on the input, but only select on click so touch scrolling is safe.
  list.addEventListener('pointerdown', event => event.preventDefault());
  list.addEventListener('click', event => {
    const button = event.target.closest('.order-company-suggestion');
    if (!button) return;
    selectCompanySuggestion(input, list, button);
    cancel();
  });
}

export function hideMissingCustomerPrompt() {
  const prompt = $('orderMissingCustomerPrompt');
  if (!prompt) return;
  prompt.classList.add('hidden');
  prompt.classList.remove('is-success');
  delete prompt.dataset.fieldId;
  delete prompt.dataset.customerName;
  delete prompt.dataset.customerRole;
  delete prompt.dataset.existingCustomerId;
}

let lookupSequence = 0;
async function updateMissingCustomerPrompt(state, fieldId) {
  const config = ORDER_COMPANY_FIELDS[fieldId];
  const input = $(fieldId);
  const prompt = $('orderMissingCustomerPrompt');
  const text = $('orderMissingCustomerText');
  if (!config || !input || !prompt || !text) return;
  const name = input.value.trim();
  const sequence = ++lookupSequence;
  const token = state.authToken;
  if (!name) return hideMissingCustomerPrompt();
  try {
    const customers = await readCustomerDirectory(state, name, { limit: 2, exactName: true });
    if (customers.length > 1) throw new Error('同名客戶有多筆，請先核對客戶主檔。');
    if (sequence !== lookupSequence || input.value.trim() !== name || token !== state.authToken) return;
    state = { customers };
    const destination = fieldId === 'downstreamInput' ? findExactCustomerByName(state, name) : null;
    const address = $('orderAddress');
    if (destination?.active !== false && destination?.address && !address.value.trim()) {
      address.value = destination.address;
      address.dispatchEvent(new Event('input', { bubbles: true }));
    }
  } catch (error) {
    if (sequence !== lookupSequence || input.value.trim() !== name || token !== state.authToken) return;
    hideMissingCustomerPrompt();
    text.textContent = error.message;
    prompt.classList.remove('hidden');
    $('addMissingCustomerBtn').hidden = true;
    return;
  }
  $('addMissingCustomerBtn').hidden = false;
  const exact = findExactCustomerByName(state, name);
  if (!name || (exact && exact.active !== false)) {
    if (!name || prompt.dataset.fieldId === fieldId) hideMissingCustomerPrompt();
    return;
  }

  const key = `${fieldId}:${normalizeCompanyName(name)}`;
  if (dismissedMissingCustomerKey === key) return hideMissingCustomerPrompt();
  const similar = state.customers
    .filter((customer) => customer.active !== false && (
      normalizeCompanyName(customer.name).includes(normalizeCompanyName(name))
      || normalizeCompanyName(name).includes(normalizeCompanyName(customer.name))
    ))
    .slice(0, 3)
    .map((customer) => customer.name);

  prompt.dataset.fieldId = fieldId;
  prompt.dataset.customerName = name;
  prompt.dataset.customerRole = config.role;
  prompt.dataset.existingCustomerId = exact?.id || '';
  prompt.classList.remove('hidden', 'is-success');
  text.textContent = exact
    ? `公司「${name}」目前已停用，要重新啟用嗎？`
    : `找不到${config.label}「${name}」，要新增到客戶資料嗎？${similar.length ? ` 可能相近：${similar.join('、')}。` : ''}`;
  $('addMissingCustomerBtn').textContent = exact ? '重新啟用' : '新增公司';
}

async function addMissingCustomerFromOrder(state, saveCustomer, renderAll) {
  const prompt = $('orderMissingCustomerPrompt');
  const text = $('orderMissingCustomerText');
  const name = prompt?.dataset.customerName?.trim() || '';
  const button = $('addMissingCustomerBtn');
  if (!name || button.disabled) return;
  const original = button.textContent;
  const token = state.authToken;
  button.disabled = true;
  button.textContent = '處理中…';
  let reactivated;
  try {
    const customers = await readCustomerDirectory(state, name, { limit: 2, exactName: true });
    if (customers.length > 1) throw new Error('同名客戶有多筆，請先核對客戶主檔。');
    if (token !== state.authToken || prompt.dataset.customerName !== name) return;
    const existing = findExactCustomerByName({customers}, name);
    reactivated = existing?.active === false;
    if (!existing || reactivated) {
      const customer = existing || { id: crypto.randomUUID(), name, role: prompt.dataset.customerRole || '兩者', phone: '', address: '', taxId: '' };
      if (!await saveCustomer('customers', {...customer, active:true}, existing?._updatedAt || 0)) return;
    } else {
      text.textContent = '客戶已存在於主檔。';
      return;
    }
  } catch (error) {
    if (token === state.authToken && prompt.dataset.customerName === name) text.textContent = error.message;
    return;
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
  if (token !== state.authToken || prompt.dataset.customerName !== name) return;
  dismissedMissingCustomerKey = '';
  renderAll();
  prompt.classList.remove('hidden');
  prompt.classList.add('is-success');
  text.textContent = reactivated
    ? `已重新啟用「${name}」。`
    : `已新增「${name}」。之後可到客戶資料補上統編、電話與地址。`;
  $('addMissingCustomerBtn').textContent = reactivated ? '已啟用' : '已新增';
  window.setTimeout(() => {
    if (prompt.dataset.customerName === name) hideMissingCustomerPrompt();
  }, 1800);
}

export function bindMissingCustomerEvents(state, saveCustomer, renderAll) {
  Object.keys(ORDER_COMPANY_FIELDS).forEach((fieldId) => {
    const input = $(fieldId);
    if (!input) return;
    bindCompanyAutocomplete(state, input, fieldId);
    input.addEventListener('blur', () => updateMissingCustomerPrompt(state, fieldId));
    input.addEventListener('input', () => {
      const prompt = $('orderMissingCustomerPrompt');
      if (prompt?.dataset.fieldId === fieldId && prompt.dataset.customerName !== input.value.trim()) hideMissingCustomerPrompt();
    });
  });
  $('addMissingCustomerBtn')?.addEventListener('click', () => addMissingCustomerFromOrder(state, saveCustomer, renderAll));
  $('dismissMissingCustomerBtn')?.addEventListener('click', () => {
    const prompt = $('orderMissingCustomerPrompt');
    dismissedMissingCustomerKey = `${prompt?.dataset.fieldId || ''}:${normalizeCompanyName(prompt?.dataset.customerName)}`;
    hideMissingCustomerPrompt();
  });
}
