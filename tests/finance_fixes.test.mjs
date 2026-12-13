import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const context = vm.createContext({ Map, Number, String, Date });
const source = new vm.SourceTextModule(fs.readFileSync(new URL('../js/finance.js', import.meta.url), 'utf8') + '\nexport { invoiceBuyer, invoiceBuyerLookup };', { context });
const exports = ['bindLinePush', 'createBusyAction', 'daysSinceBusinessDate', 'businessDateText', 'formatBusinessTimestamp', 'saveRecordConfirmed', '$', 'COMPANY_INFO', 'money', 'downloadCsv', 'getTodayText', 'escapeHtml', 'getOrderReceivableKey', 'isRecordDirty', 'toTaiInch', 'buildMonthlyStatement', 'customerPicker', 'statementTableHtml', 'statementPrintHtml', 'readApiJson', 'writeApiJson', 'loadFinanceOverview'];
const imports = new vm.SyntheticModule(exports, function () {
  for (const name of exports) this.setExport(name, name === 'isRecordDirty' ? row => false : () => {});
}, { context });
const monetary = new vm.SourceTextModule(fs.readFileSync(new URL('../js/money.js', import.meta.url), 'utf8'), { context });
await source.link(specifier => specifier.startsWith('./money.js') ? monetary : imports);
await source.evaluate();
const { reportState, getReportBData, getInvoiceEligibleOrders } = source.namespace;
const orders = Array.from({ length: 603 }, (_, i) => ({ id: String(i), orderNumber: String(i), totalPrice: 100, actualCost: 40, status: '已完成', _updatedAt: 2 }));
const state = { orders: [orders[0]], customers: [], receivables: [], payables: [], audits: [], reportRange: { start: '', end: '' }, financeRecords: { orders, customers: [], receivables: [], payables: [], audits: [] } };

test('finance reports and invoice picker include records beyond the loaded order page', () => {
  assert.equal(getReportBData(state).length, 603);
  assert.equal(getInvoiceEligibleOrders(state).length, 603);
  assert.equal(state.orders.length, 1);
  assert.equal(getReportBData(state).reduce((total, row) => total + row.gross, 0), 603 * 60);
});

test('gross profit uses actual cost and leaves missing or invalid cost unknown', () => {
  const data = { ...state, financeRecords: null, orders: [
    { totalPrice: 100, actualCost: 15 }, { totalPrice: 100, actualCost: 0 },
    ...[undefined, null, '', -1, 'invalid', Infinity].map(actualCost => ({ totalPrice: 100, actualCost })),
  ] };
  const margins = getReportBData(data);
  assert.equal(margins[0].gross, 85);
  assert.equal(margins[1].gross, 100);
  for (const row of margins.slice(2)) { assert.equal(row.cost, null); assert.equal(row.gross, null); }
});

test('money totals and balances use decimal arithmetic across reports', () => {
  assert.equal(monetary.namespace.sumMoney([0.1, 0.2]), 0.3);
  assert.equal(monetary.namespace.subtractMoney(0.3, 0.1), 0.2);
  const data = { ...state, financeRecords: null, orders: [{ totalPrice: 0.3, actualCost: 0.1 }] };
  assert.equal(getReportBData(data)[0].gross, 0.2);
});

test('invoice selection agrees with completed and sent status labels', () => {
  const data = { ...state, financeRecords: null, orders: ['已完成', '已送出', '未完成', '進行中', '已取消'].map(status => ({ status })) };
  assert.deepEqual(Array.from(getInvoiceEligibleOrders(data), row => row.status), ['已完成', '已送出']);
});

test('a stale loaded order does not overwrite a newer complete report record', () => {
  const data = { ...state, orders: [{ ...orders[0], totalPrice: 1, _updatedAt: 1 }] };
  assert.equal(reportState(data).orders[0].totalPrice, 100);
});

test('a visible order deleted before the finance snapshot is omitted from finance', () => {
  const staleOrder = { id: 'deleted-order', _updatedAt: 5 };
  const data = { ...state, orders: [staleOrder], financeSnapshotCursor: 10 };
  assert.equal(reportState(data).orders.some(order => order.id === staleOrder.id), false);
});

test('deleting an account payable does not resurrect it from the report snapshot', () => {
  const data = { ...state, payables: [], financeRecords: { ...state.financeRecords, payables: [{ id: 'deleted', amount: 100 }] } };
  assert.equal(reportState(data).payables.length, 0);
});

const tripModule = new vm.SourceTextModule(fs.readFileSync(new URL('../js/trips/core.js', import.meta.url), 'utf8'), { context });
await tripModule.link(() => { throw new Error('unexpected trip dependency'); });
await tripModule.evaluate();

test('offline route preserves addresses and never invents travel metrics', () => {
  const factory = { id: 'factory', address: '新北市中和區立言街53號' };
  const stops = [{ id: 'pickup', type: 'pickup', address: '地址甲' }, { id: 'delivery', type: 'delivery', address: '地址乙' }];
  const result = tripModule.namespace.optimizeTrip(factory, stops);
  assert.equal(result.bestRoute.totalDistanceM, null);
  assert.equal(result.bestRoute.totalDurationSec, null);
  assert.deepEqual(Array.from(result.bestRoute.orderedStops, row => row.id), ['factory', 'delivery', 'pickup', 'factory']);
  assert.equal(new URL(result.googleMapsUrl).searchParams.get('origin'), factory.address);
  assert.throws(() => tripModule.namespace.optimizeTrip(factory, [{ ...stops[0], address: '-' }]), /地址/);
});

test('late sync cannot replace a changed-statement review warning or authorize an export', async () => {
  const sandbox = vm.createContext({ URLSearchParams });
  const elements = {};
  const select = id => elements[id] ??= {value:'fixture',replaceChildren() {}};
  let amount = 800;
  let downloads = 0;
  const overrides = {
    $:select, readApiJson:async () => ({items:[],customer:{}}),
    buildMonthlyStatement:() => ({customer:{name:'fixture'},rows:[{amount}],warnings:[],subtotal:amount}),
    downloadCsv:() => { downloads++; },
  };
  const stub = new vm.SyntheticModule(exports, function () {
    for (const name of exports) this.setExport(name,overrides[name] ?? (()=>{}));
  }, {context:sandbox});
  const module = new vm.SourceTextModule(fs.readFileSync(new URL('../js/finance.js', import.meta.url),'utf8')
    + '\nexport {renderMonthlyCustomerOptions, refreshMonthlyStatement};',{context:sandbox});
  const amounts = new vm.SourceTextModule(fs.readFileSync(new URL('../js/money.js', import.meta.url),'utf8'),{context:sandbox});
  await module.link(path=>path.startsWith('./money.js') ? amounts : stub);
  await module.evaluate();
  const {renderMonthlyCustomerOptions:render,refreshMonthlyStatement:refresh} = module.namespace;
  const account = {authToken:'fixture',financeUntil:Date.now()+60000,financeInvoiceRevision:1};
  render(account);
  await refresh(account,'preview');
  amount = 999;
  await refresh(account,'export');
  account.financeInvoiceRevision++;
  render(account);
  assert.match(select('monthlySummary').textContent,/核對最新預覽/);
  assert.equal(downloads,0);
  await refresh(account,'preview');
  account.financeInvoiceRevision++;
  render(account);
  assert.match(select('monthlySummary').textContent,/請重新預覽/);
});

test('financial buyer falls back only to upstream, not delivery destination', () => {
  const { invoiceBuyer, invoiceBuyerLookup } = source.namespace;
  const customers = [{id:'up',name:'上游甲'}, {id:'down',name:'下游乙'}, {id:'explicit',name:'指定丙'}];
  const base = { upstream:'上游甲', downstream:'下游乙', totalPrice:1200 };
  const rows = [base, {...base,billingCustomer:'指定丙',billingCustomerId:'explicit'},
    {...base,upstream:''}];
  assert.deepEqual(rows.map(invoiceBuyer), ['上游甲','指定丙','']);
  const lookup = invoiceBuyerLookup(customers);
  assert.equal(lookup(rows[0]).key, 'id:up');
  assert.equal(lookup(rows[1]).key, 'id:explicit');
  assert.equal(lookup(rows[2]).key, '');
  const data = {...state,financeRecords:null,orders:rows};
  assert.deepEqual(Array.from(getReportBData(data), row => row.customer), ['上游甲','指定丙','']);
});
