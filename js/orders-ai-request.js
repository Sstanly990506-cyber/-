import { requestApiJson } from './api-read.js?v=20261203-code-improvements-5';

const POLL_INTERVAL_MS = 2000;
const MAX_POLLS = 60;
const MAX_NETWORK_FAILURES = 5;

const wait = (milliseconds) => new Promise((resolve) => window.setTimeout(resolve, milliseconds));

function networkErrorMessage(error) {
  const message = String(error?.message || error || '未知錯誤');
  if (/load failed|failed to fetch|networkerror|network request failed/i.test(message)) {
    return '手機與伺服器的連線暫時中斷，請確認網路後再試。';
  }
  return message;
}

const resumeKey = 'sanqing:recognition-job';

export function getPendingRecognition(state) {
  try {
    const job = JSON.parse(sessionStorage.getItem(resumeKey) || 'null');
    if (job?.accountId !== String(state.accountId || '') || !job.recognitionId || Date.now() - job.startedAt > 24 * 60 * 60 * 1000) return null;
    return job;
  } catch { return null; }
}

function rememberRecognition(state, recognitionId) {
  try { sessionStorage.setItem(resumeKey, JSON.stringify({ accountId: String(state.accountId || ''), recognitionId, startedAt: Date.now() })); } catch {}
}

export function clearRecognition(state, recognitionId) {
  try {
    if (getPendingRecognition(state)?.recognitionId === recognitionId) sessionStorage.removeItem(resumeKey);
  } catch {}
}

export async function requestOrderRecognition(state, image, onProgress = () => {}, signal, customerHint = '', resume = null) {
  const token = state.authToken;
  const deadline = Date.now() + 120000;
  const checkCurrent = () => {
    if (signal?.aborted) throw signal.reason ?? new DOMException('辨識已取消', 'AbortError');
    if (token !== state.authToken) throw new DOMException('辨識已取消', 'AbortError');
    if (Date.now() >= deadline) throw new Error('AI 辨識逾時，可稍後按「繼續辨識」查詢。');
  };
  const request = async (url, options) => {
    checkCurrent();
    const timeout = Math.max(1, Math.min(20000, deadline - Date.now()));
    const data = await requestApiJson(url, { ...options, signal, timeout, requireOk: true });
    checkCurrent();
    return data;
  };
  let started = resume;
  try {
    if (!started) started = await request('/api/orders/recognize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.authToken || ''}` },
      body: JSON.stringify({ image, glossOptions: state.glossOptions, precision: true, customerHint }),
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error(networkErrorMessage(error));
  }
  const job = started;
  if (job.order) return job.order;
  const recognitionId = String(job.recognitionId || '');
  if (!job.pending || !recognitionId) throw new Error('伺服器沒有建立 AI 辨識工作，請重新嘗試。');

  rememberRecognition(state, recognitionId);
  let networkFailures = 0;
  for (let attempt = 0; attempt < MAX_POLLS; attempt += 1) {
    onProgress(`AI 正在辨識工單，已等待 ${attempt * 2} 秒…`);
    await wait(POLL_INTERVAL_MS);
    checkCurrent();
    let data;
    try {
      data = await request(`/api/orders/recognize/status?id=${encodeURIComponent(recognitionId)}`, {
        headers: { Authorization: `Bearer ${state.authToken || ''}` },
        cache: 'no-store',
      });
    } catch (error) {
      checkCurrent();
      if (!['TypeError', 'TimeoutError'].includes(error.name)) throw error;
      networkFailures += 1;
      if (networkFailures >= MAX_NETWORK_FAILURES) throw new Error(`${networkErrorMessage(error)} 可稍後按「繼續辨識」查詢。`);
      onProgress(`手機網路短暫中斷，正在重新連線（${networkFailures}/${MAX_NETWORK_FAILURES}）…`);
      continue;
    }
    networkFailures = 0;
    if (data.pending) continue;
    if (data.order) return data.order;
    throw new Error('AI 已結束，但沒有可用的工單資料。');
  }
  throw new Error('AI 辨識超過 2 分鐘仍未完成，可稍後按「繼續辨識」查詢。');
}
