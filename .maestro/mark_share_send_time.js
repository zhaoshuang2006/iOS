// Chrome 把被遮住的 Gmail 页面标成 hidden 后，页面脚本会停住，读邮件的辅助服务随之卡死。请求前先激活该页面。
try {
  var tabs = JSON.parse(http.get('http://127.0.0.1:9222/json').body);
  for (var i = 0; i < tabs.length; i++) {
    if (tabs[i].type === 'page' && String(tabs[i].url).indexOf('mail.google.com') >= 0) {
      http.get('http://127.0.0.1:9222/json/activate/' + tabs[i].id);
      break;
    }
  }
} catch (e) {}

var response = http.get('http://127.0.0.1:8765/mark-share-send');
var payload = JSON.parse(response.body);
if (!response.ok || !payload.ok) {
  throw new Error('记录分享发送时间失败: ' + response.body);
}
