#!/usr/bin/env python3
"""Check that a device file path from Clipto's "Saved to ..." toast really exists."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def adb_prefix() -> list[str]:
    serial = os.environ.get("MAESTRO_DEVICE") or os.environ.get("ANDROID_SERIAL") or ""
    return ["adb", "-s", serial] if serial else ["adb"]


ALLOWED_DELETE_PREFIXES = (
    "/storage/emulated/0/Download/",
    "/sdcard/Download/",
)


def device_download_path(path: str) -> str:
    # 应用现在提示 Saved to /Download/Clipto/...，adb 要查 /sdcard/Download/...。
    if path.startswith("/Download/"):
        return "/sdcard" + path
    return path


def check_file(path: str) -> tuple[bool, int, str]:
    path = device_download_path(path)
    if not path.startswith("/"):
        return False, 0, f"not absolute path: {path}"
    # adb shell 会经设备 sh 解析，路径里的 () 会报 syntax error；exec-out 可直接传参。
    try:
        proc = subprocess.run(
            adb_prefix() + ["exec-out", "stat", "-c", "%s", path],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, 0, str(exc)
    body = ((proc.stdout or "") + (proc.stderr or "")).replace("\r", "").strip()
    if proc.returncode != 0:
        return False, 0, body or f"adb exit {proc.returncode}"
    try:
        size = int(body.splitlines()[-1].strip())
    except ValueError:
        return False, 0, body or "MISSING"
    if size <= 0:
        return False, size, body
    return True, size, body


def delete_file(path: str) -> tuple[bool, str]:
    path = device_download_path(path)
    if not path.startswith("/"):
        return False, f"not absolute path: {path}"
    if not any(path.startswith(prefix) for prefix in ALLOWED_DELETE_PREFIXES):
        return False, f"refusing to delete outside Download/: {path}"
    if path.rstrip("/") in (p.rstrip("/") for p in ALLOWED_DELETE_PREFIXES):
        return False, f"refusing to delete Download directory itself: {path}"
    try:
        proc = subprocess.run(
            adb_prefix() + ["exec-out", "rm", "-f", "--", path],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    body = ((proc.stdout or "") + (proc.stderr or "")).replace("\r", "").strip()
    if proc.returncode != 0:
        return False, body or f"adb rm exit {proc.returncode}"
    # 删完再 stat：不存在才算成功。
    still_there, _, detail = check_file(path)
    if still_there:
        return False, f"still exists after rm: {detail}"
    return True, "deleted"


def dump_ui_nodes() -> tuple[list[dict], str]:
    """adb uiautomator dump → ([{text,x1,y1,x2,y2}, ...], detail)。

    Maestro 跑测时 accessibility 常忙，dump 会空/失败，因此多试几次。
    """
    import re
    import tempfile
    import time
    from pathlib import Path
    import xml.etree.ElementTree as ET

    remote = "/sdcard/ui_count_todos.xml"
    last_detail = "no attempt"
    for attempt in range(1, 9):
        try:
            subprocess.run(
                adb_prefix() + ["shell", "rm", "-f", remote],
                capture_output=True,
                text=True,
                timeout=10,
            )
            dump = subprocess.run(
                adb_prefix() + ["shell", "uiautomator", "dump", remote],
                capture_output=True,
                text=True,
                timeout=30,
            )
            dump_msg = ((dump.stdout or "") + (dump.stderr or "")).replace("\r", "").strip()
            with tempfile.TemporaryDirectory() as td:
                local = Path(td) / "ui.xml"
                pull = subprocess.run(
                    adb_prefix() + ["pull", remote, str(local)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if pull.returncode != 0 or not local.exists() or local.stat().st_size < 50:
                    last_detail = f"attempt {attempt}: pull fail dump={dump_msg!r} pull={(pull.stderr or pull.stdout or '').strip()!r}"
                    time.sleep(0.6)
                    continue
                root = ET.parse(local).getroot()
                nodes: list[dict] = []
                for n in root.iter():
                    t = (n.attrib.get("text") or "").strip()
                    if not t:
                        continue
                    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.attrib.get("bounds") or "")
                    if not m:
                        continue
                    x1, y1, x2, y2 = map(int, m.groups())
                    nodes.append({"text": t, "x1": x1, "y1": y1, "x2": x2, "y2": y2})
                if nodes:
                    return nodes, f"ok attempt {attempt} nodes={len(nodes)}"
                last_detail = f"attempt {attempt}: xml parsed but no text nodes dump={dump_msg!r}"
        except (OSError, subprocess.TimeoutExpired, ET.ParseError) as exc:
            last_detail = f"attempt {attempt}: {exc}"
        time.sleep(0.6)
    return [], last_detail


def count_viewall_todos() -> dict:
    """View all 全量页与首页 hierarchy 叠层，不能按 @ 索引数。

    以仅出现在 View all 卡片上的「Add reminder」为锚点，取卡片内左侧中文待办正文。
    """
    import re

    nodes, dump_detail = dump_ui_nodes()
    if not nodes:
        return {"ok": False, "count": 0, "todos": [], "detail": f"ui dump empty: {dump_detail}"}

    ignore = re.compile(
        r"^(Add reminder|Set date|Delete|Collapse|View all|Follow-ups|Summary|Transcript|"
        r"Copy|Share|Upcoming|No Due Date|Completed|To Do|All files|Start Recording|Import|"
        r"团队周会|早期获客与社群|设计与真机适配|搜索与应用|电池电量|"
        r"Worker重复启动|代码报错后的检查与重启问题)"
    )
    add_reminders = [n for n in nodes if n["text"] == "Add reminder"]
    todos: list[str] = []
    for ar in add_reminders:
        cands = []
        for n in nodes:
            t = n["text"]
            if n["y2"] >= ar["y1"]:
                continue
            if n["y1"] < ar["y1"] - 500:
                continue
            # View all 待办正文偏左；首页 All files 标题约 x=155，排除叠层噪音
            if n["x1"] > 140:
                continue
            if len(t) < 10:
                continue
            if not re.search(r"[\u4e00-\u9fff]", t):
                continue
            if ignore.search(t):
                continue
            if re.fullmatch(r"\d{1,2}:\d{2}", t):
                continue
            if "MB" in t or ".wav" in t:
                continue
            cands.append(n)
        cands.sort(key=lambda n: n["y1"], reverse=True)
        if cands:
            todos.append(cands[0]["text"])

    # 去重但保序
    seen: set[str] = set()
    unique: list[str] = []
    for t in todos:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return {
        "ok": True,
        "count": len(unique),
        "todos": unique,
        "addReminderVisible": len(add_reminders),
        "detail": "ok",
    }


def latest_team_download(ext: str = "") -> dict:
    """取 Download/ 下最新「团队周会*」文件；可选按后缀过滤（如 .docx / .txt）。"""
    prefix = "/storage/emulated/0/Download/"
    ext = (ext or "").strip().lower()
    if ext and not ext.startswith("."):
        ext = "." + ext
    try:
        proc = subprocess.run(
            adb_prefix() + ["shell", "ls", "-1", prefix],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "detail": str(exc)}
    names = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    names = [n for n in names if n.startswith("团队周会")]
    if ext:
        names = [n for n in names if n.lower().endswith(ext)]
    if not names:
        return {"ok": False, "detail": f"no team download with ext={ext!r}", "path": ""}
    # 用 stat mtime 选最新
    best = None
    best_mtime = -1
    best_size = 0
    for name in names:
        path = prefix + name
        try:
            st = subprocess.run(
                adb_prefix() + ["exec-out", "stat", "-c", "%Y %s", path],
                capture_output=True,
                text=True,
                timeout=20,
            )
            body = ((st.stdout or "") + (st.stderr or "")).replace("\r", "").strip()
            if st.returncode != 0:
                continue
            parts = body.split()
            mtime = int(parts[0])
            size = int(parts[1])
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            continue
        if mtime >= best_mtime:
            best_mtime = mtime
            best_size = size
            best = path
    if not best or best_size <= 0:
        return {"ok": False, "detail": "no valid timed file", "path": best or ""}
    return {"ok": True, "path": best, "bytes": best_size, "mtime": best_mtime, "detail": "ok"}


def clear_team_meeting_downloads() -> dict:
    """删除 Download/ 下「团队周会」相关旧文件，避免 RN 覆盖写时 EACCES。"""
    prefix = "/storage/emulated/0/Download/"
    try:
        proc = subprocess.run(
            adb_prefix() + ["shell", "ls", "-1", prefix],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "deleted": 0, "detail": str(exc), "results": []}
    names = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    targets = [n for n in names if n.startswith("团队周会")]
    results = []
    deleted = 0
    for name in targets:
        path = prefix + name
        ok, detail = delete_file(path)
        results.append({"ok": ok, "path": path, "detail": detail})
        if ok:
            deleted += 1
    return {
        "ok": True,
        "deleted": deleted,
        "matched": len(targets),
        "detail": "ok",
        "results": results,
    }


def serve(port: int = 8767) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path.startswith("/health"):
                payload = {"ok": True}
                status = 200
            elif parsed.path.startswith("/verify"):
                path = (qs.get("path") or [""])[0]
                ok, size, detail = check_file(path)
                payload = {"ok": ok, "bytes": size, "detail": detail, "path": path}
                status = 200 if ok else 500
            elif parsed.path.startswith("/count_viewall_todos"):
                payload = count_viewall_todos()
                status = 200 if payload.get("ok") else 500
            elif parsed.path.startswith("/player_icon"):
                # 读取录音条播放/暂停图标（ / ）
                import re
                import tempfile
                import time
                from pathlib import Path
                import xml.etree.ElementTree as ET

                remote = "/sdcard/ui_player_icon.xml"
                icon = None
                detail = "none"
                for attempt in range(1, 6):
                    try:
                        subprocess.run(adb_prefix() + ["shell", "rm", "-f", remote], capture_output=True, text=True, timeout=10)
                        dump = subprocess.run(
                            adb_prefix() + ["shell", "uiautomator", "dump", remote],
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        with tempfile.TemporaryDirectory() as td:
                            local = Path(td) / "ui.xml"
                            pull = subprocess.run(
                                adb_prefix() + ["pull", remote, str(local)],
                                capture_output=True,
                                text=True,
                                timeout=30,
                            )
                            if pull.returncode != 0 or not local.exists():
                                detail = f"attempt {attempt} pull fail"
                                time.sleep(0.4)
                                continue
                            root = ET.parse(local).getroot()
                            found = []
                            for n in root.iter():
                                blob = (n.attrib.get("text") or "") + (n.attrib.get("content-desc") or "")
                                if "\uE60F" in blob:
                                    found.append("pause")
                                if "\uE606" in blob:
                                    found.append("play")
                            if found:
                                icon = found[0]
                                detail = f"ok attempt {attempt} {found}"
                                break
                            detail = f"attempt {attempt} no icon dump={(dump.stdout or '') + (dump.stderr or '')}"
                    except (OSError, subprocess.TimeoutExpired, ET.ParseError) as exc:
                        detail = f"attempt {attempt} {exc}"
                    time.sleep(0.4)
                payload = {"ok": icon is not None, "icon": icon, "detail": detail}
                status = 200 if icon is not None else 500
            elif parsed.path.startswith("/tap"):
                import time as _time

                try:
                    x = int((qs.get("x") or ["0"])[0])
                    y = int((qs.get("y") or ["0"])[0])
                except ValueError:
                    payload = {"ok": False, "detail": "x/y must be int"}
                    status = 400
                else:
                    try:
                        proc = subprocess.run(
                            adb_prefix() + ["shell", "input", "tap", str(x), str(y)],
                            capture_output=True,
                            text=True,
                            timeout=15,
                        )
                        detail = ((proc.stdout or "") + (proc.stderr or "")).replace("\r", "").strip()
                        ok = proc.returncode == 0
                        # 给 RN 一点时间吃到 tap
                        _time.sleep(0.35)
                        payload = {"ok": ok, "x": x, "y": y, "detail": detail or "ok"}
                        status = 200 if ok else 500
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        payload = {"ok": False, "detail": str(exc)}
                        status = 500
            elif parsed.path.startswith("/clear_team_downloads"):
                payload = clear_team_meeting_downloads()
                status = 200 if payload.get("ok") else 500
            elif parsed.path.startswith("/latest_team_download"):
                ext = (qs.get("ext") or [""])[0]
                payload = latest_team_download(ext)
                status = 200 if payload.get("ok") else 500
            elif parsed.path.startswith("/delete"):
                # paths= 用 | 分隔多个绝对路径；也兼容单个 path=
                raw = (qs.get("paths") or qs.get("path") or [""])[0]
                paths = [p for p in raw.split("|") if p.strip()]
                results = []
                all_ok = True
                for path in paths:
                    ok, detail = delete_file(path.strip())
                    results.append({"ok": ok, "path": path.strip(), "detail": detail})
                    all_ok = all_ok and ok
                payload = {"ok": all_ok, "deleted": sum(1 for r in results if r["ok"]), "results": results}
                status = 200 if all_ok else 500
            else:
                payload = {"ok": False, "detail": "unknown path"}
                status = 404
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            return

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve()
    elif len(sys.argv) > 1:
        ok, size, detail = check_file(sys.argv[1])
        print(size if ok else detail)
        raise SystemExit(0 if ok else 1)
    else:
        raise SystemExit("usage: verify_download_file.py --serve | <device-path>")
