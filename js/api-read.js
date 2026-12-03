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
    throw error;
  }
  onResponse?.(response);
  return data;
}

export function readApiJson(url, token, options = {}) {
  return requestApiJson(url, { ...options, requireOk: true, headers: { Authorization: `Bearer ${token}` } });
}

export function writeApiJson(url, token, payload, options = {}) {
  return requestApiJson(url, {
    method: 'POST', requireOk: true, ...options,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token || ''}` },
    body: JSON.stringify(payload),
  });
}
