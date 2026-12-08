import { $ } from './shared.js?v=20261203-code-improvements-4';
import { enhanceOrderImage } from './orders-ai-image.js?v=20261203-code-improvements-4';

export const AI_RECOGNITION_FIELDS = {
  orderNumber: { input: 'orderNumber', label: '工單編號' },
  itemName: { input: 'orderItemName', label: '品名' },
  orderDate: { input: 'orderDate', label: '交貨日期' },
  billingCustomer: { input: 'billingCustomerInput', label: '客人' },
  upstream: { input: 'upstreamInput', label: '上游客戶' },
  downstream: { input: 'downstreamInput', label: '下游客戶' },
  address: { input: 'orderAddress', label: '送貨地址' },
  sheetCountText: { input: 'sheetCountText', label: '數量說明' },
  sheetCount: { input: 'sheetCount', label: '計算張數' },
  sizeLength: { input: 'sizeLength', label: '天' },
  sizeWidth: { input: 'sizeWidth', label: '地' },
  sizeUnit: { input: 'sizeUnit', label: '單位' },
  glossType: { input: 'glossType', label: '上光種類' },
};

export function refreshPhotoFieldReview() {
  const { photoAddress, masterAddress, invalidPhotoDate } = $('orderForm').dataset;
  const addressConflict = !!photoAddress;
  $('orderAddress').setCustomValidity(addressConflict ? '請先核對這次的送貨地址。' : '');
  $('photoAddressReview').classList.toggle('hidden', !addressConflict);
  $('photoAddressPrompt').textContent = masterAddress
    ? '照片和客戶主檔的送貨地址不同。請選擇本次送貨地址，或直接編輯地址欄位。'
    : '下游客戶已變更。請核對照片上的送貨地址，或直接編輯地址欄位。';
  $('usePhotoAddress').textContent = addressConflict ? `照片地址：${photoAddress}` : '';
  $('useMasterAddress').hidden = !masterAddress;
  $('useMasterAddress').textContent = masterAddress ? `客戶主檔：${masterAddress}` : '';
  const date = $('orderDate');
  date.setCustomValidity(invalidPhotoDate ? '請核對交貨日期，或確認目前欄位。' : '');
  $('keepReviewedDate').classList.toggle('hidden', !invalidPhotoDate);
  $('keepReviewedDate').textContent = invalidPhotoDate ? (date.value ? `確認交貨日期為 ${date.value}` : '交貨日期待確認，先留空') : '';
  $('photoDateWarning').textContent = invalidPhotoDate ? `照片日期「${invalidPhotoDate}」無法辨識為有效日期，請核對交貨日期。` : '';
}

export function resetPhotoFieldReview() {
  const data = $('orderForm').dataset;
  delete data.photoAddress;
  delete data.masterAddress;
  delete data.invalidPhotoDate;
  refreshPhotoFieldReview();
}

export function bindPhotoFieldReview() {
  const data = $('orderForm').dataset;
  const input = $('orderAddress');
  $('downstreamInput').addEventListener('input', () => {
    if (!data.photoAddress) return;
    delete data.masterAddress;
    refreshPhotoFieldReview();
  });
  for (const [id, key] of [['usePhotoAddress', 'photoAddress'], ['useMasterAddress', 'masterAddress']]) {
    $(id).addEventListener('click', () => {
      input.value = data[key];
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
  }
  input.addEventListener('input', () => {
    delete data.photoAddress;
    delete data.masterAddress;
    input.classList.remove('ai-review-required');
    refreshPhotoFieldReview();
  });
  $('keepReviewedDate').addEventListener('click', () => {
    $('orderDate').dispatchEvent(new Event('input', { bubbles: true }));
  });
  $('orderDate').addEventListener('input', () => {
    delete data.invalidPhotoDate;
    refreshPhotoFieldReview();
  });
  $('orderForm').addEventListener('order:draft-restored', refreshPhotoFieldReview);
}

export function clearAiRecognitionReview() {
  const container = $('aiRecognitionReview');
  if (!container) return;
  container.replaceChildren();
  container.classList.add('hidden');
}

export function renderAiRecognitionReview(order = {}) {
  const container = $('aiRecognitionReview');
  if (!container) return;
  const confidence = order.fieldConfidence && typeof order.fieldConfidence === 'object' ? order.fieldConfidence : {};
  const requested = Array.isArray(order.reviewFields) ? order.reviewFields : [];
  const reviewFields = [...new Set(requested.filter((field) => AI_RECOGNITION_FIELDS[field]))];
  const candidates = order.customerCandidates && typeof order.customerCandidates === 'object' ? order.customerCandidates : {};
  if (!reviewFields.length && !Object.keys(candidates).length) {
    clearAiRecognitionReview();
    return;
  }
  container.replaceChildren();
  const title = document.createElement('strong');
  title.textContent = '請確認以下欄位，系統沒有直接替你猜。';
  container.append(title);
  reviewFields.forEach((field) => {
    const meta = AI_RECOGNITION_FIELDS[field];
    const row = document.createElement('div');
    row.className = 'ai-review-item';
    const detail = document.createElement('span');
    const percentage = Math.round(Number(confidence[field] || 0) * 100);
    detail.textContent = `${meta.label}${percentage ? `（辨識信心 ${percentage}%）` : ''}`;
    row.append(detail);
    (Array.isArray(candidates[field]) ? candidates[field] : []).forEach((name) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn secondary';
      button.dataset.aiCandidateField = field;
      button.dataset.aiCandidateValue = String(name);
      button.textContent = `改用：${name}`;
      row.append(button);
    });
    container.append(row);
  });
  container.classList.remove('hidden');
}

export async function prepareOrderImage(file) {
  if (!file || !['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) throw new Error('請選擇 JPEG、PNG 或 WebP 圖片。');
  if (file.size > 12 * 1024 * 1024) throw new Error('原始圖片不可超過 12 MB。');
  if (typeof Worker === 'function' && typeof OffscreenCanvas === 'function') {
    try { return await prepareInWorker(file); }
    catch { /* The main-thread path supports browsers without worker canvas capabilities. */ }
  }
  const source = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('無法讀取圖片。'));
    reader.readAsDataURL(file);
  });
  const image = await new Promise((resolve, reject) => {
    const value = new Image();
    value.onload = () => resolve(value);
    value.onerror = () => reject(new Error('圖片格式無法解析。'));
    value.src = source;
  });
  return enhanceOrderImage(image, () => document.createElement('canvas'), (canvas, quality) => canvas.toDataURL('image/jpeg', quality));
}

async function prepareInWorker(file) {
  const worker = new Worker(new URL('./orders-ai-worker.js?v=20261203-code-improvements-4', import.meta.url), { type: 'module' });
  let timeout;
  try {
    return await new Promise((resolve, reject) => {
      timeout = setTimeout(() => reject(new Error('圖片處理逾時。')), 8000);
      worker.onmessage = ({ data }) => data.image ? resolve(data.image) : reject(new Error(data.error));
      worker.onerror = reject;
      worker.postMessage(file);
    });
  } finally {
    clearTimeout(timeout);
    worker.terminate();
  }
}
