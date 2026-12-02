// Keep the same message and provider retry key until all requested groups accept it.
import { createBusyAction } from './busy-action.js';

export function bindLinePush(button, state, buildMessage, onSuccess) {
  if (!button) return;
  const run = createBusyAction();
  let pending;
  button.addEventListener('click', () => run({button, task: async () => {
    const token = state.authToken;
    if (pending && (token !== pending.token || Date.now() - pending.started >= 23 * 3600000)) pending = null;
    if (pending && !window.confirm('要重試上次尚未確認送達的 LINE 提醒嗎？')) return;
    try {
      pending ||= {token, started: Date.now(), body: { manual: true, message: buildMessage(), requestId: crypto.randomUUID() }};
      const response = await fetch('/api/line/push', {
        method:'POST', headers:{'Content-Type':'application/json', Authorization:`Bearer ${token}`},
        body:JSON.stringify(pending.body),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      if (state.authToken !== token) { pending = null; return; }
      const unavailable = data.unavailable?.length ? ` ${data.unavailable.length} 個聊天室已離開原推播範圍。` : '';
      if (data.failed?.length) {
        pending.body.destinations = data.failed.map(item => item.id);
        alert(`本次已由 LINE 接收 ${data.sent} 個對象，${data.failed.length} 個待重試。${unavailable}`);
      } else if (data.ok) {
        pending = null;
        alert(`LINE 已接收 ${data.sent} 個對象的推播。${unavailable}`);
        await onSuccess?.();
      } else throw new Error('無法確認推播結果');
    } catch (error) {
      if (state.authToken === token) alert(`LINE 傳送未完成：${error.message}`);
    }
  }}));
}
