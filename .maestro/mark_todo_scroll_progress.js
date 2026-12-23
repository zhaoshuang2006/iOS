// 统计 To Do 列表下滑是否还在出新条目；连续两轮无新增则结束滚动。
var before = Number(output._countBefore || 0);
var now = Number(output.todoCount || 0);
var stale = Number(output._staleSwipes || 0);
if (now === before) {
  stale = stale + 1;
} else {
  stale = 0;
}
output._staleSwipes = stale;
if (stale >= 2) {
  output.todoScrollDone = true;
}
console.log('todoCount=' + now + ' stale=' + stale + ' done=' + output.todoScrollDone);
