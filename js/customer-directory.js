export async function readCustomerDirectory(state, query = '', { limit } = {}) {
  const token = state.authToken;
  const customers = new Map();
  let cursor;
  for (let page = 1; ; page++) {
    const after = cursor ? `&afterTick=${encodeURIComponent(cursor[0])}&afterId=${encodeURIComponent(cursor[1])}` : '';
    const response = await fetch(`/api/data/customers?page=${page}&pageSize=${limit || 500}&q=${encodeURIComponent(query)}${after}`, {
      headers: { Authorization: `Bearer ${token}` }, cache: 'no-store',
    });
    if (!response.ok) throw new Error(`讀取客戶主檔失敗（HTTP ${response.status}）`);
    const data = await response.json();
    if (token !== state.authToken || !data.ok) throw new Error('客戶查詢已中止，請重新查詢。');
    for (const row of data.items) customers.set(row.id, row);
    cursor = data.nextCursor;
    if (limit || ('nextCursor' in data ? !cursor : page >= (data.pages || 1))) return [...customers.values()];
  }
}
