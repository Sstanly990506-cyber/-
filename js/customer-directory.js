import { readApiJson } from './api-read.js?v=20261203-code-improvements-4';

export async function readCustomerDirectory(state, query = '', { limit } = {}) {
  const token = state.authToken;
  const customers = new Map();
  let cursor;
  for (let page = 1; ; page++) {
    const after = cursor ? `&afterTick=${encodeURIComponent(cursor[0])}&afterId=${encodeURIComponent(cursor[1])}` : '';
    const path = `/api/data/customers?page=${page}&pageSize=${limit || 500}&q=${encodeURIComponent(query)}${after}`;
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
