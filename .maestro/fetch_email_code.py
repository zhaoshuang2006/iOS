#!/usr/bin/env python3
"""Poll zhaoshuang094@gmail.com and print a new 6-digit Clipto code."""

import base64
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

EMAIL = "zhaoshuang094@gmail.com"
ROOT = os.path.dirname(os.path.abspath(__file__))


def load_gmail_password():
    env_password = os.environ.get("GMAIL_PASSWORD", "").strip()
    if env_password:
        return env_password
    secret_path = os.path.join(ROOT, ".gmail-password")
    if os.path.isfile(secret_path):
        with open(secret_path, encoding="utf-8") as handle:
            file_password = handle.read().strip()
        if file_password:
            return file_password
    raise SystemExit("缺少 Gmail 密码：请设置环境变量 GMAIL_PASSWORD，或写入未提交的 .maestro/.gmail-password")


PASSWORD = load_gmail_password()
BASELINE_FILE = os.path.join(ROOT, "email-baseline.txt")
SEND_FILE = os.path.join(ROOT, "email-send-at.txt")
SHARE_SEND_FILE = os.path.join(ROOT, "email-share-send-at.txt")
DEBUG_PORT = 9222
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PROFILE = os.path.join(ROOT, ".chrome-mail-profile")
INBOX_URL = "https://mail.google.com/mail/u/0/#inbox"
SEARCH_URL = (
    "https://mail.google.com/mail/u/0/#search/"
    + urllib.parse.quote(f'subject:"Verification code" to:{EMAIL} newer_than:1d')
)
SHARE_SEARCH_URL = (
    "https://mail.google.com/mail/u/0/#search/"
    + urllib.parse.quote(f'subject:"shared a transcript with you" to:{EMAIL} newer_than:1d')
)
SHARE_SUBJECT_RE = r"shared a transcript with you"
SIGNIN_URL = (
    "https://accounts.google.com/ServiceLogin?service=mail&continue="
    + urllib.parse.quote(INBOX_URL, safe="")
)


def baseline_only():
    ensure_gmail_session()
    messages = inbox_summaries()
    newest = newest_message(messages)
    if newest and not parse_sent_at(newest.get("sentAt")):
        raise SystemExit("最新验证码邮件没有发送时间")
    with open(BASELINE_FILE, "w", encoding="utf-8") as fh:
        fh.write(baseline_token(newest))
    print("ready")


def mark_send():
    # 先尽力快照已有验证码邮件 ID，再记时间，避免把即将点 Next 之后的新邮件写进 known。
    # Gmail 慢也不阻塞用例：快照失败就只靠时间过滤。
    known = []
    try:
        ensure_gmail_session(deadline_seconds=20)
        messages = thread_messages()
        known = [item["id"] for item in messages if item.get("id")]
    except Exception as exc:
        sys.stderr.write(f"mark_send gmail snapshot skipped: {exc}\n")
    send_at = int(time.time())
    with open(SEND_FILE, "w", encoding="utf-8") as fh:
        fh.write(str(send_at) + "\n" + "\n".join(known) + "\n")
    print("ready")


def mark_share_send():
    known = []
    try:
        ensure_gmail_session(deadline_seconds=20)
        messages = share_thread_messages()
        known = [item["id"] for item in messages if item.get("id")]
    except Exception as exc:
        sys.stderr.write(f"mark_share_send gmail snapshot skipped: {exc}\n")
    send_at = int(time.time())
    with open(SHARE_SEND_FILE, "w", encoding="utf-8") as fh:
        fh.write(str(send_at) + "\n" + "\n".join(known) + "\n")
    print("ready")


def wait_newer():
    # 总预算要低于 HTTP / 拉码超时，避免服务端先掐进程，Maestro 只看到 timeout。
    started = time.time()
    budget_seconds = 120
    ensure_gmail_session(deadline_seconds=30)
    send_at, known_ids = read_send_mark()
    deadline = started + budget_seconds
    last_error = "没有等到晚于 App 发送时间的验证码"
    while time.time() < deadline:
        try:
            messages = thread_messages()
            picked = message_after_send(messages, send_at, known_ids)
            if picked:
                code = code_from_text(picked.get("text"))
                if code:
                    with open(BASELINE_FILE, "w", encoding="utf-8") as fh:
                        fh.write(baseline_token(picked))
                    print(code)
                    return
                last_error = "新邮件里没有 6 位验证码"
        except Exception as exc:
            last_error = str(exc)
        time.sleep(3)
    raise SystemExit(last_error)


def wait_share():
    started = time.time()
    budget_seconds = 120
    ensure_gmail_session(deadline_seconds=30)
    send_at, known_ids = read_share_send_mark()
    deadline = started + budget_seconds
    last_error = "没有等到晚于 App 分享时间的邮件"
    while time.time() < deadline:
        try:
            messages = share_thread_messages()
            picked = message_after_send(messages, send_at, known_ids)
            if picked:
                text = picked.get("text") or ""
                subject = picked.get("subject") or ""
                blob = subject + "\n" + text
                if re.search(SHARE_SUBJECT_RE, blob, flags=re.IGNORECASE):
                    print("shared")
                    return
                last_error = "新邮件不是 transcript 分享邮件"
        except Exception as exc:
            last_error = str(exc)
        time.sleep(3)
    raise SystemExit(last_error)


def baseline_token(message):
    if not message:
        return "0|"
    return str(parse_sent_at(message.get("sentAt"))) + "|" + (message.get("lastId") or message.get("id") or "")


def read_send_mark():
    if not os.path.exists(SEND_FILE):
        raise SystemExit("还没有记录 App 发送验证码的时间")
    lines = [line.strip() for line in open(SEND_FILE, encoding="utf-8").read().splitlines() if line.strip()]
    if not lines:
        raise SystemExit("还没有记录 App 发送验证码的时间")
    try:
        send_at = int(lines[0])
    except ValueError:
        raise SystemExit("还没有记录 App 发送验证码的时间")
    return send_at, set(lines[1:])


def read_share_send_mark():
    if not os.path.exists(SHARE_SEND_FILE):
        raise SystemExit("还没有记录 App 分享邮件的时间")
    lines = [line.strip() for line in open(SHARE_SEND_FILE, encoding="utf-8").read().splitlines() if line.strip()]
    if not lines:
        raise SystemExit("还没有记录 App 分享邮件的时间")
    try:
        send_at = int(lines[0])
    except ValueError:
        raise SystemExit("还没有记录 App 分享邮件的时间")
    return send_at, set(lines[1:])


def message_after_send(messages, send_at, known_ids):
    # Gmail 只显示到分钟。这一分钟整体早于点击发送的邮件排除。
    # 和发送落在同一分钟时，只接受点击前快照里没有的那封，它是点击之后才到的。
    send_minute = send_at // 60 * 60
    picked = None
    for item in messages:
        sent = parse_sent_at(item.get("sentAt"))
        message_id = item.get("id") or ""
        if not sent or not message_id or message_id in known_ids:
            continue
        if sent < send_minute or sent + 60 <= send_at:
            continue
        picked = item
    return picked


def read_baseline():
    if not os.path.exists(BASELINE_FILE):
        return 0, ""
    raw = open(BASELINE_FILE, encoding="utf-8").read().strip()
    if "|" not in raw:
        return 0, ""
    sent, last = raw.split("|", 1)
    try:
        return int(sent), last
    except ValueError:
        return 0, ""


def parse_sent_at(text):
    match = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日.*?(\d{1,2}):(\d{2})", text or "")
    if not match:
        return 0
    year, month, day, hour, minute = (int(part) for part in match.groups())
    return int(datetime(year, month, day, hour, minute).timestamp())


def newest_message(messages):
    ranked = []
    for item in messages:
        sent = parse_sent_at(item.get("sentAt"))
        if sent:
            ranked.append((sent, item))
    if not ranked:
        return None
    return max(ranked, key=lambda pair: pair[0])[1]


def newer_message(messages, seen_time, seen_last):
    # 同一主题会进同一个会话，会话编号不变。用列表上的发送时间判断是不是新验证码。
    item = newest_message(messages)
    if not item:
        return None
    sent = parse_sent_at(item.get("sentAt"))
    last_id = item.get("lastId") or ""
    if sent > seen_time:
        return item
    if sent == seen_time and last_id and last_id != seen_last:
        return item
    return None


def code_from_text(text):
    matches = re.findall(r"verification code is:?\s*(\d{6})", text or "", flags=re.IGNORECASE)
    return matches[-1] if matches else ""


def thread_messages():
    result = run_in_page(
        """
        (async () => {
          const host = location.hostname;
          if (host.indexOf('accounts.google.com') !== -1) {
            return {error: '需要在已打开的 Chrome 中登录 EMAIL_ADDRESS'};
          }
          if (host.indexOf('mail.google.com') === -1 || location.pathname.indexOf('/mail/u/0') !== 0) {
            location.href = INBOX_URL;
            return {error: '正在打开 Gmail'};
          }
          const onSearchList = location.hash.indexOf('#search/') === 0 && location.hash.indexOf('/') === location.hash.lastIndexOf('/');
          if (!onSearchList) {
            location.href = SEARCH_URL;
            return {error: '正在打开 Gmail'};
          }
          const refresh = [...document.querySelectorAll('div[role="button"][aria-label="刷新"], div[role="button"][aria-label="Refresh"]')].find(el => el.getClientRects().length);
          if (refresh) refresh.click();
          await new Promise(resolve => setTimeout(resolve, 1500));
          const sentStamp = (title) => {
            const match = (title || '').match(/(\\d{4})年(\\d{1,2})月(\\d{1,2})日.*?(\\d{1,2}):(\\d{2})/);
            if (!match) return 0;
            return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]), Number(match[4]), Number(match[5])).getTime();
          };
          let row = null;
          let rowStamp = 0;
          for (const item of document.querySelectorAll('tr.zA')) {
            if (!/verification code/i.test(item.innerText || '')) continue;
            const timeNode = item.querySelector('[title*="年"]');
            const stamp = sentStamp(timeNode && timeNode.getAttribute('title'));
            if (stamp > rowStamp) {
              row = item;
              rowStamp = stamp;
            }
          }
          if (!row) {
            const text = (document.body && document.body.innerText) || '';
            if (/No messages matched your search|没有与您的搜索/i.test(text)) return {messages: []};
            return {error: '正在打开 Gmail'};
          }
          row.click();
          const opened = Date.now();
          while (Date.now() - opened < 8000 && !document.querySelector('div.adn[data-message-id]')) {
            await new Promise(resolve => setTimeout(resolve, 300));
          }
          const messages = [];
          const seen = {};
          for (const el of document.querySelectorAll('div.adn[data-message-id]')) {
            const id = el.getAttribute('data-message-id') || '';
            if (!id || seen[id]) continue;
            seen[id] = true;
            const date = el.querySelector('span.g3');
            const body = el.querySelector('div.a3s');
            messages.push({
              id,
              sentAt: date ? (date.getAttribute('title') || '') : '',
              text: body ? body.innerText : ''
            });
          }
          return {messages};
        })()
        """.replace("EMAIL_ADDRESS", EMAIL).replace("INBOX_URL", json.dumps(INBOX_URL)).replace("SEARCH_URL", json.dumps(SEARCH_URL))
    )
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(result["error"])
    return (result or {}).get("messages") or []


def share_thread_messages():
    result = run_in_page(
        """
        (async () => {
          const host = location.hostname;
          if (host.indexOf('accounts.google.com') !== -1) {
            return {error: '需要在已打开的 Chrome 中登录 EMAIL_ADDRESS'};
          }
          if (host.indexOf('mail.google.com') === -1 || location.pathname.indexOf('/mail/u/0') !== 0) {
            location.href = INBOX_URL;
            return {error: '正在打开 Gmail'};
          }
          const onSearchList = location.hash.indexOf('#search/') === 0 && location.hash.indexOf('/') === location.hash.lastIndexOf('/');
          // Gmail 会把空格收成 +，decode 后仍可能是 shared+a+transcript。
          const hashText = decodeURIComponent(location.hash || '').toLowerCase().replace(/\\+/g, ' ');
          if (!onSearchList || hashText.indexOf('shared a transcript') === -1) {
            location.href = SHARE_SEARCH_URL;
            return {error: '正在打开 Gmail'};
          }
          const refresh = [...document.querySelectorAll('div[role="button"][aria-label="刷新"], div[role="button"][aria-label="Refresh"]')].find(el => el.getClientRects().length);
          if (refresh) refresh.click();
          await new Promise(resolve => setTimeout(resolve, 1500));
          const sentStamp = (title) => {
            const match = (title || '').match(/(\\d{4})年(\\d{1,2})月(\\d{1,2})日.*?(\\d{1,2}):(\\d{2})/);
            if (!match) return 0;
            return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]), Number(match[4]), Number(match[5])).getTime();
          };
          let row = null;
          let rowStamp = 0;
          for (const item of document.querySelectorAll('tr.zA')) {
            if (!/shared a transcript with you/i.test(item.innerText || '')) continue;
            const timeNode = item.querySelector('[title*="年"]');
            const stamp = sentStamp(timeNode && timeNode.getAttribute('title'));
            if (stamp >= rowStamp) {
              row = item;
              rowStamp = stamp;
            }
          }
          if (!row) {
            const text = (document.body && document.body.innerText) || '';
            if (/No messages matched your search|没有与您的搜索/i.test(text)) return {messages: []};
            return {error: '正在打开 Gmail'};
          }
          const subjectText = (row.innerText || '').replace(/\\s+/g, ' ').slice(0, 240);
          row.click();
          const opened = Date.now();
          while (Date.now() - opened < 8000 && !document.querySelector('div.adn[data-message-id]')) {
            await new Promise(resolve => setTimeout(resolve, 300));
          }
          const messages = [];
          const seen = {};
          for (const el of document.querySelectorAll('div.adn[data-message-id]')) {
            const id = el.getAttribute('data-message-id') || '';
            if (!id || seen[id]) continue;
            seen[id] = true;
            const date = el.querySelector('span.g3');
            const body = el.querySelector('div.a3s');
            const subjectNode = document.querySelector('h2.hP');
            messages.push({
              id,
              sentAt: date ? (date.getAttribute('title') || '') : '',
              subject: subjectNode ? (subjectNode.innerText || '') : subjectText,
              text: body ? body.innerText : subjectText
            });
          }
          if (!messages.length) {
            messages.push({
              id: 'row-' + rowStamp,
              sentAt: row.querySelector('[title*="年"]') ? (row.querySelector('[title*="年"]').getAttribute('title') || '') : '',
              subject: subjectText,
              text: subjectText
            });
          }
          return {messages};
        })()
        """.replace("EMAIL_ADDRESS", EMAIL)
        .replace("INBOX_URL", json.dumps(INBOX_URL))
        .replace("SHARE_SEARCH_URL", json.dumps(SHARE_SEARCH_URL))
    )
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(result["error"])
    return (result or {}).get("messages") or []


def inbox_summaries():
    result = run_in_page(
        """
        (async () => {
          const host = location.hostname;
          if (host.indexOf('accounts.google.com') !== -1) {
            return {error: '需要在已打开的 Chrome 中登录 EMAIL_ADDRESS'};
          }
          if (host.indexOf('mail.google.com') === -1 || location.pathname.indexOf('/mail/u/0') !== 0) {
            location.href = INBOX_URL;
            return {error: '正在打开 Gmail'};
          }
          if (location.hash.indexOf('#search/') !== 0 || location.hash.indexOf('/') !== location.hash.lastIndexOf('/')) {
            location.href = SEARCH_URL;
            return {error: '正在打开 Gmail'};
          }
          const refresh = [...document.querySelectorAll('div[role="button"][aria-label="刷新"], div[role="button"][aria-label="Refresh"]')].find(el => el.getClientRects().length);
          if (refresh) refresh.click();
          const refreshStarted = Date.now();
          while (Date.now() - refreshStarted < 4000) {
            if (document.querySelector('tr.zA')) break;
            await new Promise(resolve => setTimeout(resolve, 300));
          }
          const account = document.querySelector('a[aria-label*="Google Account"]');
          const label = account ? (account.getAttribute('aria-label') || '') : '';
          if (label && label.indexOf('EMAIL_ADDRESS') === -1) {
            return {error: '当前 Gmail 不是 EMAIL_ADDRESS'};
          }
          const text = (document.body && document.body.innerText) || '';
          const rows = [...document.querySelectorAll('tr.zA')];
          if (!rows.length && !/No messages matched your search|没有与您的搜索/i.test(text)) {
            return {error: '正在打开 Gmail'};
          }
          const messages = [];
          const seen = {};
          for (const row of rows) {
            const holder = row.querySelector('[data-legacy-thread-id]');
            const id = holder ? holder.getAttribute('data-legacy-thread-id') : '';
            const subject = row.innerText || '';
            if (!id || !/verification code/i.test(subject) || seen[id]) continue;
            seen[id] = true;
            const timeNode = row.querySelector('[title*="年"]');
            const lastNode = row.querySelector('[data-legacy-last-message-id]');
            messages.push({
              id,
              sentAt: timeNode ? (timeNode.getAttribute('title') || '') : '',
              lastId: lastNode ? (lastNode.getAttribute('data-legacy-last-message-id') || '') : id,
              text: subject
            });
          }
          return {messages};
        })()
        """.replace("EMAIL_ADDRESS", EMAIL).replace("INBOX_URL", json.dumps(INBOX_URL)).replace("SEARCH_URL", json.dumps(SEARCH_URL))
    )
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(result["error"])
    return (result or {}).get("messages") or []


def read_code(thread_id):
    result = run_in_page(
        """
        (async () => {
          const threadId = THREAD_ID;
          const holder = document.querySelector('[data-legacy-thread-id="' + threadId + '"]');
          const row = holder && holder.closest('tr');
          if (!row) return {error: '邮件不在当前列表'};
          row.click();
          const started = Date.now();
          let bodies = [];
          while (Date.now() - started < 8000) {
            bodies = [...document.querySelectorAll('div.a3s')].map(node => node.innerText || '');
            if (bodies.some(text => /\\d{6}/.test(text))) break;
            await new Promise(resolve => setTimeout(resolve, 400));
          }
          const matches = [...bodies.join('\\n').matchAll(/verification code is:?\\s*(\\d{6})/gi)];
          return {code: matches.length ? matches[matches.length - 1][1] : ''};
        })()
        """.replace("THREAD_ID", json.dumps(thread_id))
    )
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(result["error"])
    return (result or {}).get("code") or ""


def run_in_page(expression):
    last_error = "邮箱页面没有打开"
    for _ in range(8):
        page = ensure_page()
        try:
            result = evaluate(page, expression)
        except (RuntimeError, OSError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            time.sleep(1)
            continue
        if isinstance(result, dict) and "登录" in str(result.get("error") or ""):
            ensure_gmail_session()
            last_error = result["error"]
            continue
        if isinstance(result, dict) and result.get("error") in ("正在打开 Gmail",):
            time.sleep(3)
            last_error = result["error"]
            continue
        return result
    raise RuntimeError(last_error)


def ensure_gmail_session(deadline_seconds=90):
    deadline = time.time() + deadline_seconds
    last_error = "Gmail 登录没有完成"
    while time.time() < deadline:
        page = ensure_page()
        try:
            state = evaluate(page, """
              (() => {
                const email = document.querySelector('#identifierId');
                const password = document.querySelector('input[name="Passwd"]');
                const buttons = [...document.querySelectorAll('button')].map(b => (b.innerText || '').trim());
                return {
                  href: location.href,
                  emailField: !!(email && email.offsetParent),
                  passwordField: !!(password && password.offsetParent),
                  later: buttons.some(text => text.indexOf('以后再说') !== -1 || text === 'Not now' || text === 'Skip'),
                  rows: document.querySelectorAll('tr.zA').length,
                  text: ((document.body && document.body.innerText) || '').replace(/\\s+/g, ' ').slice(0, 240)
                };
              })()
            """)
        except (RuntimeError, OSError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            time.sleep(1)
            continue
        href = (state or {}).get("href") or ""
        text = (state or {}).get("text") or ""
        if "mail.google.com/mail" in href and "accounts.google.com" not in href:
            if state.get("rows") or "收件箱" in text or "Inbox" in text or "写邮件" in text or "Compose" in text:
                return
            time.sleep(1)
            continue
        if state.get("emailField"):
            submit_login_field(page, "#identifierId", EMAIL, "#identifierNext")
            time.sleep(2)
            continue
        if state.get("passwordField"):
            submit_login_field(page, 'input[name="Passwd"]', PASSWORD, "#passwordNext")
            time.sleep(2)
            continue
        if state.get("later"):
            click_button(page, "以后再说") or click_button(page, "Not now")
            time.sleep(2)
            continue
        if "accounts.google.com" in href:
            last_error = text or "Gmail 登录没有完成"
            time.sleep(1)
            continue
        navigate(page, SIGNIN_URL)
        time.sleep(2)
    raise RuntimeError(last_error)


def submit_login_field(page, selector, value, next_selector):
    evaluate(page, """
      (() => {
        const input = document.querySelector(SELECTOR);
        input.focus();
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
        setter.call(input, '');
        input.dispatchEvent(new Event('input', {bubbles: true}));
        return true;
      })()
    """.replace("SELECTOR", json.dumps(selector)))
    insert_text(page, value)
    evaluate(page, """
      (() => {
        const next = document.querySelector(NEXT) || document.querySelector(NEXT + ' button');
        const fallback = [...document.querySelectorAll('button')].find(button => {
          const text = (button.innerText || '').trim();
          return text === '下一步' || text === 'Next';
        });
        const target = next || fallback;
        if (target) target.click();
        return !!target;
      })()
    """.replace("NEXT", json.dumps(next_selector)))


def click_button(page, label):
    return evaluate(page, """
      (() => {
        const button = [...document.querySelectorAll('button')].find(item => (item.innerText || '').indexOf(LABEL) !== -1);
        if (button) button.click();
        return !!button;
      })()
    """.replace("LABEL", json.dumps(label)))


def insert_text(page, text):
    ws = WebSocket(page["webSocketDebuggerUrl"])
    try:
        ws.call("Input.insertText", {"text": text})
    finally:
        ws.close()


def navigate(page, url):
    ws = WebSocket(page["webSocketDebuggerUrl"])
    try:
        ws.call("Page.navigate", {"url": url})
    finally:
        ws.close()


def current_proxy():
    if sys.platform == "darwin":
        proxy = mac_proxy()
        if proxy:
            return proxy
    elif sys.platform == "win32":
        proxy = windows_proxy()
        if proxy:
            return proxy
    for key in ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return ""


def mac_proxy():
    try:
        output = subprocess.run(["scutil", "--proxy"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    values = {}
    for line in output.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[key.strip()] = value.strip()
    for name, scheme in (("HTTPS", "http"), ("HTTP", "http"), ("SOCKS", "socks5")):
        if values.get(name + "Enable") != "1":
            continue
        host = values.get(name + "Proxy") or ""
        port = values.get(name + "Port") or ""
        if host and port:
            return f"{scheme}://{host}:{port}"
    return ""


def windows_proxy():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except OSError:
        return ""
    if not enabled or not server:
        return ""
    server = str(server).strip()
    if "=" in server:
        parts = {}
        for item in server.split(";"):
            if "=" not in item:
                continue
            name, value = item.split("=", 1)
            parts[name.strip().lower()] = value.strip()
        server = parts.get("https") or parts.get("http") or ""
    if not server:
        return ""
    if "://" not in server:
        server = "http://" + server
    return server


def ensure_page():
    if not port_open():
        os.makedirs(PROFILE, exist_ok=True)
        command = [
            CHROME,
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={PROFILE}",
            "--no-first-run",
            "--no-default-browser-check",
            INBOX_URL,
        ]
        proxy = current_proxy()
        if proxy:
            command.insert(3, f"--proxy-server={proxy}")
        subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    deadline = time.time() + 40
    while time.time() < deadline:
        if port_open():
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("Chrome 调试端口没有打开")

    tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json", timeout=5))
    page = next(
        (
            tab
            for tab in tabs
            if tab.get("type") == "page"
            and (
                "mail.google.com" in tab.get("url", "")
                or "accounts.google.com" in tab.get("url", "")
            )
        ),
        None,
    )
    if page is None:
        urllib.request.urlopen(
            urllib.request.Request(
                "http://127.0.0.1:{}/json/new?{}".format(DEBUG_PORT, urllib.parse.quote(SEARCH_URL, safe="")),
                method="PUT",
            ),
            timeout=10,
        )
        time.sleep(2)
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json", timeout=5))
        page = next(tab for tab in tabs if tab.get("type") == "page")
    return page


def port_open():
    try:
        with socket.create_connection(("127.0.0.1", DEBUG_PORT), 0.5):
            return True
    except OSError:
        return False


def evaluate(page, expression):
    ws = WebSocket(page["webSocketDebuggerUrl"])
    try:
        ready = False
        for _ in range(20):
            state = ws.call("Runtime.evaluate", {"expression": "document.readyState", "returnByValue": True})
            if state.get("result", {}).get("value") == "complete":
                ready = True
                break
            time.sleep(1)
        if not ready:
            raise RuntimeError("Gmail 页面没有加载完成")
        payload = ws.call(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": True, "returnByValue": True},
        )
        if payload.get("exceptionDetails"):
            raise RuntimeError(str(payload["exceptionDetails"]))
        return payload.get("result", {}).get("value")
    finally:
        ws.close()


class WebSocket:
    def __init__(self, url):
        host_path = url.split("://", 1)[1]
        host_port, path = host_path.split("/", 1)
        host, port = host_port.split(":")
        self.sock = socket.create_connection((host, int(port)), 10)
        self.sock.settimeout(20)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        response = b""
        while b"\r\n\r\n" not in response:
            response += self.sock.recv(4096)
        self.next_id = 1

    def call(self, method, params):
        message = json.dumps({"id": self.next_id, "method": method, "params": params})
        self.next_id += 1
        self._send(message)
        while True:
            incoming = json.loads(self._recv())
            if incoming.get("id") == self.next_id - 1:
                return incoming.get("result") or incoming

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def _send(self, text):
        data = text.encode()
        header = bytes([0x81, 0x80 | len(data)]) if len(data) < 126 else bytes([0x81, 0xFE]) + struct.pack(">H", len(data))
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))
        self.sock.sendall(header + mask + masked)

    def _recv(self):
        chunks = []
        while True:
            first, second = self.sock.recv(2)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self.sock.recv(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self.sock.recv(8))[0]
            data = b""
            while len(data) < length:
                data += self.sock.recv(length - len(data))
            opcode = first & 0x0F
            if opcode == 1:
                chunks.append(data)
                if first & 0x80:
                    return b"".join(chunks).decode()
            elif opcode == 8:
                raise RuntimeError("Chrome 调试连接已关闭")


def serve():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                if self.path.startswith("/health"):
                    body = b'{"ok":true}'
                    status = 200
                else:
                    cmd = [sys.executable, os.path.abspath(__file__)]
                    # mark-send 应很快；拉验证码/分享邮件含登录+轮询，要大于 wait 的 120 秒预算。
                    if self.path.startswith("/mark-share-send"):
                        cmd.append("--mark-share-send")
                        timeout = 60
                    elif self.path.startswith("/mark-send"):
                        cmd.append("--mark-send")
                        timeout = 60
                    elif self.path.startswith("/wait-share"):
                        cmd.append("--wait-share")
                        timeout = 150
                    elif self.path.startswith("/baseline"):
                        cmd.append("--baseline")
                        timeout = 90
                    else:
                        timeout = 150
                    try:
                        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
                    except subprocess.TimeoutExpired as exc:
                        detail = f"timeout after {timeout}s"
                        if exc.stderr:
                            detail += ": " + str(exc.stderr)[-200:]
                        body = json.dumps({"ok": False, "code": detail}).encode()
                        status = 500
                    else:
                        out_lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
                        err_lines = [line.strip() for line in (proc.stderr or "").splitlines() if line.strip()]
                        last = out_lines[-1] if out_lines else ""
                        if self.path.startswith("/mark-share-send") or self.path.startswith("/mark-send") or self.path.startswith("/baseline"):
                            ok = proc.returncode == 0 and last == "ready"
                        elif self.path.startswith("/wait-share"):
                            ok = proc.returncode == 0 and last == "shared"
                        else:
                            ok = proc.returncode == 0 and last.isdigit() and len(last) == 6
                        if not ok:
                            # 优先带回 stderr 里的失败原因，方便 Maestro 报错。
                            last = (err_lines[-1] if err_lines else last) or "empty response"
                        body = json.dumps({"ok": ok, "code": last}).encode()
                        status = 200 if ok else 500
            except Exception as exc:
                body = json.dumps({"ok": False, "code": str(exc)}).encode()
                status = 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            return

    ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve()
    elif len(sys.argv) > 1 and sys.argv[1] == "--mark-send":
        mark_send()
    elif len(sys.argv) > 1 and sys.argv[1] == "--mark-share-send":
        mark_share_send()
    elif len(sys.argv) > 1 and sys.argv[1] == "--wait-share":
        wait_share()
    elif len(sys.argv) > 1 and sys.argv[1] == "--baseline":
        baseline_only()
    else:
        wait_newer()
