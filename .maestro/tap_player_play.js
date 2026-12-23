// 播放/暂停键中心约 (78,319) @1080x2340；经本机 adb 连点两次。
var before = {};
try {
  before = JSON.parse(http.get('http://127.0.0.1:8767/player_icon').body);
} catch (e) {
  before = {};
}
console.log('player_icon_before=' + (before.icon || before.detail || '?'));

var response = http.get('http://127.0.0.1:8767/tap?x=78&y=319');
var payload = {};
try {
  payload = JSON.parse(response.body);
} catch (e) {
  throw new Error('tap 服务无响应: ' + response.body);
}
if (!response.ok || !payload.ok) {
  throw new Error('adb tap 失败: ' + (payload.detail || response.body));
}
console.log('adb_tap_play ok x=' + payload.x + ' y=' + payload.y);

var after = {};
try {
  after = JSON.parse(http.get('http://127.0.0.1:8767/player_icon').body);
} catch (e) {
  after = {};
}
console.log('player_icon_after=' + (after.icon || after.detail || '?'));
output.playerIconAfterTap = after.icon || '';
