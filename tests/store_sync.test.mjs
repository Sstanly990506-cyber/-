import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import test from 'node:test';

async function harness(fetch, events = [], hooks = {}) {
  const context = vm.createContext({
    fetch, console, setTimeout: hooks.setTimeout || setTimeout, clearTimeout: hooks.clearTimeout || clearTimeout, AbortController, AbortSignal: hooks.abortSignal || AbortSignal, URLSearchParams, setInterval: hooks.setInterval || setInterval,
    queueMicrotask: () => {},
    document: hooks.document || { getElementById: () => null },
    window: { dispatchEvent: event => events.push(event.type), alert: hooks.alert },
    Event: class { constructor(type) { this.type = type; } },
    localStorage: hooks.localStorage || { getItem: () => '{invalid', setItem: () => {} },
  });
  const shared = new vm.SyntheticModule(['formatTs', 'getTodayText', 'getDefaultSettings', 'mergeSettings'], function () {
    this.setExport('formatTs', () => 'now');
    this.setExport('getTodayText', () => '2026-10-03');
    this.setExport('getDefaultSettings', () => ({}));
    this.setExport('mergeSettings', (value) => value);
  }, { context });
  const module = new vm.SourceTextModule(await readFile(new URL('../js/store.js', import.meta.url), 'utf8'), { context });
  const api = new vm.SourceTextModule(await readFile(new URL('../js/api-read.js', import.meta.url), 'utf8'), { context });
  await module.link(specifier => specifier.startsWith('./api-read.js') ? api : shared);
  await module.evaluate();
  const store = module.namespace;
  store.configureStore({ refreshFn: hooks.refreshFn || (() => {}), syncUiFn: hooks.syncUiFn || (() => {}), dashboardRefreshFn: hooks.dashboardRefreshFn });
  store.setAuthToken('first-account');
  store.state.allowedViews = ['customersView'];
  store.hydrateBootstrap({ initialPages: { customers: { items: [{ id: 'c1', name: 'original' }] } } });
  return store;
}

const response = (data = {}) => ({ ok: true, json: async () => data });

test('audit CSV preserves quoted commas, newlines and escaped quotes', async () => {
  const context = vm.createContext({});
  const shared = new vm.SyntheticModule(['$', 'downloadCsv', 'escapeHtml', 'businessDateText', 'formatBusinessTimestamp'], function () {
    for (const name of ['$', 'downloadCsv', 'escapeHtml', 'businessDateText', 'formatBusinessTimestamp']) this.setExport(name, () => {});
  }, { context });
  const module = new vm.SourceTextModule(await readFile(new URL('../js/audit.js', import.meta.url), 'utf8'), { context });
  const deps = new Map(await Promise.all(['api-read', 'busy-action', 'log-pages'].map(async name => [
    name, new vm.SourceTextModule(await readFile(new URL('../js/' + name + '.js', import.meta.url), 'utf8'), { context }),
  ])));
  await module.link(path => deps.get(path.slice(2).split('.js')[0]) || shared);
  await module.evaluate();
  const rows = module.namespace.parseAuditCsv('\uFEFF"a","b"\r\n"WO1","note, line\nnext ""quote"""\r\n');
  assert.equal(rows.length, 2);
  assert.equal(rows[1][1], 'note, line\nnext "quote"');
  assert.throws(() => module.namespace.parseAuditCsv('"unfinished'), /CSV/);
});

test('read-only trip data is not written back by client normalization', async () => {
  let count = 0;
  const store = await harness(async () => { count += 1; return response(); });
  store.state.userRole = 'driver';
  store.state.allowedViews = ['tripsView'];
  store.state.orders = [{ id: 'o1', status: '已完成' }];
  await store.saveState();
  assert.equal(count, 0);
});

test('consecutive edits during a write are sent in order', async () => {
  let release;
  const calls = [];
  const store = await harness(async (url, options) => {
    calls.push(JSON.parse(options.body));
    if (calls.length === 1) await new Promise((resolve) => { release = resolve; });
    return response();
  });
  store.state.customers[0].name = 'first edit';
  const first = store.saveState();
  while (!release) await new Promise((resolve) => setImmediate(resolve));
  store.state.customers[0].name = 'second edit';
  const second = store.saveState();
  release();
  await Promise.all([first, second]);
  assert.deepEqual(calls.map((row) => row.name), ['first edit', 'second edit']);
  await store.saveState();
  assert.equal(calls.length, 2);
});

test('remote changes cannot overwrite an unsaved local edit', async () => {
  const store = await harness(async () => response({ cursor: 1, changes: [{ entity: 'customers', id: 'c1', data: { name: 'remote' }, updatedAt: 1 }] }));
  store.state.customers[0].name = 'local edit';
  await store.pullServerState();
  assert.equal(store.state.customers[0].name, 'local edit');
});

test('background sync applies another record while a write is still pending', async () => {
  let release;
  const store = await harness(async (url, options) => {
    if (options.method === 'PUT') {
      await new Promise(resolve => { release = resolve; });
      return response({ updatedAt: 21 });
    }
    if (url.startsWith('/api/changes')) return response({ cursor: 20, changes: [
      { entity: 'customers', id: 'c1', data: { name: 'server edit' }, updatedAt: 19 },
      { entity: 'customers', id: 'c2', data: { name: 'new customer' }, updatedAt: 20 },
    ] });
    return response();
  });
  store.state.customers[0].name = 'pending local edit';
  const saving = store.saveState();
  while (!release) await new Promise(resolve => setImmediate(resolve));
  try {
    await store.pullServerState();
    assert.equal(store.state.customers.find(row => row.id === 'c1').name, 'pending local edit');
    assert.equal(store.state.customers.find(row => row.id === 'c2').name, 'new customer');
  } finally {
    release();
    await saving;
  }
});

test('customer tax IDs are normalized at login and during incremental updates', async () => {
  let writes = 0;
  const store = await harness(async (url, options) => {
    if (options.method === 'PUT') writes++;
    return response({ cursor: 20, changes: [
      { entity: 'customers', id: 'c1', data: { taxId: 12345678 }, updatedAt: 20 },
    ] });
  });
  assert.equal(store.state.customers[0].taxId, '');
  await store.pullServerState();
  assert.equal(store.state.customers[0].taxId, '12345678');
  await store.saveState();
  assert.equal(writes, 0);
});

test('switching accounts discards an old in-flight page response', async () => {
  let release;
  const store = await harness(async () => {
    await new Promise((resolve) => { release = resolve; });
    return response({ items: [{ id: 'old', name: 'private old account' }] });
  });
  const pending = store.loadEntityPage('customers');
  while (!release) await new Promise((resolve) => setImmediate(resolve));
  store.setAuthToken('second-account');
  release();
  await pending;
  assert.equal(store.state.customers.length, 0);
});

test('invalid saved UI JSON does not block initialization', async () => {
  const store = await harness(async () => response());
  assert.doesNotThrow(() => store.initializeStore());
});

test('finance unlock defers details, which load without resetting the current order page', async () => {
  const records = { orders: [{ id: 'o1' }, { id: 'o2' }], customers: [], receivables: [{ id: 'r1', amount: 20 }], payables: [], audits: [] };
  const store = await harness(async () => response({ records }));
  store.state.orders = [{ id: 'visible-order' }];
  store.state.userRole = 'finance';
  store.state.allowedViews = ['financeView'];
  await store.unlockFinanceSession('unlocked-account', Math.floor(Date.now() / 1000) + 900);
  assert.equal(store.state.financeRecords, null);
  await store.loadFinanceData();
  assert.equal(store.state.orders[0].id, 'visible-order');
  assert.equal(store.state.financeRecords.orders.length, 2);
  assert.equal(store.state.receivables.length, 1);
});

test('finance data from an old account is discarded after switching accounts', async () => {
  let release;
  const store = await harness(async url => {
    if (url !== '/api/finance/data') return response({});
    await new Promise(resolve => { release = resolve; });
    return response({ records: { orders: [{ id: 'private' }], receivables: [{ id: 'private-receivable' }], payables: [] } });
  });
  await store.unlockFinanceSession('unlocked', Math.floor(Date.now() / 1000) + 900);
  const pending = store.loadFinanceData();
  while (!release) await new Promise(resolve => setImmediate(resolve));
  store.setAuthToken('second-account');
  release(); await pending;
  assert.equal(store.state.financeRecords, null);
  assert.equal(store.state.receivables.length, 0);
});

test('changes received while finance details load are applied once over the snapshot', async () => {
  let release;
  const events = [
    { entity: 'orders', id: 'already-deleted', data: { orderNumber: 'OLD' }, updatedAt: 17 },
    { entity: 'receivables', id: 'already-deleted', data: { amount: 100 }, updatedAt: 18 },
    { entity: 'receivables', id: 'updated', data: { amount: 25 }, updatedAt: 30 },
    { entity: 'receivables', id: 'removed', deleted: true, updatedAt: 40 },
    { entity: 'orders', id: 'new-order', data: { orderNumber: 'NEW' }, updatedAt: 41 },
  ];
  const store = await harness(async url => {
    if (url === '/api/finance/data') {
      await new Promise(resolve => { release = resolve; });
      return response({ cursor: 20, records: { orders: [], customers: [], audits: [], payables: [],
        receivables: [{ id: 'updated', amount: 4, _updatedAt: 19 }, { id: 'removed', amount: 2, _updatedAt: 20 }] } });
    }
    if (url.startsWith('/api/changes')) return response({ changes: events, cursor: 41 });
    return response({ summary: {} });
  });
  await store.unlockFinanceSession('finance-account', Math.floor(Date.now() / 1000) + 900);
  const load = store.loadFinanceData();
  assert.equal(store.loadFinanceData(), load);
  while (!release) await new Promise(resolve => setImmediate(resolve));
  await store.pullServerState();
  release();
  await load;
  assert.deepEqual(Array.from(store.state.receivables, row => [row.id, row.amount]), [['updated', 25]]);
  assert.deepEqual(Array.from(store.state.financeRecords.orders, row => row.orderNumber), ['NEW']);
});

test('a finance snapshot does not reintroduce deletions when older changes arrive afterwards', async () => {
  const store = await harness(async url => {
    if (url === '/api/finance/data') return response({ cursor: 50, records: { orders: [], customers: [], audits: [], receivables: [], payables: [] } });
    if (url.startsWith('/api/changes')) return response({ cursor: 41, changes: [
      { entity: 'orders', id: 'deleted-order', data: { orderNumber: 'OLD' }, updatedAt: 40 },
      { entity: 'payables', id: 'deleted-payable', data: { amount: 75 }, updatedAt: 41 },
    ] });
    return response({ summary: {} });
  });
  await store.unlockFinanceSession('finance-account', Math.floor(Date.now() / 1000) + 900);
  await store.loadFinanceData();
  await store.pullServerState();
  assert.equal(store.state.payables.length, 0);
  assert.equal(store.state.financeRecords.orders.length, 0);
});

test('expired finance data is removed without contacting the server', async () => {
  let calls = 0;
  const store = await harness(async () => { calls++; return response(); });
  store.state.financeUntil = Date.now() - 1;
  store.state.financeRecords = { orders: [{ id: 'private' }] };
  store.state.receivables = [{ id: 'private-r' }];
  await store.loadFinanceData();
  assert.equal(calls, 0);
  assert.equal(store.state.financeRecords, null);
  assert.equal(store.state.receivables.length, 0);
});

test('an old unauthorized response cannot log out the new account', async () => {
  let release;
  const events = [];
  const store = await harness(async () => {
    await new Promise(resolve => { release = resolve; });
    return { ok: false, status: 401, json: async () => ({ error: 'old expired session' }) };
  }, events);
  const pending = store.loadEntityPage('customers');
  const rejected = assert.rejects(pending, /old expired session/);
  while (!release) await new Promise(resolve => setImmediate(resolve));
  store.setAuthToken('second-account'); events.length = 0;
  release(); await rejected;
  assert.equal(events.includes('app:session-expired'), false);
  assert.equal(store.state.authToken, 'second-account');
});

test('a pending finance unlock cannot replace an account switched during a save', async () => {
  let release;
  const store = await harness(async () => {
    await new Promise(resolve => { release = resolve; });
    return response();
  });
  store.state.customers[0].name = 'pending edit';
  const save = store.saveState();
  while (!release) await new Promise(resolve => setImmediate(resolve));
  const unlock = store.unlockFinanceSession('old-unlocked-account', Math.floor(Date.now() / 1000) + 900);
  const rejected = assert.rejects(unlock, /登入已變更/);
  store.setAuthToken('second-account');
  release(); await Promise.all([save, rejected]);
  assert.equal(store.state.authToken, 'second-account');
  assert.equal(store.state.financeUntil, 0);
});

test('successful saves advance the version without discarding edits made in flight', async () => {
  let release;
  const calls = [];
  const store = await harness(async (url, options) => {
    if (url === '/api/dashboard') return response({summary:{pendingOrders:51}});
    const body = JSON.parse(options.body); calls.push(body);
    if (calls.length === 1) await new Promise(resolve => { release = resolve; });
    return response({updatedAt:100 + calls.length});
  });
  store.state.customers[0].name = 'first';
  const first = store.saveState();
  while (!release) await new Promise(resolve => setImmediate(resolve));
  store.state.customers[0].name = 'second';
  const second = store.saveState();
  release(); await Promise.all([first,second]);
  assert.equal(calls[0]._expectedVersion,0);
  assert.equal(calls[1]._expectedVersion,101);
  assert.equal(store.state.customers[0]._updatedAt,102);
  await store.saveState();
  assert.equal(calls.length,2);
});

test('a conflict preserves the draft and retries with the original version', async () => {
  const calls = [];
  const store = await harness(async (url, options) => {
    calls.push(JSON.parse(options.body));
    return {ok:false,status:409,json:async()=>({error:'conflict',conflict:true})};
  });
  store.state.customers[0].name = 'draft';
  await store.saveState(); await store.saveState();
  assert.equal(store.state.customers[0].name,'draft');
  assert.equal(calls.length,2);
  assert.equal(calls[1]._expectedVersion,calls[0]._expectedVersion);
});

test('changing a list page leaves the complete dashboard summary unchanged', async () => {
  const store = await harness(async () => response({items:[],page:2,pages:2,total:150}));
  store.state.dashboardSummary = {pendingOrders:51};
  await store.loadEntityPage('customers',2);
  assert.equal(store.state.dashboardSummary.pendingOrders,51);
});

test('a late incremental response cannot roll back a completed local save', async () => {
  let releasePull;
  const writes=[];
  const store=await harness(async (url,options) => {
    if(url.startsWith('/api/changes')) {
      await new Promise(resolve => { releasePull=resolve; });
      return response({cursor:100,changes:[{entity:'customers',id:'c1',data:{id:'c1',name:'original',taxId:''},updatedAt:100}]});
    }
    if(url==='/api/dashboard') return response({summary:{}});
    writes.push(JSON.parse(options.body));return response({updatedAt:101});
  });
  store.hydrateBootstrap({syncTick:100,initialPages:{customers:{items:[{id:'c1',name:'original',taxId:'',_updatedAt:100}]}}});
  const pull=store.pullServerState();while(!releasePull) await new Promise(resolve=>setImmediate(resolve));
  store.state.customers[0].name='saved edit';await store.saveState();
  releasePull();await pull;
  assert.equal(store.state.customers[0].name,'saved edit');
  assert.equal(store.state.customers[0]._updatedAt,101);
});

test('normalizing during a pending write does not trigger an extra write or leave an obsolete version', async () => {
  let release;
  const writes=[];
  const store=await harness(async(url,options)=>{
    if(url==='/api/dashboard')return response({summary:{}});
    writes.push(JSON.parse(options.body));
    if(writes.length===1)await new Promise(resolve=>{release=resolve;});
    return response({updatedAt:100+writes.length});
  });
  store.state.customers[0].name='edit';const first=store.saveState();
  while(!release)await new Promise(resolve=>setImmediate(resolve));
  const second=store.saveState();release();await Promise.all([first,second]);
  assert.equal(writes.length,1);assert.equal(store.state.customers[0]._updatedAt,101);
});

test('repeated identical conflicts alert once, preserve the draft, and never show saved', async () => {
  const alerts=[],ui=[];
  const store=await harness(async(url)=>{
    if(url.startsWith('/api/changes'))return response({cursor:200,changes:[]});
    if(url==='/api/dashboard')return response({summary:{}});
    return {ok:false,status:409,json:async()=>({error:'資料已由其他人更新',conflict:true})};
  },[],{alert:message=>alerts.push(message),syncUiFn:status=>ui.push(status)});
  store.state.customers[0].name='draft';
  await store.saveState();store.state.customers[0].updatedAt='new display time';await store.saveState();
  assert.equal(alerts.length,1);assert.match(alerts[0],/draft/);
  await store.pullServerState();
  assert.equal(store.state.customers[0].name,'draft');
  assert.equal(ui.at(-1).ok,false);assert.equal(ui.at(-1).badgeText,'修改尚未儲存');
  store.state.customers[0].name='revised draft';await store.saveState();assert.equal(alerts.length,2);
});

test('a stale deletion cannot remove a newer saved record', async () => {
  const store=await harness(async(url)=>{
    if(url.startsWith('/api/changes'))return response({cursor:150,changes:[{entity:'customers',id:'c1',deleted:true,updatedAt:100}]});
    return response({summary:{}});
  });
  store.hydrateBootstrap({syncTick:150,initialPages:{customers:{items:[{id:'c1',name:'newer',taxId:'',_updatedAt:150}]}}});
  await store.pullServerState();assert.equal(store.state.customers[0].name,'newer');
});

test('conflict from a previous account cannot alert or change the new account sync badge', async () => {
  let release;const alerts=[],ui=[];
  const store=await harness(async()=>{
    await new Promise(resolve=>{release=resolve;});
    return {ok:false,status:409,json:async()=>({error:'conflict',conflict:true})};
  },[],{alert:message=>alerts.push(message),syncUiFn:status=>ui.push(status)});
  store.state.customers[0].name='private draft';const save=store.saveState();
  while(!release)await new Promise(resolve=>setImmediate(resolve));
  store.setAuthToken('second-account');const notices=ui.length;release();await save;
  assert.equal(alerts.length,0);assert.equal(ui.length,notices);
});

async function orderHarness(fetch) {
  const store=await harness(fetch);
  store.state.allowedViews=['ordersView'];
  store.hydrateBootstrap({initialPages:{customers:{items:[]},priceRules:{items:[]},orders:{items:[{id:'o1',orderNumber:'A',sortOrder:0,_updatedAt:100},{id:'o2',orderNumber:'B',sortOrder:1,_updatedAt:101}]}}});
  return store;
}

test('sorting sends one guarded batch and commits both row versions without extra writes', async()=>{
  const calls=[];
  const store=await orderHarness(async(url,options)=>{
    calls.push({url,options});
    return response({ok:true,updatedAt:200,orders:[{id:'o2',sortOrder:0},{id:'o1',sortOrder:1}]});
  });
  await store.saveOrderSortOrder(['o2','o1'],{o1:100,o2:101});
  assert.equal(calls.length,1);assert.equal(calls[0].url,'/api/orders/reorder');
  assert.deepEqual(JSON.parse(calls[0].options.body).orders,[{id:'o2',_expectedVersion:101},{id:'o1',_expectedVersion:100}]);
  assert.equal(store.state.orders[0].sortOrder,1);assert.equal(store.state.orders[1].sortOrder,0);
  assert.equal(store.state.orders[0]._updatedAt,200);await store.saveState();assert.equal(calls.length,1);
});

test('a rejected sorting batch leaves all local positions and versions unchanged',async()=>{
  const store=await orderHarness(async()=>({ok:false,status:409,json:async()=>({error:'changed by another operator',conflict:true})}));
  await assert.rejects(store.saveOrderSortOrder(['o2','o1'],{o1:100,o2:101}),/another operator/);
  assert.equal(store.state.orders[0].sortOrder,0);assert.equal(store.state.orders[1].sortOrder,1);
  assert.equal(store.state.orders[0]._updatedAt,100);
});

test('dirty orders block sorting rather than overwrite unsaved edits',async()=>{
  let calls=0;const store=await orderHarness(async()=>{calls++;return response();});
  store.state.orders[0].itemName='unsaved';
  await assert.rejects(store.saveOrderSortOrder(['o2','o1'],{o1:100,o2:101}),/未儲存/);
  assert.equal(calls,0);assert.equal(store.state.orders[0].itemName,'unsaved');
});

test('order deletion sends the viewed version and restores the row on stale-delete rejection',async()=>{
  const calls=[];
  const store=await orderHarness(async(url,options)=>{
    calls.push({url,options});return {ok:false,status:409,json:async()=>({error:'delete cancelled',conflict:true})};
  });
  store.state.orders.splice(0,1);await store.saveState();
  assert.equal(calls[0].url,'/api/data/orders/o1?expectedVersion=100');
  assert.equal(calls[0].options.method,'DELETE');
  assert(store.state.orders.some(row=>row.id==='o1'));
});

test('edits made while a sorting request is pending survive and use the committed batch version',async()=>{
  let release;const writes=[];
  const store=await orderHarness(async(url,options)=>{
    if(url==='/api/orders/reorder'){
      await new Promise(resolve=>{release=resolve;});
      return response({ok:true,updatedAt:200,orders:[{id:'o2',sortOrder:0},{id:'o1',sortOrder:1}]});
    }
    if(url==='/api/dashboard')return response({summary:{}});
    writes.push(JSON.parse(options.body));return response({updatedAt:201});
  });
  const sorting=store.saveOrderSortOrder(['o2','o1'],{o1:100,o2:101});
  while(!release)await new Promise(resolve=>setImmediate(resolve));
  store.state.orders[0].itemName='new edit';const save=store.saveState();release();
  await Promise.all([sorting,save]);
  assert.equal(writes.length,1);assert.equal(writes[0]._expectedVersion,200);
  assert.equal(writes[0].sortOrder,1);assert.equal(store.state.orders[0].itemName,'new edit');
});

test('relative movement is not blocked by unrelated unsaved orders and uses no stale list versions',async()=>{
  const calls=[];
  const store=await orderHarness(async(url,options)=>{
    calls.push({url,body:JSON.parse(options.body)});
    return response({ok:true,orders:[{id:'o1',orderNumber:'A',sortOrder:2,_updatedAt:200}]});
  });
  store.state.orders[1].itemName='unsaved different order';
  await store.moveOrder('o1','o2',true);
  assert.equal(calls.length,1);assert.equal(calls[0].url,'/api/orders/move');
  assert.deepEqual(calls[0].body,{id:'o1',targetId:'o2',after:true});
  assert.equal(store.state.orders[0].sortOrder,2);
  assert.equal(store.state.orders[1].itemName,'unsaved different order');
});

test('relative move merges latest server content into clean rows and creates no extra writes',async()=>{
  const calls=[];const store=await orderHarness(async(url)=>{
    calls.push(url);return response({ok:true,orders:[{id:'o1',orderNumber:'A',itemName:'other user edit',sortOrder:2,totalPrice:200,_updatedAt:200}]});
  });
  await store.moveOrder('o1','o2',true);await store.saveState();
  assert.equal(store.state.orders[0].itemName,'other user edit');assert.equal(store.state.orders[0]._updatedAt,200);
  assert.equal(calls.length,1);
});

test('moving a locally edited row retains the draft and advances its version only when business data agrees',async()=>{
  const store=await orderHarness(async()=>response({ok:true,orders:[{id:'o1',orderNumber:'A',sortOrder:2,_updatedAt:200}]}));
  store.state.orders[0].itemName='local draft';await store.moveOrder('o1','o2',true);
  assert.equal(store.state.orders[0].itemName,'local draft');assert.equal(store.state.orders[0]._updatedAt,200);
  assert.equal(store.state.orders[0].sortOrder,2);
});

test('a move never silently resolves a conflicting business edit by granting a newer save version',async()=>{
  const writes=[];const store=await orderHarness(async(url,options)=>{
    if(url==='/api/orders/move')return response({ok:true,orders:[{id:'o1',orderNumber:'A',itemName:'remote conflicting edit',sortOrder:2,_updatedAt:200}]});
    writes.push(JSON.parse(options.body));return {ok:false,status:409,json:async()=>({error:'conflict',conflict:true})};
  });
  store.state.orders[0].itemName='local draft';await store.moveOrder('o1','o2',true);await store.saveState();
  assert.equal(store.state.orders[0].itemName,'local draft');assert.equal(store.state.orders[0]._updatedAt,100);
  assert.equal(writes[0]._expectedVersion,100);assert.equal(writes[0].sortOrder,2);
});

test('another user moving a row rebases only its sort metadata while retaining our pending edit',async()=>{
  const writes=[];const store=await orderHarness(async(url,options)=>{
    if(url.startsWith('/api/changes'))return response({cursor:200,changes:[{entity:'orders',id:'o1',data:{id:'o1',orderNumber:'A',sortOrder:3},updatedAt:200}]});
    if(url==='/api/dashboard')return response({summary:{}});
    writes.push(JSON.parse(options.body));return response({updatedAt:201});
  });
  store.state.orders[0].itemName='my edit';await store.pullServerState();
  assert.equal(store.state.orders[0].itemName,'my edit');assert.equal(store.state.orders[0]._updatedAt,200);
  await store.saveState();assert.equal(writes[0]._expectedVersion,200);assert.equal(writes[0].sortOrder,3);
});

test('a slow dashboard does not hold the save queue; further changes coalesce into a final fresh summary', async () => {
  let releaseSummary, summaryCalls = 0, summaryPaints = 0, writes = 0;
  const ui = [];
  const store = await harness(async (url) => {
    if (url === '/api/dashboard') {
      summaryCalls++;
      if (summaryCalls === 1) await new Promise(resolve => { releaseSummary = resolve; });
      return response({ summary: { pendingOrders: summaryCalls } });
    }
    writes++;
    return response({ updatedAt: 100 + writes });
  }, [], { syncUiFn: status => ui.push(status), dashboardRefreshFn: () => { summaryPaints++; } });
  store.state.allowedViews = ['ordersView'];
  store.state.orders.push({id:'a',orderNumber:'first'});
  await store.saveState();
  assert.equal(typeof releaseSummary, 'function');
  assert.equal(ui.at(-1).badgeText, '已儲存');
  store.state.orders[0].orderNumber = 'second';
  await store.saveState();
  assert.equal(writes, 2);
  assert.equal(summaryCalls, 1);
  assert.equal(store.state.orders[0]._updatedAt, 102);
  releaseSummary();
  while (!summaryPaints) await new Promise(resolve => setImmediate(resolve));
  assert.equal(summaryCalls, 2);
  assert.equal(summaryPaints, 1);
  assert.equal(store.state.dashboardSummary.pendingOrders, 2);
});

test('overlapping sync triggers share one in-flight request and the next check can run normally', async () => {
  let release, pulls = 0;
  const store = await harness(async url => {
    if (url === '/api/dashboard') return response({ summary: {} });
    pulls++;
    await new Promise(resolve => { release = resolve; });
    return response({ changes: [], cursor: pulls });
  });
  store.state.dashboardSummary = {};
  const first = store.pullServerState();
  const pending = Array.from({ length: 20 }, () => store.pullServerState());
  assert.ok(pending.every(promise => promise === first));
  while (!release) await new Promise(resolve => setImmediate(resolve));
  assert.equal(pulls, 1);
  release(); await Promise.all([first, ...pending]);
  release = null;
  const next = store.pullServerState();
  while (!release) await new Promise(resolve => setImmediate(resolve));
  assert.equal(pulls, 2);
  release(); await next;
});

test('incremental finance changes update balances without rereading the full snapshot', async () => {
  let financeReads = 0, paints = 0;
  let changes = [];
  const store = await harness(async url => {
    if (url === '/api/finance/data') {
      financeReads++;
      return response({ records: { orders: [], customers: [], receivables: [], payables: [], audits: [] } });
    }
    if (url === '/api/dashboard') return response({ summary: {} });
    return response({ changes, cursor: 50 });
  }, [], { refreshFn: () => { paints++; } });
  await store.unlockFinanceSession('finance-unlocked', Math.floor(Date.now() / 1000) + 900);
  await store.loadFinanceData();
  await new Promise(resolve => setImmediate(resolve));
  store.state.dashboardSummary = {};
  paints = 0;
  for (let i = 0; i < 3; i++) await store.pullServerState();
  assert.equal(financeReads, 1);
  assert.equal(paints, 0);
  changes = [{ entity: 'receivables', id: 'r1', data: { id: 'r1', amount: 20 }, updatedAt: 50 }];
  await store.pullServerState();
  assert.equal(financeReads, 1);
  assert.equal(store.state.receivables.find(row => row.id === 'r1').amount, 20);
  assert.equal(paints, 1);
});

test('foreground sync checks every three seconds, rests in background, and checks when returning', async () => {
  let tick, interval, pulls = 0;
  const listeners = {};
  const document = { hidden: false, getElementById: () => null, addEventListener: (type, fn) => { listeners[type] = fn; } };
  const store = await harness(async () => { pulls++; return response({ changes: [], cursor: 1 }); }, [], {
    document, setInterval: (fn, ms) => { tick = fn; interval = ms; return 1; },
  });
  store.state.dashboardSummary = {};
  store.startStoreSync();
  assert.equal(interval, 3000);
  document.hidden = true; tick(); await new Promise(resolve => setImmediate(resolve));
  assert.equal(pulls, 0);
  document.hidden = false; listeners.visibilitychange();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(pulls, 1);
  tick(); await new Promise(resolve => setImmediate(resolve));
  assert.equal(pulls, 2);
});

test('a new account starts its own sync without waiting for an old account response', async () => {
  let releaseOld;
  const store = await harness(async (url, options) => {
    if (options.headers.Authorization === 'Bearer first-account') {
      await new Promise(resolve => { releaseOld = resolve; });
      return response({ changes: [{ entity: 'customers', id: 'c1', data: { name: 'private old' }, updatedAt: 2 }], cursor: 2 });
    }
    return response({ changes: [], cursor: 3 });
  });
  store.state.dashboardSummary = {};
  const old = store.pullServerState();
  while (!releaseOld) await new Promise(resolve => setImmediate(resolve));
  store.setAuthToken('new-account');
  store.hydrateBootstrap({ dashboardSummary: {}, initialPages: { customers: { items: [{ id: 'new', name: 'new account' }] } } });
  await store.pullServerState();
  releaseOld(); await old;
  assert.equal(store.state.customers.length, 1);
  assert.equal(store.state.customers[0].name, 'new account');
});

test('a lost move response reports an uncertain outcome without replaying the request', async () => {
  const ui = []; let calls = 0;
  const store = await harness(async url => {
    if (url === '/api/orders/move') { calls++; throw new TypeError('response lost'); }
    return response({ summary: {} });
  }, [], { syncUiFn: value => ui.push(value) });
  await assert.rejects(store.moveOrder('o1', 'o2', true), error => error.uncertainMove === true);
  assert.equal(calls, 1);
  assert.equal(ui.at(-1).badgeText, '移動結果待核對');
});

test('a move rejected by the server remains a definite failure', async () => {
  const ui = [];
  const store = await harness(async () => ({ ok: false, status: 409, json: async () => ({ error: '工單已更新', conflict: true }) }), [], { syncUiFn: value => ui.push(value) });
  await assert.rejects(store.moveOrder('o1', 'o2'), error => error.conflict && !error.uncertainMove);
  assert.equal(ui.at(-1).badgeText, '移動未儲存');
});

test('server creation time is retained while newer order edits remain pending', async () => {
  let release;
  const writes = [];
  const createdAt = '2026-11-15T10:00:00.123Z';
  const store = await harness(async (url, options) => {
    if (url === '/api/dashboard') return response({ summary: {} });
    if (url.startsWith('/api/data/orders/')) {
      writes.push(JSON.parse(options.body));
      if (writes.length === 1) await new Promise(resolve => { release = resolve; });
      return response({ updatedAt: 100 + writes.length, createdAt });
    }
    throw new Error(`unexpected request ${url}`);
  });
  store.state.allowedViews = ['ordersView'];
  store.state.orders.push({ id: 'order-1', orderNumber: 'WO-1', itemName: 'initial', status: '未完成' });
  const first = store.saveState();
  while (!release) await new Promise(resolve => setImmediate(resolve));
  store.state.orders[0].itemName = 'edited while saving';
  const second = store.saveState();
  release(); await Promise.all([first, second]);
  assert.equal(writes.length, 2);
  assert.equal(writes[1].itemName, 'edited while saving');
  assert.equal(writes[1].createdAt, createdAt);
  assert.equal(writes[1]._expectedVersion, 101);
  assert.equal(store.state.orders[0].createdAt, createdAt);
  assert.equal(store.state.orders[0].itemName, 'edited while saving');
  await store.saveState();
  assert.equal(writes.length, 2);
});

test('legacy orders do not gain an invented creation time after an edit', async () => {
  const store = await harness(async url => {
    if (url === '/api/dashboard') return response({ summary: {} });
    return response({ updatedAt: 21 });
  });
  store.state.allowedViews = ['ordersView'];
  store.hydrateBootstrap({ initialPages: { orders: { items: [{ id: 'legacy', orderNumber: 'OLD', status: '未完成', _updatedAt: 20 }] }, customers: { items: [] }, priceRules: { items: [] } } });
  store.state.orders[0].note = 'edited';
  await store.saveState();
  assert.equal(Object.prototype.hasOwnProperty.call(store.state.orders[0], 'createdAt'), false);
});

async function confirmedOrderHarness(fetch, hooks = {}) {
  const store = await harness(fetch, [], hooks);
  store.state.allowedViews = ['ordersView'];
  store.hydrateBootstrap({ initialPages: { customers: { items: [] }, priceRules: { items: [] }, orders: { items: [{ id: 'order-1', orderNumber: 'WO-1', itemName: 'original', _updatedAt: 10 }] } } });
  return store;
}

test('a confirmed order is staged outside shared state and does not block movement', async () => {
  let release;
  const writes = [];
  const store = await confirmedOrderHarness(async (url, options) => {
    if (url === '/api/dashboard') return response({summary:{}});
    if (url === '/api/orders/move') return response({orders: [], updatedAt: 11});
    writes.push(url);
    await new Promise(resolve => { release = resolve; });
    return response({ok:true, id:'order-1', updatedAt: 12, createdAt: 'created'});
  });
  const pending = store.saveOrderConfirmed({ id: 'order-1', orderNumber:'WO-1', itemName:'edited' }, 10);
  while (!release) await new Promise(resolve => setImmediate(resolve));
  assert.equal(store.state.orders[0].itemName, 'original');
  await store.moveOrder('a', 'b');
  release();
  const saved = await pending;
  assert.equal(saved.order.itemName, 'edited');
  assert.equal(store.state.orders[0]._updatedAt, 12);
  assert.equal(store.state.orders[0].createdAt, 'created');
  await store.saveState();
  assert.equal(writes.length, 1);
});

test('a lost or malformed order response is uncertain and other saves cannot replay the draft', async () => {
  for (const fail of [() => { throw new TypeError('lost'); }, () => response({ok:true})]) {
    let writes = 0;
    const store = await confirmedOrderHarness(async url => {
      if (url === '/api/dashboard') return response({summary:{}});
      writes++;
      return fail();
    });
    await assert.rejects(store.saveOrderConfirmed({id:'new-id',orderNumber:'new'}, 0), error => error.uncertain === true);
    assert.equal(store.state.orders.some(row => row.id === 'new-id'), false);
    await store.saveState();
    assert.equal(writes, 1);
  }
});

test('a definite order conflict retains the baseline and requires the viewed version', async () => {
  let writes = 0;
  const store = await confirmedOrderHarness(async () => {
    writes++;
    return {ok:false,status:409,json:async()=>({error:'changed',conflict:true})};
  });
  const payload = {id:'order-1',orderNumber:'WO-1',itemName:'local'};
  await assert.rejects(store.saveOrderConfirmed(payload, 9), error => error.conflict === true);
  assert.equal(writes, 0);
  await assert.rejects(store.saveOrderConfirmed(payload, 10), error => error.conflict === true && !error.uncertain);
  assert.equal(store.state.orders[0].itemName, 'original');
  assert.equal(store.state.orders[0]._updatedAt, 10);
});

test('uncertain order verification uses the exact id and only confirms matching later data', async () => {
  let serverItem = {id:'order-1',orderNumber:'WO-1',itemName:'saved',_updatedAt:11};
  const requests = [];
  const store = await confirmedOrderHarness(async (url, options) => {
    if (url === '/api/dashboard') return response({summary:{}});
    requests.push({url, method: options.method || 'GET'});
    if (serverItem === null) return {ok:false,status:404,json:async()=>({error:'missing'})};
    return response({ok:true,item:serverItem});
  });
  const payload = {id:'order-1',orderNumber:'WO-1',itemName:'saved'};
  serverItem.itemName = 'different';
  assert.equal((await store.verifyOrderSave(payload, 10)).status, 'different');
  serverItem = null;
  assert.equal((await store.verifyOrderSave(payload, 10)).status, 'missing');
  serverItem = {id:'order-1',orderNumber:'WO-1',itemName:'saved',_updatedAt:11};
  const result = await store.verifyOrderSave(payload, 10);
  assert.equal(result.status, 'saved');
  assert.equal(result.item._updatedAt, 11);
  assert.equal(store.state.orders[0].itemName, 'saved');
  assert.ok(requests.every(call => call.url === '/api/data/orders/order-1' && call.method === 'GET'));
});

test('verification does not replace or rebase another local edit', async () => {
  const store = await confirmedOrderHarness(async url => url === '/api/dashboard' ? response({summary:{}}) : response({ok:true,item:{id:'order-1',orderNumber:'WO-1',itemName:'saved',_updatedAt:11}}));
  store.state.orders[0].itemName = 'another local edit';
  const result = await store.verifyOrderSave({id:'order-1',orderNumber:'WO-1',itemName:'saved'}, 10);
  assert.equal(result.status, 'different');
  assert.equal(store.state.orders[0].itemName, 'another local edit');
  assert.equal(store.state.orders[0]._updatedAt, 10);
});

test('order confirmation checks permission and discards a response after switching accounts', async () => {
  let release, calls = 0;
  const store = await confirmedOrderHarness(async () => {
    calls++;
    await new Promise(resolve => { release = resolve; });
    return response({ok:true,id:'order-1',updatedAt:11});
  });
  store.state.allowedViews = ['customersView'];
  await assert.rejects(store.saveOrderConfirmed({id:'order-1'}, 10), /權限/);
  assert.equal(calls, 0);
  store.state.allowedViews = ['ordersView'];
  const pending = store.saveOrderConfirmed({id:'order-1',itemName:'private'}, 10);
  const rejected = assert.rejects(pending, error => error.uncertain === true);
  while (!release) await new Promise(resolve => setImmediate(resolve));
  store.setAuthToken('other-account');
  release(); await rejected;
  assert.equal(store.state.orders.length, 0);
});

test('unknown HTTP rejection and non-advancing success cannot prove the order was saved', async () => {
  for (const reply of [
    {ok:false,status:429,json:async()=>({error:'rate limited'})},
    response({ok:true,id:'order-1',updatedAt:10}),
  ]) {
    const store = await confirmedOrderHarness(async () => reply);
    await assert.rejects(store.saveOrderConfirmed({id:'order-1',itemName:'edited'}, 10), error => error.uncertain === true);
    assert.equal(store.state.orders[0].itemName, 'original');
  }
});

test('a separately dirty order cannot be silently replaced by a form save', async () => {
  let calls = 0;
  const store = await confirmedOrderHarness(async () => { calls++; return response(); });
  store.state.orders[0].itemName = 'other local edit';
  await assert.rejects(store.saveOrderConfirmed({id:'order-1',itemName:'form edit'}, 10), error => error.conflict === true);
  assert.equal(calls, 0);
  assert.equal(store.state.orders[0].itemName, 'other local edit');
});

test('a timed-out order save aborts waiting, stays uncertain, and is never replayed by sync', async () => {
  let timeout, duration, requestSignal, writes = 0, cleared = false;
  const store = await confirmedOrderHarness(async (url, options) => {
    if (url === '/api/dashboard') return response({summary:{}});
    writes++;
    requestSignal = options.signal;
    return new Promise(() => {}); // An uncooperative transport must not hold the UI either.
  }, {
    setTimeout: (fn, ms) => { timeout = fn; duration = ms; return 17; },
    clearTimeout: id => { if (id === 17) cleared = true; },
  });
  const pending = store.saveOrderConfirmed({id:'new-order',orderNumber:'NEW'}, 0);
  const rejected = assert.rejects(pending, error => error.uncertain === true);
  assert.equal(duration, 20000);
  timeout();
  await rejected;
  assert.equal(requestSignal.aborted, true);
  assert.equal(cleared, true);
  assert.equal(store.state.orders.some(order => order.id === 'new-order'), false);
  await store.saveState();
  assert.equal(writes, 1);
});

test('login delta arriving before the first order page cannot leave only three orders', async () => {
  const items = Array.from({length: 16}, (_, i) => ({id: 'o'+i, orderNumber: 'TEST-'+i, _updatedAt: 100+i}));
  let release, requests = 0;
  const store = await harness(async url => {
    if (url.startsWith('/api/changes')) return response({
      changes: items.slice(-3).map(data => ({entity:'orders', id:data.id, data, updatedAt:data._updatedAt})),
      cursor:115,
    });
    if (url.startsWith('/api/data/orders')) {
      requests++;
      if (!release) await new Promise(resolve => { release = resolve; });
      return response({items, total:16, page:1, pages:1});
    }
    return response({summary:{}});
  });
  store.state.allowedViews = ['ordersView'];
  store.hydrateBootstrap({syncTick:112,initialPages:{customers:{items:[]},priceRules:{items:[]}}});
  while (!release) await new Promise(resolve => setImmediate(resolve));
  await store.pullServerState();
  release();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(store.state.orders.length, 16);
  assert.equal(store.state.pagination.orders.total, 16);
  assert.equal(new Set(store.state.orders.map(row => row.id)).size,16);
  assert.equal(requests, 1);
});

test('an old first page retries once if a synced order was updated or deleted', async () => {
  let release, reads = 0;
  const store = await harness(async url => {
    if (url.startsWith('/api/changes')) return response({changes: [
      {entity:'orders', id:'a', data:{orderNumber:'NEW'}, updatedAt:20},
      {entity:'orders', id:'b', deleted:true, updatedAt:21},
    ], cursor:21});
    if (url.startsWith('/api/data/orders')) {
      if (++reads === 1) {
        await new Promise(resolve => { release = resolve; });
        return response({items:[{id:'a',_updatedAt:1},{id:'b',_updatedAt:2}]});
      }
      return response({items:[{id:'a',orderNumber:'NEW',_updatedAt:20}], total:1});
    }
    return response({summary:{}});
  });
  const page = store.loadEntityPage('orders');
  while (!release) await new Promise(resolve => setImmediate(resolve));
  await store.pullServerState();
  release();
  await page;
  assert.equal(reads,2);
  assert.equal(store.state.orders.length,1);
  assert.equal(store.state.orders[0].orderNumber,'NEW');
});

test('first page preserves an unsaved order and allows retry after a network error', async () => {
  let reads = 0;
  const store = await harness(async () => {
    if (++reads === 1) throw new Error('offline');
    return response({items:[{id:'a',orderNumber:'SERVER',_updatedAt:1}], total:1});
  });
  await assert.rejects(store.loadEntityPage('orders'), /offline/);
  assert.equal(store.state.orderPageStatus,'error');
  await store.loadEntityPage('orders');
  assert.equal(store.state.orderPageStatus,'');
  assert.equal(store.state.orders.length,1);
  store.setAuthToken('other');
  store.state.orders.push({id:'local',orderNumber:'DRAFT'});
  await assert.rejects(store.loadEntityPage('orders'), /尚未儲存/);
  assert.equal(store.state.orders[0].orderNumber,'DRAFT');
});

test('recording login does not trigger another dashboard calculation', async () => {
  const requests = [];
  const store = await harness(async url => { requests.push(url); return response({updatedAt:100}); });
  store.state.allowedViews = ['notificationsView'];
  store.state.systemEvents.push({id:'login',message:'fixture login'});
  await store.saveState();
  assert.deepEqual(requests, ['/api/data/events/login']);
});

test('confirmed customer save rejects duplicate in flight and releases after failure', async () => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let writes = 0;
  const store = await harness(async (url, options) => {
    if (options?.method === 'PUT') {
      writes++;
      await gate;
      if (writes === 1) return {ok:false,status:409,json:async()=>({error:'conflict'})};
    }
    return {ok:true,status:200,json:async()=>({ok:true,id:'c1',updatedAt:3})};
  });
  const save = () => store.saveRecordConfirmed('customers',{id:'c1',name:'fixture'},2);
  const first = save();
  await assert.rejects(save(),/正在儲存/);
  assert.equal(writes,1);
  release();
  await assert.rejects(first,/conflict/);
  assert.equal(await save(),true);
  assert.equal(writes,2);
});

test('unavailable settings cache does not block writes or server integrity counts', async () => {
  let calls = 0;
  const store = await harness(async () => { calls++; return response({ updatedAt: 30 }); }, [], {
    localStorage: { getItem: () => null, setItem() { throw new Error('quota'); } },
  });
  store.state.customers[0].name = 'changed';
  await store.saveState();
  assert.equal(calls, 1);
  store.state.dashboardSummary = { duplicateNumbers: 2, missingNumbers: 5 };
  assert.equal(store.getIntegrityReport().total, 7);
});

test('off-page inventory changes invalidate the cached inventory summary', async () => {
  const items = Array.from({ length: 100 }, (_, i) => ({ id: 'i' + i, stock: 1, _updatedAt: 1 }));
  const store = await harness(async url => {
    if (url.startsWith('/api/data/inventory?')) return response({ items, page: 1, pages: 2, total: 101, summary: { total: 101 } });
    if (url.startsWith('/api/changes?')) return response({ cursor: 2, changes: [
      { entity: 'inventory', id: 'off-page', data: { stock: 5 }, updatedAt: 2 },
    ] });
    return response({});
  });
  store.state.allowedViews = ['inventoryView'];
  await store.loadEntityPage('inventoryItems');
  assert.ok(store.state.pagination.inventoryItems.summary);
  assert.equal(store.state.inventoryItems.length, 100);
  await store.pullServerState();
  assert.equal(store.state.inventoryItems.length, 100);
  assert.equal(store.state.pagination.inventoryItems.summary, undefined);
});

test('late reorder and move responses cannot downgrade an incremental order version', async () => {
  for (const mode of ['reorder', 'move']) {
    let release;
    const store = await orderHarness(async url => {
      if (url === '/api/orders/' + mode) {
        await new Promise(resolve => { release = resolve; });
        return response({updatedAt:200, orders:[{id:'o1',orderNumber:'A',sortOrder:2,_updatedAt:200}]});
      }
      if (url.startsWith('/api/changes')) return response({cursor:300,changes:[
        {entity:'orders',id:'o1',updatedAt:300,data:{orderNumber:'A',sortOrder:9,itemName:'newer remote edit'}},
      ]});
      return response({summary:{}});
    });
    const pending = mode === 'reorder' ? store.saveOrderSortOrder(['o1'],{o1:100}) : store.moveOrder('o1','o2',true);
    while (!release) await new Promise(resolve => setImmediate(resolve));
    await store.pullServerState();
    release(); await pending;
    const row = store.state.orders.find(item => item.id === 'o1');
    assert.equal(row._updatedAt,300);
    assert.equal(row.sortOrder,9);
    assert.equal(row.itemName,'newer remote edit');
    assert.equal(store.isRecordDirty('orders',row),false);
  }
});

test('confirmed customer writes reject a non-advancing response version', async () => {
  for (const updatedAt of [1,2]) {
    const store = await harness(async () => response({ok:true,id:'c1',updatedAt}));
    await assert.rejects(store.saveRecordConfirmed('customers',{id:'c1',name:'fixture'},2), /無法確認/);
    assert.equal(store.state.customers[0].name,'original');
  }
});

test('a failed old-account pull cannot change the new account sync badge', async () => {
  let rejectOld;
  const ui = [];
  const store = await harness(async url => {
    if (url.startsWith('/api/changes')) return new Promise((resolve,reject) => { rejectOld = reject; });
    return response({summary:{}});
  }, [], {syncUiFn: status => ui.push(status)});
  const pending = store.pullServerState();
  while (!rejectOld) await new Promise(resolve => setImmediate(resolve));
  store.setAuthToken('second-account');
  const before = ui.length;
  rejectOld(new Error('old connection failed')); await pending;
  assert.equal(ui.length,before);
});

test('finance reads work without AbortSignal.timeout and AbortSignal.any', async () => {
  const store = await harness(async url => response(url === '/api/finance/data'
    ? {records:{orders:[],customers:[],receivables:[],payables:[],audits:[]}}
    : {summary:{count:1}}), [], {abortSignal:{}});
  await store.unlockFinanceSession('finance-token', Math.floor(Date.now()/1000)+900);
  await store.loadFinanceData();
  assert.ok(store.state.financeRecords);
  assert.equal((await store.loadFinanceOverview('','')).count,1);
});

test('page reload preserves edits and deletions left by a failed save', async () => {
  let reads = 0;
  const ui = [];
  const store = await harness(async () => {
    reads++;
    return response({items:[{id:'server',name:'server'}],page:1,pages:1,total:1});
  }, [], {syncUiFn: status => ui.push(status)});
  const original = {...store.state.customers[0]};
  store.state.customers[0].name = 'unsaved';
  await store.loadEntityPage('customers');
  assert.equal(reads,0);
  assert.equal(store.state.customers[0].name,'unsaved');
  assert.equal(ui.at(-1).ok,false);
  store.state.customers.splice(0,1);
  await store.loadEntityPage('customers');
  assert.equal(reads,0);
  assert.equal(store.state.customers.length,0);
  store.state.customers.push(original);
  await store.loadEntityPage('customers');
  assert.equal(reads,1);
  assert.equal(store.state.customers[0].id,'server');
});

test('shared-device UI cache keeps branding without carrying module settings to another account', async () => {
  const cached = new Map([['uiSettings',JSON.stringify({
    loginTitle:'Fixture title', moduleInternals:{orders:{pricingRules:{divisor:123}}},
    modulePageNotes:{financeView:'fixture confidential note'},
  })]]);
  const store = await harness(async () => response({}), [], {
    localStorage:{getItem:key=>cached.get(key),setItem:(key,value)=>cached.set(key,value)},
  });
  // Use a legacy cache to exercise the migration on initialization.
  cached.set('uiSettings',JSON.stringify({loginTitle:'Fixture title',moduleInternals:{orders:{pricingRules:{divisor:123}}}}));
  store.initializeStore();
  assert.equal(store.state.settings.loginTitle,'Fixture title');
  assert.equal(store.state.settings.moduleInternals,undefined);
  assert.equal(JSON.parse(cached.get('uiSettings')).moduleInternals,undefined);
  store.hydrateBootstrap({settings:{loginTitle:'Fixture title',moduleInternals:{orders:{pricingRules:{divisor:123}}}},
    settingsVersion:'private-version',settingsFieldVersions:{private:'v'},initialPages:{customers:{items:[]}}});
  await store.saveState();
  assert.equal(JSON.parse(cached.get('uiSettings')).moduleInternals,undefined);
  store.setAuthToken('other-account');
  assert.equal(store.state.settings.moduleInternals,undefined);
  assert.equal(store.state.settings.loginTitle,'Fixture title');
  assert.equal(store.state.settingsVersion,null);
  assert.equal(store.state.settingsFieldVersions,null);
});

test('failed inventory summary refresh hides stale totals and retries on a quiet poll', async () => {
  const items = Array.from({length:100}, (_,i)=>({id:'i'+i,stock:1,_updatedAt:1}));
  let reads=0,pulls=0;
  const document = {getElementById:id=>id==='inventoryView'?{classList:{contains:()=>false}}:
    id==='inventorySort'?{value:'stock-asc'}:null};
  const store = await harness(async url=>{
    if (url.startsWith('/api/data/inventory?')) {
      if (++reads===2) throw new Error('offline');
      return response({items,page:1,pages:2,total:101,summary:{units:[['kg',reads===1?101:105]],low:0}});
    }
    if (url.startsWith('/api/changes?')) return response({cursor:2,changes:++pulls===1?
      [{entity:'inventory',id:'off-page',data:{stock:5},updatedAt:2}]:[]});
    return response({summary:{}});
  },[],{document});
  store.state.allowedViews=['inventoryView'];
  await store.loadEntityPage('inventoryItems');
  await store.pullServerState();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(reads,2);
  assert.equal(store.state.pagination.inventoryItems.summary,undefined);
  assert.equal(store.state.pagination.inventoryItems.summaryStale,true);
  await store.pullServerState();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(reads,3);
  assert.equal(store.state.pagination.inventoryItems.summary.units[0][1],105);
  assert.equal(store.state.pagination.inventoryItems.summaryStale,undefined);
});

test('off-page change during an inventory page read cannot restore a stale summary or start a duplicate read', async () => {
  const items=Array.from({length:100},(_,i)=>({id:'i'+i,stock:1,_updatedAt:1}));
  let reads=0,pulls=0,release;
  const document={getElementById:id=>id==='inventoryView'?{classList:{contains:()=>false}}:
    id==='inventorySort'?{value:'stock-asc'}:null};
  const store=await harness(async url=>{
    if(url.startsWith('/api/data/inventory?')){
      const number=++reads;
      if(number===2)await new Promise(resolve=>{release=resolve;});
      return response({items,page:1,pages:2,total:101,summary:{units:[['kg',number===3?105:101]],low:0}});
    }
    if(url.startsWith('/api/changes?'))return response({cursor:2,changes:++pulls===1?
      [{entity:'inventory',id:'off-page',data:{stock:5},updatedAt:2}]:[]});
    return response({summary:{}});
  },[],{document});
  store.state.allowedViews=['inventoryView'];
  await store.loadEntityPage('inventoryItems');
  const pending=store.loadEntityPage('inventoryItems');
  while(!release)await new Promise(resolve=>setImmediate(resolve));
  await store.pullServerState();
  assert.equal(reads,2);
  assert.equal(store.state.pagination.inventoryItems.summary,undefined);
  release();await pending;
  assert.equal(store.state.pagination.inventoryItems.summary,undefined);
  await store.pullServerState();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(reads,3);
  assert.equal(store.state.pagination.inventoryItems.summary.units[0][1],105);
});
