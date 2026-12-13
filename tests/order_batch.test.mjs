import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const context = vm.createContext({});
const modules = new Map();
function load(name) {
  if (!modules.has(name)) modules.set(name, new vm.SourceTextModule(
    fs.readFileSync(new URL('../js/' + name, import.meta.url), 'utf8'), { context }));
  return modules.get(name);
}
const batch = load('order-batch.js');
await batch.link(() => {});
await batch.evaluate();
const rows = ['A','B','C'].map(id => ({id,orderNumber:id}));

test('batch results distinguish committed, conflicted, unknown and unsent orders', () => {
  const report = batch.namespace.batchProgress;
  assert.match(report(rows,1,{conflict:true,message:'changed'}),/1 \/ 3.*A.*版本衝突.*B.*尚未送出.*C/);
  assert.match(report(rows,0,{message:'timeout'}), /結果未確認.*A.*尚未送出.*B、C/);
  assert.match(report(rows,3),/3 \/ 3.*A、B、C/);
});

test('only confirmed saved selections can print', () => {
  const check = batch.namespace.confirmPrintSelection;
  assert.equal(check(rows,id=>id==='B',assert.fail,()=>{}),false);
  assert.equal(check(rows,()=>false,()=>false,assert.fail),false);
  assert.equal(check(rows,()=>false,text=>text.includes('A、B、C'),assert.fail),true);
});

test('printed orders use separate pages and escape customer text', async () => {
  const print = load('orders-export.js');
  await print.link(path => load(path.split('?')[0].slice(2)));
  await print.evaluate();
  let html = '';
  print.namespace.openOrderExportWindow([{orderNumber:'A',billingCustomer:'<b>fixture</b>'},rows[1]],
    {document:{write: value=>{html=value;},close(){}}});
  assert.ok(html.includes('&lt;b&gt;fixture&lt;/b&gt;'));
  assert.equal(html.split('break-after:page').length,2);
  assert.ok(html.indexOf('<td>A</td>') < html.indexOf('<td>B</td>'));
});
