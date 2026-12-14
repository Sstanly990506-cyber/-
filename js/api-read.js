export async function requestApiJson(url, { timeout = 20000, signal, requireOk = false, onResponse, ...options } = {}) {
  const deadline = AbortSignal.timeout(timeout);
  const response = await fetch(url, {
    cache: 'no-store', ...options,
    signal: signal ? AbortSignal.any([signal, deadline]) : deadline,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || (requireOk && !data?.ok)) {
    const error = new Error(data?.error || `HTTP ${response.status}`);
    error.httpStatus = response.status;
    error.conflict = !!data?.conflict;
    error.duplicateOrderNumber = response.status === 409 && data?.duplicateOrderNumber === true;
    error.financeLocked = !!data?.financeLocked;
    error.approvalScope = response.status === 403 && data?.adminApprovalRequired === true ? data.approvalScope : null;
    throw error;
  }
  onResponse?.(response);
  return data;
}

let approvalDialogOpen = false;
function askAdminPassword() {
  if (approvalDialogOpen) return Promise.reject(new Error('請先完成正在進行的管理員驗證。'));
  return new Promise((resolve, reject) => {
    approvalDialogOpen = true;
    const dialog = document.createElement('dialog');
    dialog.dataset.adminApproval = 'true';
    dialog.setAttribute('aria-label', '管理員二次驗證');
    dialog.style.cssText = 'max-width:min(90vw,400px);padding:24px;border-radius:12px;border:1px solid #888';
    const form = document.createElement('form');
    form.innerHTML = '<h3>管理員二次驗證</h3><p>此操作具較高風險。請再次輸入目前管理員帳號的密碼。</p><label>管理員密碼 <input type="password" autocomplete="current-password" required aria-label="管理員密碼"></label><div style="display:flex;gap:8px;margin-top:16px"><button type="submit">驗證並繼續</button><button type="button" data-cancel>取消</button></div>';
    const password = form.querySelector('input');
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      approvalDialogOpen = false;
      password.value = '';
      window.removeEventListener('app:auth-changed', cancel);
      dialog.close();
      dialog.remove();
      if (value) resolve(value);
      else reject(new Error('已取消管理員驗證。'));
    };
    const cancel = () => finish('');
    form.addEventListener('submit', event => { event.preventDefault(); finish(password.value); });
    form.querySelector('[data-cancel]').addEventListener('click', cancel);
    dialog.addEventListener('cancel', event => { event.preventDefault(); cancel(); });
    window.addEventListener('app:auth-changed', cancel);
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();
    password.focus();
  });
}

async function approvedRequest(url, token, options) {
  try { return await requestApiJson(url, options); }
  catch (error) {
    if (!error.approvalScope || !token || typeof document === 'undefined') throw error;
    let changed = false;
    const markChanged = () => { changed = true; };
    window.addEventListener('app:auth-changed', markChanged);
    try {
      const password = await askAdminPassword();
      if (changed) throw new Error('登入狀態已變更。');
      const result = await requestApiJson('/api/users', {
        method: 'POST', requireOk: true,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ action: 'verify_admin_password', scope: error.approvalScope, password }),
      });
      if (changed) throw new Error('登入狀態已變更。');
      return await requestApiJson(url, { ...options, headers: { ...options.headers, 'X-Sanqing-Approval': result.approval } });
    } finally { window.removeEventListener('app:auth-changed', markChanged); }
  }
}

export function readApiJson(url, token, options = {}) {
  return approvedRequest(url, token, { ...options, requireOk: true, headers: { Authorization: `Bearer ${token}` } });
}

export function writeApiJson(url, token, payload, options = {}) {
  return approvedRequest(url, token, {
    method: 'POST', requireOk: true, ...options,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token || ''}` },
    body: JSON.stringify(payload),
  });
}
