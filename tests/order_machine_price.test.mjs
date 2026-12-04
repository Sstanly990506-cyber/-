import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

test('changing a saved machine updates both unit and rate; unrelated edits preserve the agreed rate', async () => {
  const values = { orderId: 'o', orderUnitPrice: '880', sheetCount: '1000', sizeLength: '15', sizeWidth: '20', sizeUnit: 'tai-inch', glossType: 'PVA光' };
  const context = vm.createContext({document: {getElementById: id => ({value: values[id] || ''})}});
  const modules = new Map();
  function load(name) {
    if (!modules.has(name)) modules.set(name, new vm.SourceTextModule(fs.readFileSync(new URL('../js/' + name, import.meta.url), 'utf8'), { context }));
    return modules.get(name);
  }
  const form = load('order-form.js');
  await form.link(path => load(path.split('?')[0].slice(2)));
  await form.evaluate();
  const state = {orders: [{id: 'o', machineType: 'BIG', pricingMode: 'ream'}]};
  const read = machineType => form.namespace.buildOrderFromForm(state, {machineType, defaultStatus:'未完成'});
  assert.equal(read('BIG').unitPrice, 880);
  const changed = read('SMALL');
  assert.equal(changed.pricingMode, 'sheet');
  assert.equal(changed.unitPrice, 1);
});
