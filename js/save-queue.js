// Persist only encrypted, explicitly submitted operations. Pending rows never
// enter the business arrays used for billing, dispatch or global saveState().
import { readApiJson, requestApiJson } from './api-read.js';

const labels = { orders: '工單', customers: '客戶', inventory: '庫存' };
const recordName = item => item.orderNumber || item.name || item.material || item.billingCustomer || '自動編號';
const encoder = new TextEncoder();
const encode = value => encoder.encode(value);
const hex = bytes => Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, '0')).join('');
const timeout = ms => new Promise(resolve => setTimeout(resolve, ms));

function openDatabase() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('sanqing-saves-v1', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('pending');
    let failed = false;
    const fail = error => { failed = true; reject(error); };
    request.onerror = () => fail(request.error);
    request.onblocked = () => fail(new Error('本機儲存空間忙碌'));
    request.onsuccess = () => { if (failed) request.result.close(); else resolve(request.result); };
  });
}

function transact(db, fn, mode = 'readwrite') {
  return new Promise((resolve, reject) => {
    const tx = db.transaction('pending', mode);
    const request = fn(tx.objectStore('pending'));
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = () => reject(tx.error || request.error);
  });
}

function button(text, action) {
  const el = document.createElement('button');
  el.type = 'button';
  el.className = 'btn small';
  el.textContent = text;
  el.onclick = action;
  return el;
}

export function startSaveQueue(state, credentials, refresh, pull) {
  state.outbox?.stop();
  state.outbox = null;
  if (!credentials || credentials.ownerId !== String(state.accountId) ||
      !globalThis.indexedDB || !globalThis.crypto?.subtle || !crypto.randomUUID || !globalThis.structuredClone || !navigator.locks) return;
  const owner = state.accountId;
  const jobs = new Map();
  let db, key, generationClosed = false, unreadable = false;
  const current = () => !generationClosed && state.accountId === owner && !!state.authToken;
  const tray = document.createElement('dialog');
  tray.className = 'save-tray';
  const badge = button('', () => tray.showModal());
  badge.id = 'pendingSaveBadge';
  badge.hidden = true;
  badge.setAttribute('aria-live', 'polite');
  document.body.append(badge, tray);
  const list = entity => [...jobs.values()].filter(j => j.entity === entity);
  const name = job => labels[job.entity] + ' · ' + recordName(job.row);
  const busy = job => job.status === '儲存中' || job.status === '核對中';

  function paint() {
    if (!current()) return;
    const issues = [...jobs.values()].filter(j => !busy(j)).length;
    badge.hidden = !jobs.size && !unreadable;
    badge.textContent = unreadable ? '有資料無法解密' : issues ? '待核對 ' + issues + ' 筆' : '儲存中 ' + jobs.size + ' 筆';
    if (!jobs.size && !unreadable) tray.close();
    const heading = document.createElement('h3');
    heading.textContent = '本機待儲存資料';
    tray.replaceChildren(heading, button('關閉', () => tray.close()));
    if (unreadable) tray.append('本機資料無法讀取，請保留瀏覽器資料並聯絡管理員。');
    for (const job of jobs.values()) {
      const entry = document.createElement('section');
      const title = document.createElement('p');
      title.textContent = name(job) + ' ｜ ' + job.status;
      entry.append(title);
      if (!busy(job)) {
        const fields = document.createElement('pre');
        fields.textContent = JSON.stringify({本機:job.row, 伺服器:job.remote}, null, 2);
        const details = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = '查看及比對內容';
        details.append(summary, fields);
        entry.append(details, button('核對並重試', () => resume(job, true)));
        entry.append(button('移除本機待辦', async () => {
          if (!current() || busy(job) || !confirm('確認已核對並另存需要的內容？移除後將停止補送，不會刪除伺服器資料。')) return;
          try { await remove(job); } catch { alert('移除失敗，請重試。'); }
        }));
      }
      tray.append(entry);
    }
  }

  function stop() {
    generationClosed = true;
    db?.close();
    jobs.clear();
    badge.remove();
    tray.remove();
    window.removeEventListener('online', resumeAll);
    window.removeEventListener('app:auth-changed', authChanged);
  }
  function authChanged() { if (!current()) stop(); }
  window.addEventListener('app:auth-changed', authChanged);
  window.addEventListener('online', resumeAll);

  async function remove(job) {
    if (!current()) return;
    // Another tab can finish a task and create a newer one for the same row.
    await transact(db, store => {
      const get = store.get(job.slot);
      get.onsuccess = () => { if (get.result?.op === job.op) store.delete(job.slot); };
      return get;
    });
    if (jobs.get(job.slot) === job) jobs.delete(job.slot);
    paint();
    refreshJob(job);
  }

  function refreshJob(job) {
    if (current()) refresh(new Set([job.entity === 'inventory' ? 'inventoryItems' : job.entity]));
  }

  async function problem(job, error) {
    if (!current() || jobs.get(job.slot) !== job) return;
    if (error.conflict || (error.httpStatus >= 400 && error.httpStatus < 500)) {
      job.manual = true;
      await transact(db, store => {
        const get = store.get(job.slot);
        get.onsuccess = () => {
          if (get.result?.op === job.op) store.put({...get.result, manual:true}, job.slot);
        };
        return get;
      }).catch(() => { unreadable = true; paint(); });
    }
    if (!current() || jobs.get(job.slot) !== job) return;
    job.status = !navigator.onLine ? '離線待補送' : error.conflict || error.httpStatus === 409
      ? '資料衝突，請比對' : '待核對 · ' + error.message;
    paint();
    refreshJob(job);
  }

  async function resume(job, explicitRetry = false) {
    if (!current() || busy(job) || jobs.get(job.slot) !== job) return;
    job.status = '核對中';
    paint();
    try {
      await navigator.locks.request(job.slot, async () => {
        if (!current()) return;
        try {
          const saved = await transact(db, s => s.get(job.slot), 'readonly');
          if (!current()) return;
          if (saved?.op !== job.op) {
            if (jobs.get(job.slot) === job) jobs.delete(job.slot);
            paint(); refreshJob(job); await pull(); return;
          }
          // Another tab may have marked this task for manual review while
          // this tab was waiting for the same per-record lock.
          if (saved.manual && !explicitRetry) {
            job.manual = true;
            job.status = '請手動核對';
            paint(); refreshJob(job); return;
          }
          const {entity, row, expected, op} = job;
          const token = state.authToken;
          const {item} = await readApiJson('/api/save-check?' + new URLSearchParams({entity, id:row.id}), token);
          if (!current()) return;
          job.remote = item;
          if (item?._saveOperation !== op) {
            if ((item?._updatedAt || 0) !== expected) throw Object.assign(new Error('資料已更新'), {conflict:true});
            const body = {...row, _expectedVersion:expected, _operationId:op};
            if (entity === 'orders' && expected) delete body.sortOrder;
            const result = await requestApiJson('/api/data/' + entity + '/' + encodeURIComponent(row.id), {
              method:'PUT', requireOk:true, headers:{Authorization:'Bearer ' + token, 'Content-Type':'application/json'},
              body:JSON.stringify(body),
            });
            if (result.id !== row.id || !Number.isSafeInteger(result.updatedAt) || result.updatedAt <= expected) throw new Error('未能確認儲存結果');
          }
          await remove(job);
          if (current()) await pull();
        } catch (error) {
          // Persist a definite conflict before releasing the shared lock.
          if (current()) await problem(job, error);
        }
      });
    } catch (error) { if (current()) await problem(job, error); }
  }

  async function resumeAll() {
    for (const job of [...jobs.values()]) {
      if (!current() || !navigator.onLine) return;
      if (!job.manual) await resume(job);
    }
  }

  async function initialize() {
    const raw = credentials.key.replace(/-/g, '+').replace(/_/g, '/');
    key = await crypto.subtle.importKey('raw', Uint8Array.from(atob(raw), c => c.charCodeAt(0)), 'AES-GCM', false, ['encrypt','decrypt']);
    const prefix = hex(await crypto.subtle.digest('SHA-256', encode(String(owner)))) + ':';
    db = await openDatabase();
    if (!current()) { db.close(); return false; }
    const rows = await transact(db, s => s.getAll(IDBKeyRange.bound(prefix, prefix + '\uffff')), 'readonly');
    for (const {slot, op, iv, data, manual} of rows) {
      if (!current()) return false;
      try {
        const bytes = await crypto.subtle.decrypt({name:'AES-GCM', iv, additionalData:encode(slot + op)}, key, data);
        const job = JSON.parse(new TextDecoder().decode(bytes));
        if (credentials.entities.includes(job.entity)) jobs.set(slot, {...job, slot, op, manual, detached:true, status:manual ? '請手動核對' : '等待核對'});
      } catch { unreadable = true; }
    }
    paint();
    if (jobs.size) { refresh(new Set(['orders', 'inventoryItems', 'customers'])); void resumeAll(); }
    return prefix;
  }
  const ready = initialize().catch(() => {
    if (current()) { unreadable = true; paint(); }
    db?.close();
    return false;
  });

  async function submit(entity, row, expected, send, canDetach = () => true) {
    if (!current()) throw new Error('登入已變更');
    if (!credentials.entities.includes(entity)) return send(row);
    const prefix = await Promise.race([ready, timeout(500)]);
    if (!current()) throw new Error('登入已變更');
    if (prefix === undefined) throw new Error('本機待辦仍在讀取，請保留表單並稍後重試。');
    if (!prefix || unreadable) throw new Error('無法確認本機待辦，請保留表單及瀏覽器資料，重新登入或聯絡管理員。');
    const slot = prefix + hex(await crypto.subtle.digest('SHA-256', encode(entity + ':' + row.id)));
    const op = crypto.randomUUID();
    const job = {entity, row:structuredClone(row), expected, slot, op, status:'儲存中'};
    const unique = String(row.orderNumber || row.name || row.material || '').trim().toLowerCase();
    if (jobs.has(slot) || (unique && list(entity).some(j => recordName(j.row).trim().toLowerCase() === unique)))
      throw new Error('已有相同資料待儲存，請先核對待辦。');
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const data = await crypto.subtle.encrypt({name:'AES-GCM', iv, additionalData:encode(slot + op)}, key, encode(JSON.stringify({entity,row,expected})));
    if (!current()) throw new Error('登入已變更');
    try { await transact(db, s => s.add({slot, op, iv, data}, slot)); }
    catch (error) { throw new Error(error.name === 'ConstraintError' ? '此筆資料仍有待辦，請重新整理核對。' : '裝置無法保存待辦，請保留表單。'); }
    if (!current()) throw new Error('登入已變更，資料已加密保存');
    jobs.set(slot, job);
    paint();
    if (!navigator.onLine && canDetach()) {
      job.detached = true;
      await problem(job, new Error('離線待補送'));
      return {pending:true};
    }
    async function rejectJob(error) {
      // Do not detach while cleaning up a definitive foreground rejection.
      job.rejected = true;
      if (!current()) return;
      if (!job.detached && ([400,403,409].includes(error.httpStatus) || error.conflict)) await remove(job);
      else await problem(job, error);
    }
    const work = navigator.locks.request(slot, async () => {
      try {
        if (!current()) throw new Error('登入已變更');
        const saved = await transact(db, s => s.get(slot), 'readonly');
        if (!current()) throw new Error('登入已變更');
        if (saved?.op !== op) {
          await remove(job);
          throw new Error('待辦已由其他分頁處理，請核對資料。');
        }
        if (saved.manual) {
          job.manual = true;
          throw new Error('待辦需要手動核對。');
        }
        const start = performance.now();
        const result = await send({...row, _operationId:op});
        const metric = 'sanqing:confirmed-' + entity;
        performance.clearMeasures(metric);
        performance.measure(metric, {start, end:performance.now()});
        if (!result) throw new Error('請核對儲存結果');
        await remove(job);
        return result;
      } catch (error) {
        await rejectJob(error);
        throw error;
      }
    }).catch(async error => {
      if (!job.rejected) await rejectJob(error);
      if (!job.detached) throw error;
      if (current() && !job.manual && navigator.onLine && !error.httpStatus && !error.conflict) void resume(job);
    });
    const pending = {};
    const result = await Promise.race([work, timeout(140).then(() => pending)]);
    if (result !== pending) return result;
    if (job.rejected || !current() || !canDetach()) return work;
    job.detached = true;
    return {pending:true};
  }

  state.outbox = {submit, list, stop,
    confirmed: async (entity, id) => {
      const job = list(entity).find(j => j.row.id === id);
      if (job && !busy(job)) await remove(job);
    },
    open:() => tray.showModal(),
    has:(entity,id) => list(entity).some(j => j.row.id === id)};
}
