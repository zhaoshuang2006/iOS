// 若当前是 Download Failed 弹窗，把文案抛出，避免空等 Download complete。
var t = (typeof maestro !== 'undefined' && maestro.copiedText) ? String(maestro.copiedText) : '';
if (!t) {
  t = 'Download Failed (no detail copied)';
}
throw new Error('Download Failed: ' + t);
