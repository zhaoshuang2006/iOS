#!/bin/zsh
set -euo pipefail

ROOT="/Users/zhaoshuang/Downloads/autotest"
export JAVA_HOME="$HOME/.local/jdk-17/Contents/Home"
export ANDROID_HOME="$HOME/Library/Android/sdk"
export PATH="$JAVA_HOME/bin:$HOME/.maestro/bin:$ANDROID_HOME/platform-tools:$PATH"

stamp="$(date +%Y%m%d-%H%M%S)"
outdir="$ROOT/reports/$stamp"
mkdir -p "$outdir"

if [[ $# -eq 0 ]]; then
  set -- "$ROOT/.maestro"
fi

# 优先 MAESTRO_DEVICE；未设置时自动选当前已连接设备（避免默认 emulator-5554 未开）
pick_android_device() {
  if [[ -n "${MAESTRO_DEVICE:-}" ]]; then
    print -r -- "$MAESTRO_DEVICE"
    return
  fi
  local devices=()
  local serial
  while IFS= read -r serial; do
    [[ -n "$serial" ]] && devices+=("$serial")
  done < <(adb devices | awk 'NR>1 && $2=="device" {print $1}')
  if (( ${#devices[@]} == 0 )); then
    print -u2 -- "没有已连接的 Android 设备。请先 adb devices，或 export MAESTRO_DEVICE=<设备ID>"
    exit 1
  fi
  if (( ${#devices[@]} > 1 )); then
    print -u2 -- "检测到多台设备，默认使用: ${devices[1]}（可用 MAESTRO_DEVICE 指定）"
  fi
  print -r -- "${devices[1]}"
}
device="$(pick_android_device)"
web=0
android=0
for arg in "$@"; do
  if [[ -f "$arg" ]]; then
    if grep -q '^url:' "$arg"; then
      web=1
    fi
    if grep -q '^appId:' "$arg"; then
      android=1
    fi
  fi
done
if [[ "$web" -eq 1 && "$android" -eq 0 ]]; then
  device="chromium"
fi
print -u2 -- "使用设备: $device"

resolve_app_id() {
  local arg id file
  for arg in "$@"; do
    if [[ -f "$arg" ]]; then
      id="$(awk '/^appId:/{print $2; exit}' "$arg")"
      if [[ -n "$id" ]]; then
        print -r -- "$id"
        return
      fi
    elif [[ -d "$arg" ]]; then
      file="$(grep -l '^appId:' "$arg"/*.yaml "$arg"/*.yml 2>/dev/null | head -1 || true)"
      if [[ -n "$file" ]]; then
        id="$(awk '/^appId:/{print $2; exit}' "$file")"
        if [[ -n "$id" ]]; then
          print -r -- "$id"
          return
        fi
      fi
    fi
  done
  print -r -- "com.clipto.app"
}

write_app_version() {
  local outdir="$1"
  local serial="$2"
  local app_id="$3"
  local dump name code
  [[ "$serial" == "chromium" ]] && return 0
  dump="$(adb -s "$serial" shell dumpsys package "$app_id" 2>/dev/null || true)"
  name="$(print -r -- "$dump" | sed -n 's/.*versionName=\([^[:space:]]*\).*/\1/p' | head -1)"
  code="$(print -r -- "$dump" | sed -n 's/.*versionCode=\([^[:space:]]*\).*/\1/p' | head -1)"
  if [[ -n "$name" && -n "$code" ]]; then
    print -r -- "$name $code" > "$outdir/version.txt"
  elif [[ -n "$name" ]]; then
    print -r -- "$name" > "$outdir/version.txt"
  fi
}

app_id="$(resolve_app_id "$@")"
write_app_version "$outdir" "$device" "$app_id"

needs_mail=0
needs_download_verify=0
for arg in "$@"; do
  if grep -R -q --include='*.yaml' --include='*.yml' -E 'fetch_email_code\.js|fetch_share_email\.js|mark_share_send_time\.js|mark_send_time\.js' "$arg" 2>/dev/null; then
    needs_mail=1
  fi
  if grep -R -q --include='*.yaml' --include='*.yml' -E 'verify_download_file\.js|delete_download_files\.js|count_viewall_todos\.js|tap_player_play\.js|prepare_team_downloads\.js' "$arg" 2>/dev/null; then
    needs_download_verify=1
  fi
done
mail_pid=""
if [[ "$needs_mail" -eq 1 ]]; then
  if ! curl --max-time 1 -sf "http://127.0.0.1:8765/health" >/dev/null; then
    python3 "$ROOT/.maestro/fetch_email_code.py" --serve >/tmp/clipto-mail-server.log 2>&1 &
    mail_pid=$!
    for _ in {1..25}; do
      curl --max-time 1 -sf "http://127.0.0.1:8765/health" >/dev/null && break
      sleep 0.2
    done
  fi
  curl --max-time 90 -sf "http://127.0.0.1:8765/baseline" >/dev/null || true
fi
download_verify_pid=""
if [[ "$needs_download_verify" -eq 1 ]]; then
  if ! curl --max-time 1 -sf "http://127.0.0.1:8767/health" >/dev/null; then
    MAESTRO_DEVICE="${MAESTRO_DEVICE:-}" ANDROID_SERIAL="${ANDROID_SERIAL:-${MAESTRO_DEVICE:-}}" \
      python3 "$ROOT/.maestro/verify_download_file.py" --serve >/tmp/clipto-download-verify.log 2>&1 &
    download_verify_pid=$!
    for _ in {1..25}; do
      curl --max-time 1 -sf "http://127.0.0.1:8767/health" >/dev/null && break
      sleep 0.2
    done
  fi
fi
cleanup_helpers() {
  if [[ -n "$mail_pid" ]]; then
    kill "$mail_pid" >/dev/null 2>&1 || true
  fi
  if [[ -n "$download_verify_pid" ]]; then
    kill "$download_verify_pid" >/dev/null 2>&1 || true
  fi
}
trap cleanup_helpers EXIT

set +e
"$HOME/.maestro/bin/maestro" test \
  --format HTML-DETAILED \
  --output "$outdir/report.html" \
  --test-output-dir "$outdir/artifacts" \
  --device "$device" \
  "$@"
code=$?
set -e

if [[ ! -s "$outdir/version.txt" ]]; then
  write_app_version "$outdir" "$device" "$app_id"
fi

python3 "$ROOT/render_steps_report.py" "$outdir"
echo "报告: $outdir/steps.html"
open "$outdir/steps.html"
exit "$code"
