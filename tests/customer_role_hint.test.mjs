import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

test('history suggests a role without overriding an employee selection', async () => {
  const elements = {
    customerSmartHint: { textContent: '' },
    customerName: { value: '甲公司' },
    customerForm: { dataset: {} },
    customerRole: { value: '下游' },
  };
  const context = vm.createContext({ document: { getElementById: id => elements[id] } });
  const source = fs.readFileSync(new URL('../js/customers.js', import.meta.url), 'utf8')
    .replace('function updateCustomerSmartHint(state)', 'export function updateCustomerSmartHint(state)');
  const customer = new vm.SourceTextModule(source, { context });
  const shared = new vm.SourceTextModule(fs.readFileSync(new URL('../js/shared.js', import.meta.url), 'utf8'), { context });
  await customer.link(() => shared);
  await customer.evaluate();
  customer.namespace.updateCustomerSmartHint({ customers: [], orders: [{ upstream: '甲公司' }], settings: {} });
  assert.equal(elements.customerRole.value, '下游');
  assert.match(elements.customerSmartHint.textContent, /目前載入的工單.*上游.*請確認/);
});
