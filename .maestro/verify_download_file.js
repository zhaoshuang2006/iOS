// 从「Saved to <path>」文案取出设备路径，经本机校验服务用 adb 确认文件真实存在。
var raw = String(maestro.copiedText || '').replace(/\s+/g, ' ').trim();
var match = raw.match(/Saved to\s+(.+)$/i);
if (!match) {
  throw new Error('无法解析下载路径: ' + raw);
}
var path = match[1].trim();
if (path.charAt(0) !== '/') {
  throw new Error('下载路径不是绝对路径: ' + path);
}
// 新文案是 Saved to /Download/Clipto/...，设备上的实际路径在 /sdcard 下。
if (path.indexOf('/Download/') === 0) {
  path = '/sdcard' + path;
}
output.downloadPath = path;
console.log('downloadPath=' + path);
// 累计本脚本所有下载路径，末尾清理 runFlow 会整批删除。
var bag = String(output.downloadPaths || '|');
if (bag.indexOf('|' + path + '|') < 0) {
  output.downloadPaths = bag + path + '|';
}
console.log('downloadPaths=' + output.downloadPaths);

var response = http.get('http://127.0.0.1:8767/verify?path=' + encodeURIComponent(path));
var payload = {};
try {
  payload = JSON.parse(response.body);
} catch (e) {
  throw new Error('下载文件校验服务无响应，请确认 run-maestro 已启动 verify_download_file.py: ' + response.body);
}
if (!response.ok || !payload.ok) {
  throw new Error('设备上未找到有效下载文件: ' + (payload.detail || response.body) + ' path=' + path);
}
output.downloadBytes = Number(payload.bytes || 0);
output.downloadFileExists = true;
console.log('downloadBytes=' + output.downloadBytes);
