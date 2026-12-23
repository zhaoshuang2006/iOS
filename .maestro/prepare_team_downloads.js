// 下载前清掉 Download/ 下旧「团队周会*」文件，避免覆盖写触发 EACCES / Download Failed。
var response = http.get('http://127.0.0.1:8767/clear_team_downloads');
var payload = {};
try {
  payload = JSON.parse(response.body);
} catch (e) {
  throw new Error('clear_team_downloads 服务无响应: ' + response.body);
}
if (!response.ok || !payload.ok) {
  throw new Error('清理旧下载失败: ' + (payload.detail || response.body));
}
console.log(
  'clearedTeamDownloads matched=' +
    (payload.matched || 0) +
    ' deleted=' +
    (payload.deleted || 0)
);
