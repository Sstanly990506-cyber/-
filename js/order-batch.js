export function batchProgress(rows, done, error) {
  const numbers = entries => entries.map(row => row.orderNumber).join('、');
  const completed = '已確認 ' + done + ' / ' + rows.length + (done ? '　' + numbers(rows.slice(0, done)) : '');
  if (!error) return completed;
  const failed = rows[done];
  const remaining = rows.slice(done + 1);
  const reason = error.conflict || error.httpStatus === 409 ? '版本衝突' : '結果未確認';
  return [completed, reason + '　' + failed.orderNumber + '。' + error.message,
    remaining.length ? '尚未送出　' + numbers(remaining) : '',
    '請重新整理並核對後，只勾選仍需處理的工單。'].filter(Boolean).join('。');
}

export function confirmPrintSelection(rows, hasPending, ask, warn) {
  if (rows.some(row => hasPending(row.id))) {
    warn('選取的工單仍在儲存，請確認完成後再列印。');
    return false;
  }
  return ask('只列印本次勾選的 ' + rows.length + ' 張工單？\n' + rows.map(row => row.orderNumber).join('、'));
}
