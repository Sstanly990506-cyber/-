import { $ } from './shared.js?v=20261203-code-improvements-4';
import { readApiJson } from './api-read.js?v=20261203-code-improvements-4';

export function createLogPages(entity, prefix, getFilters, draw) {
  let token, page = 1, lastKey = '', serial = 0, timer;
  const base = '/api/logs/' + entity;

  async function load(state, force = false) {
    const account = state.authToken;
    if (account !== token) { page = 1; lastKey = ''; token = account; draw(null); }
    const filters = getFilters();
    const revision = state.logRevisions?.[entity] || 0;
    const key = JSON.stringify([account, page, filters, revision]);
    if (!account || (!force && key === lastKey)) return;
    lastKey = key;
    const request = ++serial;
    const current = () => request === serial && state.authToken === account;
    const label = $(prefix + 'Page');
    label.textContent = '載入中…';
    $(prefix + 'Previous').disabled = $(prefix + 'Next').disabled = true;
    try {
      const data = await readApiJson(base + '?' + new URLSearchParams({ ...filters, page }), account);
      if (!current()) return;
      page = data.page;
      lastKey = JSON.stringify([account, page, filters, revision]);
      draw(data);
      label.textContent = '第 ' + page + ' / ' + data.pages + ' 頁，共 ' + data.total + ' 筆';
      $(prefix + 'Previous').disabled = page <= 1;
      $(prefix + 'Next').disabled = page >= data.pages;
    } catch (error) {
      if (!current()) return;
      lastKey = '';
      draw(null);
      label.textContent = '日誌載入失敗：' + error.message;
    }
  }

  return {
    load,
    bind(state, inputs) {
      const reset = () => {
        clearTimeout(timer);
        ++serial;
        page = 1;
        lastKey = '';
        timer = setTimeout(() => load(state), 180);
      };
      for (const id of inputs) {
        $(id)?.addEventListener('input', reset);
        $(id)?.addEventListener('change', reset);
      }
      $(prefix + 'Previous')?.addEventListener('click', () => { page--; return load(state); });
      $(prefix + 'Next')?.addEventListener('click', () => { page++; return load(state); });
      $(prefix + 'Retry')?.addEventListener('click', () => load(state, true));
    },
    reset(state) { page = 1; return load(state, true); },
    async exportRows(state) {
      const account = state.authToken;
      const params = new URLSearchParams({ ...getFilters(), export: '1' });
      const rows = [];
      let index = 1, result;
      do {
        params.set('page', index++);
        result = await readApiJson(base + '?' + params, account);
        if (state.authToken !== account) throw new Error('登入已變更，請重新匯出。');
        rows.push(...result.items);
        params.set('revision', result.revision);
      } while (index <= result.pages);
      return rows;
    },
  };
}
