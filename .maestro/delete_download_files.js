// 删除本脚本校验阶段累计的全部下载文件（仅限手机 Download/ 目录）。
var bag = String(output.downloadPaths || '').trim();
var paths = bag.split('|').map(function (p) { return p.trim(); }).filter(Boolean);
if (paths.length === 0) {
  output.downloadDeletedCount = 0;
  output.downloadDeleteOk = true;
  console.log('no download paths to delete');
} else {
  console.log('deleting download count=' + paths.length);
  console.log('downloadPaths=' + paths.join('|'));
  var response = http.get(
    'http://127.0.0.1:8767/delete?paths=' + encodeURIComponent(paths.join('|'))
  );
  var payload = {};
  try {
    payload = JSON.parse(response.body);
  } catch (e) {
    throw new Error('删除下载文件服务无响应: ' + response.body);
  }
  output.downloadDeletedCount = Number(payload.deleted || 0);
  output.downloadDeleteOk = !!(response.ok && payload.ok);
  console.log('deleted=' + output.downloadDeletedCount + ' ok=' + output.downloadDeleteOk);
  if (!output.downloadDeleteOk) {
    throw new Error('部分下载文件删除失败: ' + response.body);
  }
  // 清空累计，避免重复删。
  output.downloadPaths = '|';
}
