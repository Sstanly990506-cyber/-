// Keep the same message and provider retry key until all requested groups accept it.
import { createBusyAction } from './busy-action.js';

const retryLifetime = 23 * 3600000;
const encode = bytes => btoa(Array.from(bytes, byte => String.fromCharCode(byte)).join(''));
const decode = value => Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')), char => char.charCodeAt(0));

async function retryStorage(accountId, token, action) {
  if (!accountId || !globalThis.crypto?.subtle) return null;
  const name = `sanqing-line-push:${accountId}:${action}`;
  const response = await fetch('/api/line/push-key', {
    headers: { Authorization: `Bearer ${token}` }, cache: 'no-store', signal: AbortSignal.timeout(3000),
  });
  if (!response.ok) throw new Error('無法開啟 LINE 重試資料。');
  const data = await response.json();
  if (String(data.ownerId) !== String(accountId)) throw new Error('登入已變更。');
  const key = await crypto.subtle.importKey('raw', decode(data.key), 'AES-GCM', false, ['encrypt', 'decrypt']);
  const additionalData = new TextEncoder().encode(name);
  return {
    async read() {
      const saved = JSON.parse(sessionStorage.getItem(name));
      if (!saved) return null;
      const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: decode(saved.iv), additionalData }, key, decode(saved.data));
      return JSON.parse(new TextDecoder().decode(plain));
    },
    async write(value) {
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const plaintext = new TextEncoder().encode(JSON.stringify(value));
      const encrypted = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData }, key, plaintext);
      sessionStorage.setItem(name, JSON.stringify({ iv: encode(iv), data: encode(new Uint8Array(encrypted)) }));
    },
    clear() { sessionStorage.removeItem(name); },
  };
}

export function bindLinePush(button, state, buildMessage, onSuccess) {
  if (!button) return;
  const run = createBusyAction();
  let pending;
  button.addEventListener('click', () => run({button, task: async () => {
    const token = state.authToken;
    const owner = state.accountId;
    const current = () => owner === state.accountId && token === state.authToken;
    try {
      if (pending && owner !== pending.owner) pending = null;
      let vault;
      try { vault = await retryStorage(owner, token, button.id); }
      catch {
        if (!pending && owner && sessionStorage.getItem(`sanqing-line-push:${owner}:${button.id}`)) {
          throw new Error('上次推播還待確認，請稍後再試。');
        }
      }
      if (!current()) return;
      const saved = pending || await vault?.read();
      if (!current()) return;
      if (saved && Date.now() - saved.started >= retryLifetime) {
        vault?.clear();
        pending = null;
        alert('上次推播已超過可重試時間，請先到 LINE 核對送達情況。');
        return;
      }
      if (saved && !window.confirm('要重試上次尚未確認送達的 LINE 提醒嗎？')) return;
      pending = saved || {owner, started: Date.now(), body: { manual: true, message: buildMessage(), requestId: crypto.randomUUID() }};
      await vault?.write(pending);
      if (!current()) return;
      const response = await fetch('/api/line/push', {
        method:'POST', headers:{'Content-Type':'application/json', Authorization:`Bearer ${token}`},
        body:JSON.stringify(pending.body),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      if (!current()) return;
      const unavailable = data.unavailable?.length ? ` ${data.unavailable.length} 個聊天室已離開原推播範圍。` : '';
      if (data.failed?.length) {
        pending.body.destinations = data.failed.map(item => item.id);
        await vault?.write(pending);
        if (!current()) return;
        alert(`本次已由 LINE 接收 ${data.sent} 個對象，${data.failed.length} 個待重試。${unavailable}`);
      } else if (data.ok) {
        vault?.clear();
        pending = null;
        alert(`LINE 已接收 ${data.accepted ?? data.sent} 個對象的推播。${unavailable}`);
        await onSuccess?.();
      } else throw new Error('無法確認推播結果');
    } catch (error) {
      if (current()) alert(`LINE 傳送未完成：${error.message}`);
    }
  }}));
}
