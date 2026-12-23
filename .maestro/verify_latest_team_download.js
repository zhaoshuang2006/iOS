// 系统「打开方式」抢走 Download complete 时：按后缀取最新团队周会下载文件并校验。
var ext = String((typeof EXT !== 'undefined' && EXT) ? EXT : (output.downloadExpectExt || '')).trim();
if (!ext) {
  throw new Error('verify_latest_team_download 需要 EXT / output.downloadExpectExt');
}
var response = http.get('http://127.0.0.1:8767/latest_team_download?ext=' + encodeURIComponent(ext));
var payload = {};
try {
  payload = JSON.parse(response.body);
} catch (e) {
  throw new Error('latest_team_download 服务无响应: ' + response.body);
}
if (!response.ok || !payload.ok) {
  throw new Error('未找到最新团队周会下载: ' + (payload.detail || response.body) + ' ext=' + ext);
}
var path = String(payload.path || '');
var bytes = Number(payload.bytes || 0);
if (!path || bytes <= 0) {
  throw new Error('最新下载无效: path=' + path + ' bytes=' + bytes);
}
output.downloadPath = path;
output.downloadBytes = bytes;
output.downloadFileExists = true;
var bag = String(output.downloadPaths || '|');
if (bag.indexOf('|' + path + '|') < 0) {
  output.downloadPaths = bag + path + '|';
}
console.log('latestDownloadPath=' + path + ' bytes=' + bytes);
