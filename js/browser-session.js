const REMEMBER_MARKER_KEY = 'sanqingRememberEnabled';
function rememberMarker() {
  try { return localStorage.getItem(REMEMBER_MARKER_KEY) === '1'; } catch { return null; }
}
function setRememberMarker(value) {
  try {
    if (value) localStorage.setItem(REMEMBER_MARKER_KEY, '1');
    else localStorage.removeItem(REMEMBER_MARKER_KEY);
    return true;
  } catch { return false; }
}
const LOGOUT_PENDING_KEY = 'sanqingLogoutPending';
function logoutPending() {
  try { return localStorage.getItem(LOGOUT_PENDING_KEY) === '1'; } catch { return false; }
}
function setLogoutPending(value) {
  try {
    if (value) localStorage.setItem(LOGOUT_PENDING_KEY, '1');
    else localStorage.removeItem(LOGOUT_PENDING_KEY);
    return true;
  } catch { return false; }
}

async function rememberedSessionRequest(action, token = '') {
  const isRestore = action === 'restore' || action === 'restore?verify=1';
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch(`/api/session/${action}`, {
      method: isRestore ? 'GET' : 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: isRestore ? {} : { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      ...(isRestore ? {} : { body: '{}' }), signal: controller.signal,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      const error = new Error(data.error || `HTTP ${response.status}`); error.status = response.status; throw error;
    }
    return data;
  } finally { window.clearTimeout(timer); }
}


// Read the remembered session while the UI downloads. Never restore during
// interrupted logout or reuse a response after a cross-tab session change.
let pendingRestore;
export function startSessionRestore() {
  if (logoutPending() || rememberMarker() !== true) return false;
  const invalidate = event => {
    if (!event.key || [REMEMBER_MARKER_KEY, LOGOUT_PENDING_KEY].includes(event.key)) pendingRestore = null;
  };
  window.addEventListener('storage', invalidate);
  pendingRestore = rememberedSessionRequest('restore');
  pendingRestore.catch(() => {}); // the login handler consumes any error later
  return true;
}

export async function takeSessionRestore() {
  const request = pendingRestore;
  if (!request) return rememberedSessionRequest('restore');
  try {
    const result = await request;
    if (pendingRestore !== request || logoutPending() || rememberMarker() !== true) throw new Error('登入狀態已變更');
    return result;
  } finally {
    pendingRestore = null;
  }
}

export { rememberMarker, setRememberMarker, logoutPending, setLogoutPending, rememberedSessionRequest };
