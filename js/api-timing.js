// Empirical nearest-rank percentiles; no raw URLs, IDs or payloads are retained.
export function summarizeDurations(values) {
  const sorted = values.filter(value => Number.isFinite(value) && value >= 0).sort((a, b) => a - b);
  if (!sorted.length) return null;
  const rank = p => Math.round(sorted[Math.ceil(p * sorted.length) - 1]);
  return { count: sorted.length, p50: rank(0.5), p95: rank(0.95), p99: rank(0.99) };
}

export function createApiTimingCollector(origin, limit = 200) {
  const samples = [];
  const groups = { users:'帳號', dashboard:'首頁', session:'登入裝置', data:'資料讀寫',
    orders:'工單', finance:'財務', changes:'同步', line:'LINE 管理', inventory:'庫存', trips:'車趟' };
  let since = Infinity;
  function reset(start = Infinity) { since = start; samples.length = 0; }
  function record(entry) {
    if (!Number.isFinite(entry.startTime) || entry.startTime < since ||
        !Number.isFinite(entry.duration) || entry.duration < 0) return;
    let url;
    try { url = new URL(entry.name); } catch { return; }
    if (url.origin !== origin || !url.pathname.startsWith('/api/')) return;
    // Streaming requests measure stream lifetime, not ordinary API latency.
    if (url.pathname === '/api/live') return;
    const [, , group, entity] = url.pathname.split('/');
    const name = group === 'data' && ['orders','customers','inventory'].includes(entity)
      ? ({orders:'工單', customers:'客戶', inventory:'庫存'})[entity]
      : Object.hasOwn(groups,group) ? groups[group] : '其他';
    const server = entry.serverTiming?.find(metric => metric.name === 'app')?.duration;
    samples.push({name, ms:entry.duration, server});
    if (samples.length > limit) samples.shift();
  }
  function snapshot() { return samples.map(row => ({...row})); }
  return { reset, record, snapshot };
}

export function formatTimingSummary(samples) {
  const overall = summarizeDurations(samples.map(row => row.ms));
  if (!overall) return ['目前沒有可量測的 API 請求。'];
  const format = (label, s) => `${label}（${s.count} 筆）：P50 ${s.p50} ms / P95 ${s.p95} ms / P99 ${s.p99} ms`;
  const groups = new Map();
  for (const {name, ms} of samples) {
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(ms);
  }
  const server = summarizeDurations(samples.map(row => row.server));
  return [format('瀏覽器 API 耗時', overall),
    ...(server ? [format('伺服器處理耗時（有 Server-Timing）', server)] : []),
    ...[...groups].sort(([a],[b]) => a.localeCompare(b, 'zh-TW')).map(([name, values]) => format(name, summarizeDurations(values))),
    '最近 200 筆上限；小樣本百分位僅供參考，不代表正式環境 SLA。'];
}
