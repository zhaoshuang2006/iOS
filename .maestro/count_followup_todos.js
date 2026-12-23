// 把刚 copyTextFrom 到的待办正文写入去重集合；不依赖时间戳。
var t = (typeof maestro !== 'undefined' && maestro.copiedText) ? String(maestro.copiedText).trim() : '';
if (!output.todoSeenKeys) {
  output.todoSeenKeys = '|';
}
if (output.todoCount === undefined || output.todoCount === null || output.todoCount === '') {
  output.todoCount = 0;
}
var ignore = /^(Add reminder|Set date|Delete|Collapse|View all|Follow-ups|Summary|Transcript|Copy|Share|Upcoming|No Due Date|Completed|To Do|All files|Start Recording|Import|Notifications|Android|Google Play|WLAN|电池电量|View all follow-ups|Jump to transcript|团队周会|早期获客与社群|设计与真机适配|搜索与应用|Worker重复启动|代码报错后的检查与重启问题|内容未完整识别的语音片段|六四工人采访|修改姓名)/;
// 排除文件行/日期/大小/系统通知等叠层噪音
var noise = /(\.wav|\bMB\b|\d{1,2}\/\d{1,2}\/\d{2,4}|^\d{1,2}:\d{2}$|通知|信号满格|百分之)/;
if (t.length >= 8 && /[\u4e00-\u9fff]/.test(t) && !ignore.test(t) && !noise.test(t)) {
  if (output.todoSeenKeys.indexOf('|' + t + '|') < 0) {
    output.todoSeenKeys = output.todoSeenKeys + t + '|';
    output.todoCount = Number(output.todoCount) + 1;
    console.log('todo+' + output.todoCount + ': ' + t);
  }
}
