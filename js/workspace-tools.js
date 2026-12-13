import { readApiJson, writeApiJson } from './api-read.js?v=20261203-code-improvements-4';

// Retain aggregate durations only. Never store queries, IDs, tokens or request bodies.
export function bindWorkspaceTools(state, allowed, navigate, pull) {
  const $ = id => document.getElementById(id);
  const samples = [], timingReport = $('timingReport');
  const groups = { users:'帳號', dashboard:'首頁', session:'登入裝置', data:'資料讀寫',
    orders:'工單', finance:'財務', changes:'同步', line:'LINE 管理', inventory:'庫存', trips:'車趟' };
  if (globalThis.PerformanceObserver) {
    const observer = new PerformanceObserver(entries => {
      for (const entry of entries.getEntries()) {
        if (!state.authToken) continue;
        const url = new URL(entry.name);
        if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) continue;
        const [, , group, entity] = url.pathname.split('/');
        const name = group === 'data' && ['orders','customers','inventory'].includes(entity)
          ? ({orders:'工單', customers:'客戶', inventory:'庫存'})[entity]
          : Object.hasOwn(groups,group) ? groups[group] : '其他';
        const server = entry.serverTiming?.find(metric => metric.name === 'app')?.duration;
        samples.push({name, ms:Math.round(entry.duration), server});
        if (samples.length > 200) samples.shift();
      }
    });
    observer.observe({entryTypes:['resource']});
  }
  if (globalThis.PerformanceObserver) {
    const labels = {'sanqing:login-to-view':'登入至首頁','sanqing:draft-wait':'本機草稿',
      'sanqing:order-save':'工單儲存','sanqing:page':'切換頁面','sanqing:record':'資料儲存','sanqing:confirmed-orders':'工單背景確認','sanqing:confirmed-customers':'客戶背景確認'};
    new PerformanceObserver(list => {
      if (!state.authToken) return;
      for (const e of list.getEntries()) {
        if (!Object.hasOwn(labels,e.name)) continue;
        samples.push({name:labels[e.name],ms:Math.round(e.duration),operation:true});
        if (samples.length > 200) samples.shift();
      }
    }).observe({entryTypes:['measure']});
  }
  $('showTiming').onclick = () => {
    const slow = samples.filter(row => row.ms >= 1000);
    timingReport.textContent = [
      navigator.onLine ? '瀏覽器在線' : '目前離線',
      '本次登入最近 ' + samples.length + ' 筆操作及請求，達一秒 ' + slow.length + ' 次',
      ...slow.slice(-5).map(row => row.name + ' ' + row.ms + ' ms · ' + (row.operation ? '操作總時間' :
        row.server == null ? '缺少伺服器計時' : row.server >= row.ms * 0.6 ? '伺服器處理占多數' : '請檢查連線、排隊及傳輸')),
      '耗時最長的紀錄',
      ...[...samples].sort((a,b) => b.ms-a.ms).slice(0,8).map(({name,ms,server}) =>
        name + '　' + ms + ' ms' + (server == null ? '' : '　其中伺服器處理 ' + Math.round(server) + ' ms'))
    ].join('\n');
  };

  const number = $('historyNumber'), diff = $('historyDiff'), check = $('checkHistory');
  let generation = 0;
  const clearHistory = () => { generation++; diff.replaceChildren(); };
  number.oninput = clearHistory;
  window.addEventListener('app:auth-changed', () => { clearHistory(); number.value = ''; });
  check.onclick = async () => {
    if (!number.value.trim() || state.userRole !== 'admin' || check.disabled) return;
    clearHistory();
    const owner = generation, token = state.authToken;
    check.disabled = true;
    diff.textContent = '正在比對…';
    try {
      const data = await readApiJson('/api/admin/order-versions?number=' + encodeURIComponent(number.value.trim()),token);
      if (owner !== generation) return;
      diff.textContent = data.items.length ? '目前值 → 復原值' : '沒有可復原的差異';
      for (const item of data.items) {
        const section = document.createElement('details'), label = document.createElement('summary');
        label.textContent = new Date(item.version).toLocaleString('zh-TW',{timeZone:'Asia/Taipei'}) + '（台北）';
        section.append(label);
        for (const [field,a,b] of item.changes) {
          const line = document.createElement('p');
          line.textContent = field + '　' + (a ?? '空白') + ' → ' + (b ?? '空白');
          section.append(line);
        }
        const apply = document.createElement('button');
        apply.type = 'button'; apply.className = 'btn'; apply.textContent = '復原此版本';
        apply.onclick = async () => {
          if (owner !== generation || check.disabled || !confirm('確認復原以上欄位？系統會重新核對關聯帳款。')) return;
          check.disabled = number.disabled = true;
          try {
            await writeApiJson('/api/admin/revert-version',token,{id:data.id,expected:data.expected,version:item.version});
            if (owner === generation) { clearHistory(); diff.textContent = '已復原，請重新開啟工單核對。'; void pull(); }
          } catch (err) { if (owner === generation) diff.textContent = err.message; }
          finally { check.disabled = number.disabled = false; }
        };
        section.append(apply); diff.append(section);
      }
    } catch (err) { if (owner === generation) diff.textContent = err.message; }
    finally { check.disabled = false; }
  };
  const bin = $('recycleRows');
  let binRequest = 0;
  async function loadBin(last) {
    if (state.userRole !== 'admin') return;
    const token = state.authToken;
    const request = ++binRequest;
    const current = () => token === state.authToken && request === binRequest;
    const query = last ? '?' + new URLSearchParams({afterTick:last.deletedAt,afterId:last.id}) : '';
    bin.textContent = '查詢中…';
    try {
      const data = await readApiJson('/api/admin/deleted-orders' + query, token);
      if (!current()) return;
      bin.textContent = data.items.length ? '' : '沒有可復原的工單。';
      for (const row of data.items) {
        const line = document.createElement('p');
        line.textContent = [new Date(row.deletedAt).toLocaleString('zh-TW'),row.orderNumber,row.billingCustomer,row.status].join(' · ');
        const restore = document.createElement('button');
        restore.type = 'button'; restore.className = 'btn'; restore.textContent = '復原';
        restore.onclick = async () => {
          if (!current() || restore.disabled || !confirm('確定復原 ' + row.orderNumber + '？已完工的工單會重新核對並建立應收款。')) return;
          restore.disabled = true;
          try {
            await writeApiJson('/api/admin/recover-order',token,{id:row.id,deletedAt:row.deletedAt});
            if (current()) restore.textContent = '已復原';
          } catch (error) { if (current()) { restore.disabled = false; alert(error.message); } }
        };
        line.append(restore); bin.append(line);
      }
      if (data.more) {
        const more = document.createElement('button');
        more.type = 'button'; more.className = 'btn'; more.textContent = '下一頁';
        more.onclick = () => loadBin(data.items.at(-1)); bin.append(more);
      }
    } catch (error) { if (current()) bin.textContent = error.message; }
  }
  $('deletedOrders').onclick = () => loadBin();

  const dialog = document.createElement('dialog');
  dialog.className = 'quick-find';
  dialog.innerHTML = '<form method="dialog"><input type="search" aria-label="全站搜尋" placeholder="工號、品名、客戶、電話、地址、材料或功能"><button class="btn">關閉</button></form><div role="status"></div>';
  document.body.append(dialog);
  const input = dialog.querySelector('input'), results = dialog.lastElementChild;
  let timer, controller;
  const cancel = () => { clearTimeout(timer); controller?.abort(); results.replaceChildren(); };
  const add = (label, action) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn';
    button.textContent = label;
    button.onclick = () => { dialog.close(); action(); };
    results.append(button);
  };
  function search() {
    cancel();
    const token = state.authToken;
    const query = input.value.trim();
    for (const link of document.querySelectorAll('#dashboardView [data-target]')) {
      const view = link.dataset.target;
      if (allowed(view) && link.textContent.includes(query)) add(link.textContent.trim(), () => navigate(view));
    }
    if (!query) return;
    controller = new AbortController();
    const {signal} = controller;
    timer = setTimeout(async () => {
      const modules = [['orders','工單','orderSearch'],['customers','客戶','customerSearch'],['inventory','庫存','inventorySearch']];
      await Promise.all(modules.map(async ([entity,title,field]) => {
        const view = entity + 'View';
        if (!allowed(view)) return;
        try {
          const path = entity === 'customers' ? '/api/company-suggestions?q=' : '/api/data/' + entity + '?pageSize=5&q=';
          const data = await readApiJson(path + encodeURIComponent(query), token,{signal});
          if (signal.aborted || token !== state.authToken || !allowed(view)) return;
          for (const row of data.items) {
            const name = row.orderNumber || row.name || row.material || '';
            add([row.similar ? '相似客戶，請核對' : title,name,row.itemName,row.billingCustomer,row.address,row.category].filter(Boolean).join(' · '), () => {
              if (state.authToken !== token || !allowed(view)) return;
              if (entity === 'orders') window.dispatchEvent(new CustomEvent('app:open-order-detail',{detail:{orderId:row.id}}));
              else {
                navigate(view);
                $(field).value = name;
                $(field).dispatchEvent(new Event('input',{bubbles:true}));
              }
            });
          }
        } catch { if (!signal.aborted) results.append(title + '查詢失敗'); }
      }));
      if (!signal.aborted && !results.childNodes.length) results.textContent = '查無符合資料';
    },240);
  }
  function open() {
    if (!state.authToken || dialog.open || document.querySelector('dialog[open]')) return;
    input.value = '';
    dialog.showModal();
    input.focus();
    search();
  }
  $('quickFind').onclick = open;
  input.oninput = search;
  input.onkeydown = event => {
    if (event.key === "Escape") { event.preventDefault(); dialog.close(); }
  };
  dialog.onclose = () => { cancel(); input.hidden = false; };
  window.addEventListener('app:customer-activity', async event => {
    const customer = event.detail;
    const token = state.authToken;
    if (!customer?.id || !token || !allowed('ordersView') || !allowed('customersView') || dialog.open) return;
    cancel();
    controller = new AbortController();
    const {signal} = controller;
    input.hidden = true;
    dialog.showModal();
    results.textContent = '正在查詢往來紀錄…';
    try {
      const data = await readApiJson('/api/customer-activity?customerId=' + encodeURIComponent(customer.id), token, {signal});
      if (signal.aborted || token !== state.authToken || !dialog.open) return;
      results.textContent = customer.name + ' · 已連結 ' + data.total + ' 筆工單，最多顯示 20 筆。未連結客戶編號的舊單不列入。';
      for (const row of data.items) {
        add([row.orderNumber,row.orderDate,row.status,row.glossType,row.sheetCount && row.sheetCount + ' 張',
          row.totalPrice != null && 'NT$ ' + row.totalPrice,row.address].filter(Boolean).join(' · '), () => {
          if (token === state.authToken) window.dispatchEvent(new CustomEvent('app:open-order-detail',{detail:{orderId:row.id}}));
        });
      }
    } catch (error) { if (!signal.aborted) results.textContent = error.message; }
  });
  window.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && state.authToken) {
      event.preventDefault(); open();
    }
  });
  window.addEventListener('app:auth-changed', () => {
    binRequest++; bin.replaceChildren(); dialog.close(); cancel(); input.value = ''; samples.length = 0; timingReport.textContent = '';
  });
}
