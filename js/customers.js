import { $ } from './shared.js?v=20261203-code-improvements-4';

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
  if ($('customerAliases')) $('customerAliases').value = customer.aliases || '';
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
    hint.textContent = `目前載入的工單曾使用此客戶作為「${role}」，請確認後選擇角色。`;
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

  const pending = state.outbox?.list('customers') || [];
  const byId = new Map(pending.map(job => [job.row.id, job]));
  [...pending.map(job => job.row), ...state.customers.filter(c => !byId.has(c.id))]
    .filter((c) => {
      if (!keyword) return true;
      return [c.name, c.aliases, c.taxId || '', c.phone || '', c.address || ''].join(' ').toLowerCase().includes(keyword);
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
      if (byId.has(c.id)) {
        edit.textContent = byId.get(c.id).status;
        delete edit.dataset.editCustomer;
        edit.onclick = () => state.outbox.open();
        actions.append(edit);
      } else {
        actions.append(edit, toggle);
        if (state.canOpenOrders?.()) {
          const history = document.createElement('button');
          history.type = 'button';
          history.className = 'btn';
          history.textContent = '往來紀錄';
          history.onclick = () => window.dispatchEvent(new CustomEvent('app:customer-activity', {detail:c}));
          actions.append(history);
        }
      }
      tr.append(actions);
      body.append(tr);
    });

  renderCustomerOptions(state);
}

export function bindCustomerEvents(state, saveCustomer, renderAll) {
  const form = $('customerForm');
  let opened = null;
  let openedFields;
  let newId;
  let saving = false;
  const inputs = { ...($('customerAliases') ? {aliases:'customerAliases'} : {}), name: 'customerName', role: 'customerRole', taxId: 'customerTaxId', phone: 'customerPhone', fax: 'customerFax', address: 'customerAddress' };
  const labels = { aliases:'客戶別名', name: '客戶名稱', role: '角色', taxId: '統一編號', phone: '電話', fax: '傳真', address: '地址' };
  function fields() {
    const result = Object.fromEntries(Object.entries(inputs).map(([key, id]) => [key, $(id).value.trim()]));
    result.taxId = normalizeTaxId(result.taxId);
    result.phone = normalizePhone(result.phone);
    result.fax = normalizePhone(result.fax);
    return result;
  }
  function setEditing(customer = null) {
    opened = customer && { ...customer };
    if (opened) form.dataset.editingCustomerId = opened.id;
    else delete form.dataset.editingCustomerId;
    $('customerFormTitle').textContent = opened ? '編輯客戶' : '新增客戶';
    $('saveCustomerBtn').textContent = opened ? '儲存修改' : '新增客戶';
    $('cancelCustomerEditBtn').hidden = !opened;
  }
  function clearForm() {
    form.reset();
    newId = null;
    setEditing();
    renderCustomerRoleOptions(state);
    updateCustomerSmartHint(state);
  }
  async function save(record, expected, onSuccess) {
    if (saving) return;
    saving = true;
    const owner = state.accountId;
    const controls = [...form.elements];
    const disabled = controls.map(control => control.disabled);
    controls.forEach(control => { control.disabled = true; });
    const button = $('saveCustomerBtn');
    button.textContent = '儲存中…';
    const status = $('customerSaveStatus');
    status.textContent = '正在儲存客戶資料…';
    try {
      const send = row => saveCustomer('customers', row, expected);
      const result = state.outbox && onSuccess === clearForm
        ? await state.outbox.submit('customers', record, expected, send) : await send(record);
      if (result && state.accountId === owner) {
        status.textContent = result.pending ? '已加密暫存，請查看儲存狀態。' : '客戶資料已儲存。';
        onSuccess?.();
        if (result.pending) renderCustomers(state);
      }
    } catch (error) {
      if (state.accountId === owner) status.textContent = `客戶資料未確認儲存，請先核對列表。輸入內容已保留。${error.message}`;
    } finally {
      saving = false;
      controls.forEach((control, index) => { control.disabled = disabled[index]; });
      button.textContent = opened ? '儲存修改' : '新增客戶';
    }
  }
  $('cancelCustomerEditBtn')?.addEventListener('click', clearForm);
  let previousAccountId = state.accountId;
  window.addEventListener('app:auth-changed', () => {
    if (state.accountId !== previousAccountId && $('customerForm')) {
      clearForm();
      $('customerSaveStatus').textContent = '';
    }
    previousAccountId = state.accountId;
  });
  form?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (saving) return;
    const local = fields();
    if (!local.name) { $('customerName').focus(); return alert('請輸入客戶名稱。'); }
    if ($('customerTaxId').value.trim() && local.taxId.length !== 8) return alert('統編需要 8 碼數字。');
    const duplicate = state.customers.find(row => row.id !== opened?.id && (row.name || '').trim().toLowerCase() === local.name.toLowerCase());
    if (duplicate) {
      if (opened || duplicate.active !== false) return alert(`客戶已存在：${local.name}`);
      if (!window.confirm(`客戶「${local.name}」已停用。確定重新啟用並套用這次填寫的資料嗎？`)) return;
      const values = Object.fromEntries(Object.entries(local).filter(([, value]) => value));
      return save({ ...duplicate, ...values, active: true }, duplicate._updatedAt, clearForm);
    }
    if (!opened) {
      newId ||= crypto.randomUUID();
      return save({ id: newId, ...local, active: true }, 0, clearForm);
    }
    const latest = state.customers.find(row => row.id === opened.id);
    if (!latest) return alert('目前列表已找不到這位客戶，請先搜尋客戶以核對最新資料。');
    const changed = Object.keys(local).filter(key => local[key] !== openedFields[key]);
    const conflicts = changed.filter(key => latest[key] !== opened[key] && String(latest[key] ?? '') !== local[key]);
    if (conflicts.length) {
      const detail = conflicts.map(key => `${labels[key]}：目前 ${latest[key] || '（空白）'}，您填 ${local[key] || '（空白）'}`).join('\n');
      if (!window.confirm(`其他人也修改了以下欄位：
${detail}

是否保留您填寫的值？`)) return;
    }
    if (!changed.length) { clearForm(); return; }
    const updates = Object.fromEntries(changed.map(key => [key, local[key]]));
    return save({ ...latest, ...updates }, latest._updatedAt, clearForm);
  });

  $('customerName')?.addEventListener('input', () => updateCustomerSmartHint(state));
  $('customerSearch')?.addEventListener('input', () => renderCustomers(state));

  $('customersTbody')?.addEventListener('click', (event) => {
    if (saving) return;
    const edit = event.target.closest('button[data-edit-customer]');
    const toggle = event.target.closest('button[data-toggle-customer]');
    const customer = state.customers.find(row => row.id === (edit?.dataset.editCustomer || toggle?.dataset.toggleCustomer));
    if (!customer) return;
    if (edit) {
      setEditing(customer);
      fillCustomerForm(customer);
      openedFields = fields();
      $('customerSaveStatus').textContent = '';
      $('customerName').focus();
      updateCustomerSmartHint(state);
    } else if (toggle) {
      void save({ ...customer, active: customer.active === false }, customer._updatedAt, renderAll);
    }
  });

  updateCustomerSmartHint(state);
}
