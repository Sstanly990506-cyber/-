import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import fs from 'node:fs';

const module = new vm.SourceTextModule(fs.readFileSync(new URL('../js/api-timing.js', import.meta.url), 'utf8'), { context: vm.createContext({ URL }) });
await module.link(() => { throw new Error('Unexpected import'); });
await module.evaluate();
const { summarizeDurations, createApiTimingCollector, formatTimingSummary } = module.namespace;

test('nearest-rank percentiles, invalid data, empty and single samples', () => {
  const values = Array.from({length:100}, (_, i) => 100-i);
  assert.deepEqual({...summarizeDurations(values)}, {count:100,p50:50,p95:95,p99:99});
  assert.equal(values[0], 100);
  assert.equal(summarizeDurations([NaN, -1, undefined]), null);
  assert.deepEqual({...summarizeDurations([1.7])}, {count:1,p50:2,p95:2,p99:2});
});

test('bounded samples exclude previous sessions, cross-origin and SSE without retaining URLs', () => {
  const collector = createApiTimingCollector('https://example.test', 2);
  const entry = (name, startTime, duration = 10) => ({name,startTime,duration,serverTiming:[{name:'app',duration:2}]});
  collector.record(entry('https://example.test/api/orders', 1));
  collector.reset(20);
  collector.record(entry('https://example.test/api/orders', 19));
  collector.record(entry('https://else.test/api/orders', 21));
  collector.record(entry('https://example.test/api/live', 21, 40000));
  collector.record(entry('https://example.test/js/main.js', 21));
  collector.record(entry('invalid url', 21));
  assert.equal(collector.snapshot().length, 0);
  collector.record(entry('https://example.test/api/data/orders/private-id?q=secret', 21, 20));
  collector.record(entry('https://example.test/api/finance/data', 22, 30));
  collector.record(entry('https://example.test/api/data/orders/another-id', 23, 40));
  const rows = collector.snapshot();
  assert.equal(rows.length, 2);
  assert.equal(rows[0].name, '財務');
  assert.equal(rows[1].ms, 40);
  assert.doesNotMatch(JSON.stringify(rows), /https|secret|private-id|another-id/);
  rows[0].ms = 1000;
  assert.equal(collector.snapshot()[0].ms, 30);
  collector.reset(50);
  collector.record(entry('https://example.test/api/orders', 49));
  assert.equal(collector.snapshot().length, 0);
});

test('report separates browser and available server samples and groups', () => {
  const lines = formatTimingSummary([{name:'工單',ms:100,server:20},{name:'同步',ms:300}]).join('\n');
  assert.match(lines, /瀏覽器 API 耗時（2 筆）：P50 100 ms \/ P95 300 ms \/ P99 300 ms/);
  assert.match(lines, /伺服器處理耗時（有 Server-Timing）（1 筆）：P50 20 ms/);
  assert.match(lines, /同步（1 筆）/);
  assert.match(formatTimingSummary([]).join('\n'), /沒有可量測/);
});
