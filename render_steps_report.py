#!/usr/bin/env python3
"""把 Maestro 的 commands.json 渲染成按测试用例分组的报告。

顶层带 label 的 runFlow 是一条测试用例。用例里带 label 的命令是具体步骤。
每个步骤有状态。失败步骤附带截图。

一次跑多个 flow（例如 ./run-maestro.sh 跑整个 .maestro）时，
会把所有 flow 的用例合并进同一份 steps.html。
"""

import html
import json
import os
import subprocess
import sys
from pathlib import Path


SKIP = {"defineVariablesCommand", "applyConfigurationCommand"}

STATUS_TEXT = {
    "pass": "通过",
    "fail": "失败",
    "warn": "警告",
    "skipped": "跳过",
}


def find_all_commands(outdir: Path):
    """按修改时间排序，保留每个 flow 目录下最新的一份 commands.json。"""
    newest_by_flow = {}
    for path in outdir.rglob("commands.json"):
        if path.stat().st_size <= 2:
            continue
        flow = path.parent.name
        prev = newest_by_flow.get(flow)
        if prev is None or path.stat().st_mtime >= prev.stat().st_mtime:
            newest_by_flow[flow] = path
    # 稳定顺序：按 flow 名，便于 TC001 在 TC002 前
    return [newest_by_flow[name] for name in sorted(newest_by_flow)]


def command_body(item):
    command = item.get("command") or {}
    if not command:
        return "", {}
    kind = next(iter(command), "")
    body = command.get(kind) or {}
    if not isinstance(body, dict):
        body = {}
    return kind, body


def own_label(body):
    label = body.get("label")
    if isinstance(label, str) and label.strip():
        return label.strip()
    return ""


def screenshot_for(item, commands_file: Path):
    meta = item.get("metadata") or {}
    artifacts = meta.get("artifacts") or []
    for artifact in artifacts:
        if artifact.get("type") == "SCREENSHOT" and artifact.get("path"):
            candidate = (commands_file.parent / artifact["path"]).resolve()
            if candidate.exists():
                return candidate
    return None


def status_of(meta):
    raw = (meta.get("status") or "").upper()
    if raw == "COMPLETED":
        return "pass"
    if raw in {"FAILED", "ERROR"}:
        return "fail"
    # 可选步骤没有触发（等待新页面、录音计时）按通过显示。真正的失败由子步骤的 FAILED 体现。
    if raw in {"COMPLETED", "WARNED"}:
        return "pass"
    if raw == "SKIPPED":
        return "skipped"
    return raw.lower() or "fail"


def case_status(case):
    statuses = [step["status"] for step in case["steps"]]
    if "fail" in statuses or case["status"] == "fail":
        return "fail"
    if statuses and all(status == "skipped" for status in statuses):
        return "skipped"
    return "pass"


def collect(items, commands_file: Path):
    cases = []
    current = None
    for item in items:
        kind, body = command_body(item)
        if kind in SKIP:
            continue
        meta = item.get("metadata") or {}
        depth = meta.get("depth") or 0
        label = own_label(body)
        status = status_of(meta)
        if depth == 0 and kind == "runFlowCommand" and label:
            current = {"name": label, "status": status, "steps": []}
            cases.append(current)
            continue
        if current is None:
            continue
        if not label and status != "fail":
            continue
        current["steps"].append(
            {
                "action": label or kind,
                "status": status,
                "shot": screenshot_for(item, commands_file) if status == "fail" else None,
            }
        )
    for case in cases:
        case["status"] = case_status(case)
    return cases


def shot_html(report: Path, image_dir: Path, flow_index, case_index, step_index, step):
    shot = step["shot"]
    if not shot:
        return "—"
    target = image_dir / (
        f"flow-{flow_index:02d}-case-{case_index:02d}-step-{step_index:02d}{shot.suffix.lower()}"
    )
    target.write_bytes(shot.read_bytes())
    rel = target.relative_to(report.parent).as_posix()
    caption = html.escape(step["action"])
    return f'<a href="{rel}"><img src="{rel}" alt="{caption}"></a>'


def app_version(outdir: Path, items):
    saved = outdir / "version.txt"
    if saved.exists():
        text = saved.read_text(encoding="utf-8").strip()
        if text:
            return text
    app_id = "com.clipto.app"
    for item in items:
        launch = (item.get("command") or {}).get("launchAppCommand") or {}
        if isinstance(launch, dict) and launch.get("appId"):
            app_id = str(launch["appId"]).strip()
            break
    try:
        devices = subprocess.check_output(["adb", "devices"], text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return ""
    connected = []
    for line in devices.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            connected.append(parts[0])
    preferred = (os.environ.get("MAESTRO_DEVICE") or os.environ.get("ANDROID_SERIAL") or "").strip()
    serial = preferred if preferred in connected else (connected[0] if connected else "")
    if not serial:
        return ""
    try:
        dump = subprocess.check_output(
            ["adb", "-s", serial, "shell", "dumpsys", "package", app_id],
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    name = ""
    code = ""
    for line in dump.splitlines():
        if "versionName=" in line and not name:
            name = line.split("versionName=", 1)[1].split()[0].strip()
        if "versionCode=" in line and not code:
            code = line.split("versionCode=", 1)[1].split()[0].strip()
    if name and code:
        version = f"{name} {code}"
    else:
        version = name or code
    if version:
        saved.write_text(version + "\n", encoding="utf-8")
    return version


def render_case_section(case, flow_index, case_index, report, image_dir, global_index):
    rows = []
    for step_index, step in enumerate(case["steps"], start=1):
        rows.append(
            "<tr class=\"{status}\">"
            "<td class=\"num\">{index}</td>"
            "<td>{action}</td>"
            "<td class=\"state\">{state}</td>"
            "<td class=\"shot\">{shot}</td>"
            "</tr>".format(
                status=step["status"],
                index=step_index,
                action=html.escape(step["action"]),
                state=STATUS_TEXT.get(step["status"], step["status"]),
                shot=shot_html(report, image_dir, flow_index, case_index, step_index, step),
            )
        )
    step_count = len(case["steps"])
    fail_count = sum(1 for step in case["steps"] if step["status"] == "fail")
    return (
        "<section class=\"case {status}\">"
        "<details{opened}>"
        "<summary>"
        "<span class=\"chevron\"></span>"
        "<span class=\"idx\">{index:02d}</span>"
        "<h2>{name}</h2>"
        "<span class=\"meta\">{steps} 步{fails}</span>"
        "<span class=\"badge\">{state}</span>"
        "</summary>"
        "<table>"
        "<thead><tr><th>步骤</th><th>操作</th><th>状态</th><th>截图</th></tr></thead>"
        "<tbody>{rows}</tbody>"
        "</table>"
        "</details>"
        "</section>".format(
            status=case["status"],
            opened=" open" if case["status"] == "fail" else "",
            index=global_index,
            name=html.escape(case["name"]),
            steps=step_count,
            fails=f"，失败 {fail_count}" if fail_count else "",
            state=STATUS_TEXT.get(case["status"], case["status"]),
            rows="".join(rows) or "<tr><td colspan=\"4\">没有带 label 的步骤</td></tr>",
        )
    )


def render(outdir: Path):
    command_files = find_all_commands(outdir)
    if not command_files:
        raise SystemExit(f"没有找到 commands.json: {outdir}")

    report = outdir / "steps.html"
    image_dir = outdir / "images"
    image_dir.mkdir(exist_ok=True)
    for old in image_dir.glob("flow-*"):
        old.unlink()
    for old in image_dir.glob("case-*"):
        old.unlink()
    for old in image_dir.glob("step-*"):
        old.unlink()

    flows = []
    all_items_for_version = []
    for commands_file in command_files:
        try:
            items = json.loads(commands_file.read_text())
        except json.JSONDecodeError:
            continue
        if not isinstance(items, list):
            continue
        all_items_for_version.extend(items)
        cases = collect(items, commands_file)
        flow_status = "fail" if any(c["status"] == "fail" for c in cases) else "pass"
        if not cases:
            # 无顶层 labeled runFlow 时，仍保留 flow 占位，避免整份报告空白
            flow_status = "fail" if any(
                status_of(item.get("metadata") or {}) == "fail" for item in items
            ) else "pass"
        flows.append(
            {
                "name": commands_file.parent.name,
                "status": flow_status,
                "cases": cases,
                "commands_file": commands_file,
            }
        )

    version = app_version(outdir, all_items_for_version)
    all_cases = [case for flow in flows for case in flow["cases"]]
    passed = sum(1 for case in all_cases if case["status"] == "pass")
    failed = sum(1 for case in all_cases if case["status"] == "fail")
    flow_passed = sum(1 for flow in flows if flow["status"] == "pass")
    flow_failed = sum(1 for flow in flows if flow["status"] == "fail")

    sections = []
    global_index = 0
    for flow_index, flow in enumerate(flows, start=1):
        case_blocks = []
        for case_index, case in enumerate(flow["cases"], start=1):
            global_index += 1
            case_blocks.append(
                render_case_section(
                    case, flow_index, case_index, report, image_dir, global_index
                )
            )
        if len(flows) == 1:
            sections.extend(case_blocks)
        else:
            sections.append(
                "<section class=\"flow {status}\">"
                "<details open>"
                "<summary class=\"flow-summary\">"
                "<span class=\"chevron\"></span>"
                "<h2 class=\"flow-title\">{name}</h2>"
                "<span class=\"meta\">{cases} 个用例</span>"
                "<span class=\"badge\">{state}</span>"
                "</summary>"
                "<div class=\"flow-body\">{body}</div>"
                "</details>"
                "</section>".format(
                    status=flow["status"],
                    name=html.escape(flow["name"]),
                    cases=len(flow["cases"]),
                    state=STATUS_TEXT.get(flow["status"], flow["status"]),
                    body="".join(case_blocks)
                    or "<p class=\"empty\">没有带 label 的顶层用例</p>",
                )
            )

    title = "测试报告" if len(flows) > 1 else flows[0]["name"]
    heading = "全部用例报告" if len(flows) > 1 else flows[0]["name"]
    summary_extra = ""
    if len(flows) > 1:
        summary_extra = f"""
    <div><b>{len(flows)}</b><span>Flow 文件</span></div>
    <div class="pass"><b>{flow_passed}</b><span>Flow 通过</span></div>
    <div class="fail"><b>{flow_failed}</b><span>Flow 失败</span></div>"""

    document = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)}</title>
  <style>
    body {{ font-family: -apple-system, "PingFang SC", sans-serif; margin: 32px auto; max-width: 1080px; color: #1d1d1f; background: #f6f7f9; }}
    h1 {{ font-size: 22px; font-weight: 650; margin: 0 0 6px; }}
    .version {{ margin: 0 0 16px; color: #3a3a3c; font-size: 15px; }}
    .summary {{ display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 24px; }}
    .summary div {{ background: #fff; border: 1px solid #e4e4e7; border-radius: 10px; padding: 12px 16px; min-width: 88px; }}
    .summary b {{ display: block; font-size: 22px; line-height: 1.2; }}
    .summary span {{ color: #666; font-size: 13px; }}
    .summary .fail b {{ color: #c62828; }}
    .summary .pass b {{ color: #2e7d32; }}
    .tools {{ display: flex; gap: 8px; margin: -8px 0 16px; }}
    .tools button {{ font: inherit; font-size: 13px; background: #fff; border: 1px solid #e4e4e7; border-radius: 8px; padding: 6px 12px; cursor: pointer; }}
    section.flow {{ background: transparent; margin: 0 0 20px; }}
    section.flow > details {{ background: #fff; border: 1px solid #e4e4e7; border-radius: 12px; overflow: hidden; }}
    .flow-summary {{ display: flex; align-items: center; gap: 12px; padding: 16px 18px; cursor: pointer; list-style: none; background: #fafafa; }}
    .flow-summary::-webkit-details-marker {{ display: none; }}
    .flow-title {{ font-size: 18px; font-weight: 700; margin: 0; flex: 1; }}
    .flow-body {{ padding: 12px 12px 4px; background: #f6f7f9; }}
    .flow-body .case {{ margin-bottom: 12px; }}
    .empty {{ margin: 8px 12px 16px; color: #666; }}
    section.case {{ background: #fff; border: 1px solid #e4e4e7; border-radius: 12px; margin: 0 0 16px; overflow: hidden; }}
    section.case summary {{ display: flex; align-items: center; gap: 12px; padding: 14px 16px; cursor: pointer; list-style: none; }}
    section.case summary::-webkit-details-marker {{ display: none; }}
    section.case details[open] summary {{ border-bottom: 1px solid #eee; }}
    .chevron {{ width: 8px; height: 8px; border-right: 2px solid #888; border-bottom: 2px solid #888; transform: rotate(-45deg); flex: none; }}
    details[open] > summary > .chevron {{ transform: rotate(45deg); }}
    section.case h2 {{ font-size: 16px; font-weight: 650; margin: 0; flex: 1; }}
    .idx {{ color: #888; font-variant-numeric: tabular-nums; }}
    .meta {{ color: #666; font-size: 13px; }}
    .badge {{ border-radius: 999px; padding: 3px 10px; font-size: 13px; font-weight: 650; }}
    section.pass .badge, .flow.pass .badge {{ background: #e7f6e9; color: #1b5e20; }}
    section.fail .badge, .flow.fail .badge {{ background: #fdecea; color: #b71c1c; }}
    section.warn .badge {{ background: #fff6e0; color: #8a5a00; }}
    section.skipped .badge {{ background: #f2f2f2; color: #666; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ padding: 10px 16px; text-align: left; vertical-align: middle; border-top: 1px solid #f0f0f0; }}
    th {{ color: #666; font-size: 13px; font-weight: 650; }}
    td.num {{ width: 56px; color: #888; }}
    td.state {{ width: 72px; }}
    tr.fail td {{ background: #fff6f5; }}
    tr.warn td {{ background: #fffaf0; }}
    tr.skipped td {{ color: #888; }}
    td.shot img {{ width: 160px; height: 100px; object-fit: cover; border: 1px solid #ddd; border-radius: 6px; background: #fff; }}
  </style>
</head>
<body>
  <h1>{html.escape(heading)}</h1>
  {f'<p class="version">版本 {html.escape(version)}</p>' if version else ''}
  <div class="summary">
    {summary_extra}
    <div><b>{len(all_cases)}</b><span>测试用例</span></div>
    <div class="pass"><b>{passed}</b><span>用例通过</span></div>
    <div class="fail"><b>{failed}</b><span>用例失败</span></div>
  </div>
  <div class="tools">
    <button type="button" id="expand-all">全部展开</button>
    <button type="button" id="collapse-all">全部收起</button>
  </div>
  {''.join(sections)}
  <script>
    document.getElementById("expand-all").onclick = function () {{
      document.querySelectorAll("details").forEach(function (item) {{ item.open = true; }});
    }};
    document.getElementById("collapse-all").onclick = function () {{
      document.querySelectorAll("details").forEach(function (item) {{ item.open = false; }});
    }};
  </script>
</body>
</html>
"""
    report.write_text(document)
    print(report)


if __name__ == "__main__":
    render(Path(sys.argv[1]).expanduser().resolve())
