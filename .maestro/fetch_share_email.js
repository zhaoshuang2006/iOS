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

var response = http.get('http://127.0.0.1:8765/wait-share');
var payload = JSON.parse(response.body);
var code = payload.code || '';
if (!response.ok || code !== 'shared') {
  throw new Error('邮箱未收到分享邮件: ' + response.body);
}
output.shareEmailReceived = true;
console.log('shareEmailReceived=true');
