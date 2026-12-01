#!/usr/bin/env bash
# RB-22 复现总入口：为每份脚本起一个「全新隔离库 + 故障注入开启」的后端实例，跑完即销。
# 这样夹具互不污染，也不依赖带病服务上不可靠的收口/清场接口。
# 用法：scripts/rb22/run-all.sh
set -u

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/.venv/bin/python"
WORK="$(mktemp -d -t rb22-run-XXXXXX)"
PORT_BASE=12510
SCRIPTS=(01-status-progress-consistency 02-post-rollback-guard 03-rollback-stamp-interleave 04-idle-misclick)

overall=0
pids=()

cleanup() {
  for pid in "${pids[@]:-}"; do kill "$pid" >/dev/null 2>&1 || true; done
  rm -rf "$WORK"
}
trap cleanup EXIT

for i in "${!SCRIPTS[@]}"; do
  name="${SCRIPTS[$i]}"
  port=$((PORT_BASE + i))
  db="$WORK/$name.db"
  echo "############################################################"
  echo "# 场景 $((i+1)): $name  (库 $db, 端口 $port)"
  echo "############################################################"
  ( cd "$ROOT/backend" && TIMESLEW_DB="$db" TIMESLEW_ALLOW_FAULT_INJECT=1 \
      "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$port" --log-level warning ) \
      >"$WORK/$name.log" 2>&1 &
  pid=$!
  pids+=("$pid")

  ready=0
  for _ in $(seq 1 50); do
    if curl -s "http://127.0.0.1:$port/api/健康" >/dev/null 2>&1; then ready=1; break; fi
    if ! kill -0 "$pid" 2>/dev/null; then echo "后端启动失败，见 $name.log"; cat "$WORK/$name.log"; break; fi
    sleep 0.3
  done
  if [ "$ready" != 1 ]; then echo "后端未就绪"; overall=1; continue; fi

  # 每个隔离库补到 8 台设备：带病代码下回滚会把设备永久卡在「校时中/在途」，
  # 同一台设备开不出第二单，因此每个独立子流程各领一台干净设备。
  TIMESLEW_DB="$db" "$PY" -I - <<'PY'
import os, sqlite3
c = sqlite3.connect(os.environ["TIMESLEW_DB"])
have = {r[0] for r in c.execute("SELECT id FROM devices")}
base = 1_700_000_000_000
for i in range(3, 9):
    if i not in have:
        c.execute(
            "INSERT INTO devices(name, local_ms, drift_ppm, sync_state, note) VALUES (?,?,?,?,?)",
            (f"复现设备-{i}", base + i * 100, 0, "空闲", "RB-22 隔离夹具"),
        )
c.commit()
c.close()
PY

  RB22_BASE="http://127.0.0.1:$port" node "$ROOT/scripts/rb22/$name.mjs"
  rc=$?
  if [ "$rc" != 0 ]; then overall=1; fi

  kill "$pid" >/dev/null 2>&1 || true
  wait "$pid" 2>/dev/null || true
done

echo
if [ "$overall" = 0 ]; then
  echo "================ 全部场景通过：回滚收口一致 ================"
else
  echo "================ 存在场景失败：RB-22 复现 ================"
fi
exit "$overall"
