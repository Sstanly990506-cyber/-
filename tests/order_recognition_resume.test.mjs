import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

test('recognition work can resume after network failures and is scoped to the account', async () => {
  const values = new Map();
  const storage = { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
  const context = vm.createContext({ sessionStorage: storage, Date, String, JSON, Error, DOMException, encodeURIComponent, window: { setTimeout: callback => callback() } });
  let fail = true;
  const api = new vm.SyntheticModule(['requestApiJson'], function () {
    this.setExport('requestApiJson', async url => {
      if (url === '/api/orders/recognize') return { pending: true, recognitionId: 'resp_test' };
      if (fail) throw new TypeError('network error');
      return { order: { itemName: '測試品名' } };
    });
  }, { context });
  const source = fs.readFileSync(new URL('../js/orders-ai-request.js', import.meta.url), 'utf8');
  const module = new vm.SourceTextModule(source, { context });
  await module.link(() => api);
  await module.evaluate();
  const state = { authToken: 'token', accountId: 'a', glossOptions: [] };
  await assert.rejects(module.namespace.requestOrderRecognition(state, 'image'), /繼續辨識/);
  const job = module.namespace.getPendingRecognition(state);
  assert.equal(job.recognitionId, 'resp_test');
  assert.equal(module.namespace.getPendingRecognition({ accountId: 'b' }), null);
  fail = false;
  const result = await module.namespace.requestOrderRecognition(state, null, () => {}, {aborted:false}, '', { pending: true, recognitionId: job.recognitionId });
  assert.equal(result.itemName, '測試品名');
  await assert.rejects(module.namespace.requestOrderRecognition(state, 'image', () => {}, {aborted:true}), {name:'AbortError'});
  assert.ok(module.namespace.getPendingRecognition(state));
  module.namespace.clearRecognition(state, job.recognitionId);
  assert.equal(module.namespace.getPendingRecognition(state), null);
});
