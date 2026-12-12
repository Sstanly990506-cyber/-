import { readApiJson } from './api-read.js?v=20261203-code-improvements-4';

const exactLookups = new WeakMap();
export function readCustomerDirectory(state, query = '', options = {}) {
  if (!options.exactName) return loadCustomerDirectory(state, query, options);
  const token = state.authToken;
  const revision = state.customerRevision;
  const previous = exactLookups.get(state);
  if (previous && previous.token === token && previous.revision === revision &&
      previous.query === query && previous.limit === options.limit) return previous.promise;
  const promise = loadCustomerDirectory(state, query, options).finally(() => {
    if (exactLookups.get(state)?.promise === promise) exactLookups.delete(state);
  });
  exactLookups.set(state, {token, revision, query, limit:options.limit, promise});
  return promise;
}

async function loadCustomerDirectory(state, query, { limit, exactName }) {
  const token = state.authToken;
  const customers = new Map();
  let cursor;
  for (let page = 1; ; page++) {
    const after = cursor ? `&afterTick=${encodeURIComponent(cursor[0])}&afterId=${encodeURIComponent(cursor[1])}` : '';
    const path = `/api/data/customers?page=${page}&pageSize=${limit || 500}&q=${encodeURIComponent(query)}${after}${exactName ? '&exactName=1' : ''}`;
    const data = await readApiJson(path, token);
    if (token !== state.authToken) throw new Error('客戶查詢已中止，請重新查詢。');
    for (const row of data.items) customers.set(row.id, row);
    cursor = data.nextCursor;
    if (limit || ('nextCursor' in data ? !cursor : page >= (data.pages || 1))) return [...customers.values()];
  }
}

export function readCompanySuggestions(state, query, role, cursor, signal) {
  const params = new URLSearchParams({ pageSize: 40, q: query, customerRole: role });
  if (cursor) {
    params.set('afterTick', cursor[0]);
    params.set('afterId', cursor[1]);
  }
  return readApiJson(`/api/data/customers?${params}`, state.authToken, { signal });
}

// One shared first page per signed-in session and customer revision. Never
// cache rejected reads, or let a previous session populate a new picker.
const firstPages = new WeakMap();
function choices(state, query, cursor) {
  const token = state.authToken;
  const revision = state.customerRevision;
  const first = !query && !cursor;
  const cached = firstPages.get(state);
  if (first && cached?.token === token && cached.revision === revision) return cached.promise;
  const params = new URLSearchParams({ pageSize: 100, q: query });
  if (cursor) {
    params.set('afterTick', cursor[0]);
    params.set('afterId', cursor[1]);
  }
  const promise = readApiJson('/api/data/customers?' + params, token).then(data => ({
    items: data.items.map(({id, name, active, taxId}) => ({id, name, active, taxId})),
    next: data.nextCursor,
  }));
  if (first) {
    firstPages.set(state, {token, revision, promise});
    promise.catch(() => { if (firstPages.get(state)?.promise === promise) firstPages.delete(state); });
  }
  return promise;
}

const pickers = new WeakMap();
export function customerPicker(select, state, {lazy = false, activeOnly = false} = {}) {
  if (!select) return;
  let picker = pickers.get(select);
  if (!state) {
    picker?.reset();
    return;
  }
  if (!picker) {
    const input = document.createElement('input');
    input.type = 'search';
    input.placeholder = '搜尋公司名稱或統編';
    input.setAttribute('aria-label', input.placeholder);
    const more = document.createElement('button');
    more.type = 'button';
    more.className = 'btn';
    more.hidden = true;
    select.before(input);
    select.after(more);
    let timer, sequence = 0, next, loaded = false;
    async function load(append = false) {
      if (picker.token !== state.authToken || !select.isConnected) return;
      const current = ++sequence;
      const token = state.authToken;
      const query = input.value.trim();
      if (!append) next = null;
      more.disabled = true;
      more.hidden = false;
      more.textContent = '載入中…';
      try {
        const data = await choices(state, query, next);
        if (current !== sequence || token !== state.authToken || !select.isConnected) return;
        const selected = select.value;
        const option = select.selectedOptions[0];
        if (!append) select.replaceChildren(new Option('請選擇客戶', ''));
        const ids = new Set(Array.from(select.options, item => item.value));
        for (const row of data.items) {
          if (!row.name || ids.has(row.id) || (activeOnly && row.active === false)) continue;
          select.add(new Option(row.name + (activeOnly && row.taxId ? '｜' + row.taxId : ''), row.id));
          ids.add(row.id);
        }
        if (selected && !ids.has(selected) && option && (query || data.next || activeOnly)) select.add(option);
        select.value = selected;
        if (selected && select.value !== selected) select.dispatchEvent(new Event('change'));
        next = data.next;
        loaded = true;
        more.hidden = !next;
        more.textContent = '載入更多客戶';
      } catch {
        if (current === sequence && token === state.authToken) more.textContent = '重新載入客戶';
      } finally {
        if (current === sequence) more.disabled = false;
      }
    }
    input.oninput = () => {
      sequence++;
      more.hidden = true;
      clearTimeout(timer);
      timer = setTimeout(() => load(), 220);
    };
    input.onfocus = select.onfocus = () => { if (!loaded && !more.disabled) load(); };
    more.onclick = () => load(!!next);
    picker = {
      input, more,
      reset() {
        this.token = null;
        clearTimeout(timer);
        sequence++;
        input.value = '';
        loaded = false;
        more.hidden = true;
        more.disabled = false;
        select.replaceChildren(new Option('請選擇客戶', ''));
      },
      load,
    };
    pickers.set(select, picker);
  }
  picker.input.disabled = select.disabled;
  picker.more.disabled = select.disabled || (picker.more.textContent === '載入中…' && !picker.more.hidden);
  if (picker.token !== state.authToken || picker.revision !== state.customerRevision) {
    if (picker.token !== undefined && picker.token !== state.authToken) picker.reset();
    picker.token = state.authToken;
    picker.revision = state.customerRevision;
    if (!lazy && state.authToken) picker.load();
  }
  return picker;
}
