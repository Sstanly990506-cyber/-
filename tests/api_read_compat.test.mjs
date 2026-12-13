import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const source = await readFile(new URL('../js/api-read.js', import.meta.url), 'utf8');
const { readApiJson, writeApiJson } = await import('data:text/javascript,' + encodeURIComponent(source));

function withoutStaticAbort(t, names = ['any', 'timeout']) {
  // Model a browser that has AbortController but lacks newer static methods.
  const old = Object.fromEntries(names.map(n => [n, Object.getOwnPropertyDescriptor(AbortSignal, n)]));
  for (const n of names) Object.defineProperty(AbortSignal, n, { configurable: true, writable: true, value: undefined });
  t.after(() => { for (const n of names) Object.defineProperty(AbortSignal, n, old[n]); });
}

test('native transport preserves structured error metadata', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({ok:false, error:'conflict', conflict:true, duplicateOrderNumber:true}), {status:409}));
  await assert.rejects(readApiJson('/test','token'), e => e.httpStatus === 409 && e.conflict && e.duplicateOrderNumber);
});

test('fallback supports read and write without modern AbortSignal methods', async t => {
  withoutStaticAbort(t);
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    assert.equal(options.headers.Authorization, 'Bearer test');
    assert(options.signal instanceof AbortSignal);
    return new Response(JSON.stringify({ok:true}));
  });
  assert.deepEqual(await readApiJson('/test','test'), {ok:true});
  assert.deepEqual(await writeApiJson('/test','test',{}), {ok:true});
});

test('fallback forwards cancellation and timeout', async t => {
  withoutStaticAbort(t);
  t.mock.method(globalThis, 'fetch', async (_, {signal}) => new Promise((_, reject) => {
    if (signal.aborted) reject(signal.reason);
    else signal.addEventListener('abort', () => reject(signal.reason), {once:true});
  }));
  const external = new AbortController();
  const p = readApiJson('/test','test',{signal:external.signal});
  external.abort();
  await assert.rejects(p, e => e.name === 'AbortError');
  await assert.rejects(readApiJson('/test','test',{timeout:5}), e => e.name === 'TimeoutError');
  await assert.rejects(readApiJson('/test','test',{signal:external.signal}), e => e.name === 'AbortError');
});
