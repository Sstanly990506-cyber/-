// Authenticated list and summary reads use a deadline and bypass browser caches.
export async function readApiJson(url, token, { timeout = 20000, signal } = {}) {
  const deadline = AbortSignal.timeout(timeout);
  const response = await fetch(url, {
    headers: { Authorization: `Bearer ${token}` },
    cache: 'no-store',
    signal: signal ? AbortSignal.any([signal, deadline]) : deadline,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data?.ok) throw new Error(data?.error || `HTTP ${response.status}`);
  return data;
}
