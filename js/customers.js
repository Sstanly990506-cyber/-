import { $ } from './shared.js';

function getCustomerRoles(state) {
  const roles = state.settings?.moduleInternals?.customers?.roles || { '上游': true, '下游': true, '兩者': true };
  const items = ['兩者', '上游', '下游'].filter((role) => roles[role] !== false);
  return items.length ? items : ['兩者'];
}

function normalizeCustomerRole(role) {
  return role === '客人' ? '兩者' : role;
}

function renderCustomerRoleOptions(state) {
  const select = $('customerRole');
  if (!select) return;
  const roles = getCustomerRoles(state);
  const current = select.value;
  select.replaceChildren(...roles.map((role) => new Option(role, role)));
  select.value = roles.includes(current) ? current : roles[0];
}

function fillCustomerForm(customer) {
  if (!customer) return;
  $('customerName').value = customer.name || '';
  $('customerTaxId').value = customer.taxId || '';
  $('customerPhone').value = customer.phone || '';
  $('customerFax').value = customer.fax || '';
  $('customerAddress').value = customer.address || '';
  $('customerRole').value = normalizeCustomerRole(customer.role) || $('customerRole').value;
}

function normalizePhone(phone = '') {
  const value = phone.trim();
  if (/^02\d{8}$/.test(value)) return value.replace(/^(02)(\d{4})(\d{4})$/, '$1-$2-$3');
  if (/^\d{8}$/.test(value)) return value.replace(/^(\d{4})(\d{4})$/, '$1-$2');
  return value;
}

function normalizeTaxId(taxId = '') {
  return taxId.replace(/\D/g, '').slice(0, 8);
}

function inferRoleFromHistory(state, name) {
  const key = (name || '').trim();
  if (!key) return null;
  const asUp = state.orders.some((o) => (o.upstream || '').trim() === key);
  const asDown = state.orders.some((o) => (o.downstream || '').trim() === key);
  const asBilling = state.orders.some((o) => (o.billingCustomer || '').trim() === key);
  if ((asUp || asBilling) && asDown) return '兩者';
  if (asUp || asBilling) return '上游';
  if (asDown) return '下游';
  return null;
}

function updateCustomerSmartHint(state) {
  const hint = $('customerSmartHint');
  if (!hint) return;
  const name = $('customerName')?.value.trim() || '';
  if (!name) {
    hint.textContent = '';
    return;
  }

  const existed = state.customers.find((c) => (c.name || '').trim().toLowerCase() === name.toLowerCase());
  if (existed && existed.id === $('customerForm').dataset.editingCustomerId) {
    hint.textContent = '';
    return;
  }
  if (existed) {
    hint.textContent = `客戶「${name}」已存在（目前${existed.active === false ? '停用' : '啟用'}）。`;
    return;
  }

  const role = inferRoleFromHistory(state, name);
  if (role) {
    hint.textContent = `已依歷史資料選用「${role}」。`;
    const roles = getCustomerRoles(state);
    if (roles.includes(role)) $('customerRole').value = role;
    return;
  }

  hint.textContent = '';
}

export function renderCustomerOptions(state) {
  const upstream = $('upstreamOptions');
  const downstream = $('downstreamOptions');
  const billing = $('billingCustomerOptions');
  if (!upstream || !downstream || !billing) return;
  upstream.innerHTML = '';
  downstream.innerHTML = '';
  billing.innerHTML = '';
  const active = state.customers.filter((c) => c.active !== false);
  const billingAndUpstream = active.filter((c) => ['上游', '兩者'].includes(normalizeCustomerRole(c.role)));

  billingAndUpstream.forEach((c) => upstream.append(new Option(c.name, c.name)));
  active
    .filter((c) => normalizeCustomerRole(c.role) === '下游' || normalizeCustomerRole(c.role) === '兩者')
    .forEach((c) => downstream.append(new Option(c.name, c.name)));
  billingAndUpstream.forEach((c) => billing.append(new Option(c.name, c.name)));
}

export function renderCustomers(state) {
  renderCustomerRoleOptions(state);
  const body = $('customersTbody');
  if (!body) return;
  body.replaceChildren();
  const keyword = ($('customerSearch')?.value || '').trim().toLowerCase();

  state.customers
    .filter((c) => {
      if (!keyword) return true;
      return [c.name, c.taxId || '', c.phone || '', c.address || ''].join(' ').toLowerCase().includes(keyword);
    })
    .forEach((c) => {
      const tr = document.createElement('tr');
      [c.name || '-', c.taxId || '-', c.phone || '-', c.address || '-', normalizeCustomerRole(c.role) || '-'].forEach((value) => {
        const td = document.createElement('td');
        td.textContent = value;
        tr.append(td);
      });

      const statusTd = document.createElement('td');
      const tag = document.createElement('span');
      tag.className = `tag ${c.active === false ? 'off' : ''}`.trim();
      tag.textContent = c.active === false ? '停用' : '啟用';
      statusTd.append(tag);
      tr.append(statusTd);

      const actions = document.createElement('td');
      actions.className = 'actions';
      const edit = document.createElement('button');
      edit.className = 'btn';
      edit.type = 'button';
      edit.dataset.editCustomer = c.id;
      edit.textContent = '編輯';
      const toggle = document.createElement('button');
      toggle.className = 'btn';
      toggle.type = 'button';
      toggle.dataset.toggleCustomer = c.id;
      toggle.textContent = c.active === false ? '啟用' : '停用';
      actions.append(edit, toggle);
      tr.append(actions);
      body.append(tr);
    });

  renderCustomerOptions(state);
}

export function bindCustomerEvents(state, saveState, renderAll) {
  const form = $('customerForm');
  function setEditing(id = '') {
    if (id) form.dataset.editingCustomerId = id;
    else delete form.dataset.editingCustomerId;
    $('customerFormTitle').textContent = id ? '編輯客戶' : '新增客戶';
    $('saveCustomerBtn').textContent = id ? '儲存修改' : '新增客戶';
    $('cancelCustomerEditBtn').hidden = !id;
  }
  function clearForm() {
    form.reset();
    setEditing();
    renderCustomerRoleOptions(state);
    updateCustomerSmartHint(state);
  }
  $('cancelCustomerEditBtn')?.addEventListener('click', clearForm);
  let previousAccountId = state.accountId;
  window.addEventListener('app:auth-changed', () => {
    if (state.accountId !== previousAccountId && $('customerForm')) clearForm();
    previousAccountId = state.accountId;
  });
  form?.addEventListener('submit', (e) => {
    e.preventDefault();
    const editingId = e.target.dataset.editingCustomerId || '';
    const name = $('customerName').value.trim();
    if (!name) { $('customerName').focus(); return alert('請輸入客戶名稱。'); }
    const role = $('customerRole').value || getCustomerRoles(state)[0];
    const taxId = normalizeTaxId($('customerTaxId')?.value.trim() || '');
    const phone = normalizePhone($('customerPhone').value.trim());
    const fax = normalizePhone($('customerFax').value.trim());
    const address = $('customerAddress').value.trim();
    if ($('customerTaxId')?.value.trim() && taxId.length !== 8) return alert('統編需要 8 碼數字。');

    const duplicate = state.customers.find((c) => c.id !== editingId && (c.name || '').trim().toLowerCase() === name.toLowerCase());
    if (duplicate) {
      if (!editingId && duplicate.active === false) {
        if (!window.confirm(`客戶「${name}」已停用。確定要重新啟用，並套用這次填寫的資料嗎？`)) return;
        duplicate.active = true;
        duplicate.role = role || duplicate.role;
        duplicate.taxId = taxId || duplicate.taxId;
        duplicate.phone = phone || duplicate.phone;
        duplicate.fax = fax || duplicate.fax;
        duplicate.address = address || duplicate.address;
        saveState();
        clearForm();
        renderAll();
        return alert(`已重新啟用既有客戶：${name}`);
      }
      return alert(`客戶已存在：${name}`);
    }

    if (editingId) {
      const target = state.customers.find((c) => c.id === editingId);
      if (!target) return alert('目前列表已找不到這位客戶，請先確認搜尋條件或重新載入，再編輯資料。');
      target.name = name;
      target.role = role;
      target.taxId = taxId;
      target.phone = phone;
      target.fax = fax;
      target.address = address;
    } else {
      state.customers.push({ id: crypto.randomUUID(), name, role, taxId, phone, fax, address, active: true });
    }
    saveState();
    clearForm();
    renderAll();
  });

  $('customerName')?.addEventListener('input', () => updateCustomerSmartHint(state));
  $('customerSearch')?.addEventListener('input', () => renderCustomers(state));

  $('customersTbody')?.addEventListener('click', (e) => {
    const editBtn = e.target.closest('button[data-edit-customer]');
    if (editBtn) {
      const customer = state.customers.find((c) => c.id === editBtn.dataset.editCustomer);
      if (!customer) return;
      setEditing(customer.id);
      fillCustomerForm(customer);
      $('customerName').focus();
      updateCustomerSmartHint(state);
      return;
    }

    const btn = e.target.closest('button[data-toggle-customer]');
    if (!btn) return;
    const customer = state.customers.find((c) => c.id === btn.dataset.toggleCustomer);
    if (!customer) return;
    customer.active = !customer.active;
    saveState();
    renderAll();
  });

  updateCustomerSmartHint(state);
}
