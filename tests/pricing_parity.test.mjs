import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const fixtures = JSON.parse(fs.readFileSync(new URL('./fixtures/pricing_parity.json',import.meta.url),'utf8'));
const context = vm.createContext({});
const money = new vm.SourceTextModule(fs.readFileSync(new URL('../js/money.js',import.meta.url),'utf8'),{context});
const pricing = new vm.SourceTextModule(fs.readFileSync(new URL('../js/pricing.js',import.meta.url),'utf8'),{context});
await pricing.link(specifier => {
  assert.ok(specifier.startsWith('./money.js'));
  return money;
});
await pricing.evaluate();
const {calculateOrderQuote} = pricing.namespace;
for (const fixture of fixtures) {
  test('shared quote: ' + fixture.name, () => {
    const state = {settings:{moduleInternals:{orders:{pricingRules:fixture.rules || {}}}},priceRules:fixture.priceRules || []};
    const quote = calculateOrderQuote(state,fixture.order);
    if (fixture.expected === null) assert.equal(quote,null);
    else {
      assert.ok(quote);
      const selected = Object.fromEntries(Object.keys(fixture.expected).map(key => [key,quote[key]]));
      assert.deepEqual(selected,fixture.expected);
    }
  });
}
