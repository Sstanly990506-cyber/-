// Older browsers may support AbortController without AbortSignal.any/timeout.
export function requestDeadline(timeout, signal) {
  if (typeof AbortSignal.timeout === 'function' && (!signal || typeof AbortSignal.any === 'function')) {
    const deadline = AbortSignal.timeout(timeout);
    return { signal: signal ? AbortSignal.any([signal, deadline]) : deadline, dispose() {} };
  }
  const controller = new AbortController();
  const forward = () => controller.abort(signal.reason);
  if (signal?.aborted) forward();
  else signal?.addEventListener('abort', forward, { once: true });
  const timer = setTimeout(() => controller.abort(new DOMException('Request timed out', 'TimeoutError')), timeout);
  return { signal: controller.signal, dispose() {
    clearTimeout(timer);
    signal?.removeEventListener('abort', forward);
  } };
}

export async function requestApiJson(url, { timeout = 20000, signal, requireOk = false, onResponse, ...options } = {}) {
  const deadline = requestDeadline(timeout, signal);
  try {
    const response = await fetch(url, {
      cache: 'no-store', ...options,
      signal: deadline.signal,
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
  } finally {
    deadline.dispose();
  }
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
