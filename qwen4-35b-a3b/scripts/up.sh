#!/usr/bin/env bash
# Qwen4单线包入口；复用原合同、Worker、事件、快照和资源归还判据。
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -f "$HERE/.primary" ]; then
  printf '%s\n' '请先用build_package.sh构建并解包，再使用包根up.sh。' >&2
  exit 2
fi
. "$HERE/common/contract.sh"
. "$HERE/common/lifecycle.sh"
CFGNAME="$(<"$HERE/.primary")"
case "$CFGNAME" in 21-vllm-bw100-tp4|22-sglang-bw100-tp4) ;; *) exit 2;; esac
# 不继承其它包的内部控制入口或事件回调，状态和证据始终属于当前解包目录。
unset LC_STATE_DIR LC_UP_SH LAUNCH_CALLBACK
export PYTHONDONTWRITEBYTECODE=1 LC_MODE=docker LC_LINE="${CFGNAME:0:2}"
meta(){ sed -n "s/^# @$1 //p" "$HERE/$CFGNAME/serve.sh"; }
PKG="$(tr ' ' ':' < "$HERE/VERSION" | tr -d '\n')"
MODEL_DIR="${MODEL_DIR:-}"; GPUS="${GPUS:-}"; HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-$(meta port)}"
IMAGE="${IMAGE:-$(meta image)}"; IMAGE_REFERENCE="$IMAGE"
CPUS="${CPUS:-$(meta cpus)}"; MEMORY="${MEMORY:-$(meta memory)}"; PIDS="${PIDS:-$(meta pids)}"
SHM_SIZE="${SHM_SIZE:-}"; MEM_FRACTION="${MEM_FRACTION:-0.78}"
COMMAND_TIMEOUT="${COMMAND_TIMEOUT:-30}"; MODEL_TIMEOUT="${MODEL_TIMEOUT:-1800}"
START_TIMEOUT="${START_TIMEOUT:-7200}"; REQUEST_TIMEOUT="${REQUEST_TIMEOUT:-60}"
STOP_TIMEOUT="${STOP_TIMEOUT:-300}"; PREPARE_TIMEOUT="${PREPARE_TIMEOUT:-3600}"
C_KEYS=(MODEL_DIR GPUS HOST PORT IMAGE IMAGE_REFERENCE CPUS MEMORY PIDS SHM_SIZE COMMAND_TIMEOUT MODEL_TIMEOUT START_TIMEOUT REQUEST_TIMEOUT STOP_TIMEOUT PREPARE_TIMEOUT)
[[ "$CFGNAME" = 22-* ]] && C_KEYS+=(MEM_FRACTION)
action="${1:-start}"
case "$action" in *=*) action=start;; *) [ $# = 0 ] || shift;; esac
WL=""; WI=""
FOLLOW=0
if [ "$action" = __worker ]; then WL="$1"; WI="$2"; PORT="$3"; GPUS="$4"; shift 4; fi
for pair in "$@"; do
  if [ "$action" = logs ] && [[ "$pair" = -f || "$pair" = --follow ]]; then FOLLOW=1; continue; fi
  key="${pair%%=*}"
  case "$key" in
    MODEL_DIR|GPUS|HOST|PORT|IMAGE|CPUS|MEMORY|PIDS|SHM_SIZE|COMMAND_TIMEOUT|MODEL_TIMEOUT|START_TIMEOUT|REQUEST_TIMEOUT|STOP_TIMEOUT|PREPARE_TIMEOUT) ;;
    MEM_FRACTION) [[ "$CFGNAME" = 22-* ]] || exit 2;;
    IMAGE_REFERENCE) [[ "$action" = __worker || "$action" = __run || "$action" = __stages ]] || exit 2;;
    *) printf '不支持的配置或动作参数：%s\n' "$key" >&2; exit 2;;
  esac
  [[ "$pair" = *=* ]] || exit 2
  printf -v "$key" '%s' "${pair#*=}"
done
[[ "$PORT" =~ ^[0-9]+$ ]] || exit 2
for key in COMMAND_TIMEOUT MODEL_TIMEOUT START_TIMEOUT REQUEST_TIMEOUT STOP_TIMEOUT PREPARE_TIMEOUT; do
  [[ "${!key}" =~ ^[1-9][0-9]*$ ]] || { printf '%s必须为正整数\n' "$key" >&2; exit 2; }
done
((10#$PORT >= 1 && 10#$PORT <= 65535)) || exit 2
PORT="$((10#$PORT))"
NAME="01ma.cli-model-svc-q4-${LC_LINE}-${PKG##*-d}-$PORT"
DOCKER_BIN="$(command -v docker || true)"
docker(){
  local limit="$COMMAND_TIMEOUT"
  [ "${1:-}" != stop ] || limit=$((STOP_TIMEOUT + 10))
  [ "${1:-}" != exec ] || limit=$((REQUEST_TIMEOUT + COMMAND_TIMEOUT))
  [ -n "$DOCKER_BIN" ] || { printf '%s\n' '缺少docker命令或当前用户无访问权限。' >&2; return 1; }
  timeout --foreground --kill-after=5 "$limit" "$DOCKER_BIN" "$@"
}
runtime(){ timeout --foreground --kill-after=5 "$MODEL_TIMEOUT" python3 -B "$HERE/runtime.py" "$@"; }
emit(){ printf 'STATE=%s CODE=%s MSG=%s PORT=%s LAUNCH_ID=%s\n' "$1" "$2" "$3" "$PORT" "${SLID:-}"; return "$2"; }
cfg_args(){ CFGARGS=(); local key; for key in "${C_KEYS[@]}"; do CFGARGS+=("$key=${!key}"); done; }
apply_values(){
  [ "${#VALUES[@]}" -gt 0 ] || return 1
  [ "${VALUES[${#VALUES[@]}-1]:-}" = __OK__=1 ] || return 1
  local pair key
  for pair in "${VALUES[@]}"; do
    key="${pair%%=*}"; [ "$key" != __OK__ ] || continue
    case " ${C_KEYS[*]} CID RUNNING LABELS " in *" $key "*) printf -v "$key" '%s' "${pair#*=}";; *) return 1;; esac
  done
}
snapshot(){
  SLID="$(lc_read_snapshot_field "$PORT" launch_id 2>/dev/null || true)"
  SSTATE="$(lc_read_snapshot_field "$PORT" state 2>/dev/null || true)"
  SREASON="$(lc_read_snapshot_field "$PORT" reason 2>/dev/null || true)"
  STAGE=""
  if [ -n "$SLID" ] && [ -f "$HERE/logs/worker-$SLID.log" ]; then
    STAGE="$(sed -n 's/^阶段：//p' "$HERE/logs/worker-$SLID.log" | tail -n 1)"
  fi
}
worker_live_ro(){
  local pid command
  pid="$(<"$(lc_pidfile "$SLID")")" 2>/dev/null || return 1
  [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null || return 1
  command="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)" || return 1
  [[ "$command" = *"$HERE/up.sh __worker $SLID "* ]]
}
observe(){
  INFO="$(docker inspect "${1:-$NAME}")" || return 1
  mapfile -d '' -t VALUES < <(python3 -B "$HERE/runtime.py" owner "$SLID" "$PORT" <<<"$INFO")
  apply_values && ct_is_ours "$LABELS" "$LC_LINE" "$PKG"
}
restore(){
  mapfile -d '' -t VALUES < <(python3 -B "$HERE/runtime.py" recover "$SLID" "$PORT" <<<"$INFO")
  apply_values
}
state(){
  snapshot
  [ -n "$SLID" ] || { emit STOPPED 51 尚无本包实例; return $?; }
  printf 'SNAPSHOT_STATE=%s REASON=%s STAGE=%s\n' "$SSTATE" "$SREASON" "${STAGE:-尚无阶段证据}"
  if [ "$SSTATE" = STARTING ] && worker_live_ro; then emit STARTING 20 后台启动中，详见Worker日志; return $?; fi
  observe || { emit FAILED 22 容器缺失或归属互证失败，未进行修改; return $?; }
  printf 'OWNERSHIP=verified CONTAINER_ID=%s\n' "$CID"
  restore || { emit FAILED 22 原容器配置不完整，不能以默认值补齐; return $?; }
  printf 'HOST=%s GPUS=%s IMAGE=%s CPUS=%s MEMORY=%s PIDS=%s\n' "$HOST" "$GPUS" "$IMAGE" "$CPUS" "$MEMORY" "$PIDS"
  if [ "$RUNNING" = 0 ]; then
    [ "$SSTATE" != STOPPED ] || { emit STOPPED 51 已停止，保留原容器配置; return $?; }
    emit FAILED 22 服务进程已退出，不能复用旧READY; return $?
  fi
  [ "$SSTATE" = READY ] || { emit FAILED 22 启动链未证明完成，不能仅凭容器运行判定READY; return $?; }
  docker exec "$CID" python3 -B /kit/runtime.py attest || { emit FAILED 22 当前服务未通过身份与配置自证; return $?; }
  emit READY 0 本次服务自证通过，基础就绪不等于图片和1M验收
}
load_carrier(){ . "$HERE/lib/stages.sh"; [ "$_D" = docker ]; }
stop_instance(){
  snapshot
  if [ -z "$SLID" ]; then
    local holders
    holders="$(docker ps -a --filter "name=^/${NAME}$" --format '{{.ID}}')" || { emit FAILED 22 无法核对同名容器; return $?; }
    [ -z "$holders" ] || { emit FAILED 22 同名容器存在但快照缺失，拒绝处理未知归属; return $?; }
    emit STOPPED 51 尚无本包实例，未清理任何资源; return $?
  fi
  observe || { emit FAILED 22 无法证明容器归属，拒绝停止; return $?; }
  local target="$CID" mine="" baseline
  lc_stop_worker "$SLID" "$SSTATE" || { emit FAILED 22 "${LC_STOP_REASON:-Worker停止未确认}"; return $?; }
  observe "$target" && load_carrier && runtime gpu-sysfs || { emit FAILED 22 停止前核对失败; return $?; }
  baseline="$(kfd_others "$CID")" || return 22
  [ "$RUNNING" = 0 ] || mine="$(carrier_pids "$CID")" || return 22
  carrier_unmanage "$CID" && carrier_stop "$CID" "$STOP_TIMEOUT" || { emit FAILED 22 Docker停止未确认，保留证据; return $?; }
  observe "$target" && [ "$RUNNING" = 0 ] || { emit FAILED 22 容器仍在运行或身份改变; return $?; }
  # 复用原S9判据，只等待本实例的上下文消失，不要求同机其它实例归零。
  if ! stage9_wait_resources "$STOP_TIMEOUT" "$baseline" "$mine"; then
    export LC_GPUS="$(lc_read_snapshot_field "$PORT" GPUS)"
    lc_write_snapshot "$PORT" "$SLID" "$IID" FAILED 22 stop_resources_unproved "GPUS=$LC_GPUS"
    lc_emit_event "$SLID" "$IID" "$PORT" FAILED 22 stop_resources_unproved
    emit FAILED 22 GPU句柄未确认释放，保留容器及证据; return $?
  fi
  export LC_GPUS="$(lc_read_snapshot_field "$PORT" GPUS)"
  lc_write_snapshot "$PORT" "$SLID" "$IID" STOPPED 51 stopped "GPUS=$LC_GPUS"
  lc_emit_event "$SLID" "$IID" "$PORT" STOPPED 51 stopped
  emit STOPPED 51 已停止且资源归还，原容器配置保留
}
run_service(){
  printf '%s\n' '阶段：完整包与固定模型内容核验'
  runtime verify-kit && runtime verify-model "$MODEL_DIR" || return 1
  printf '%s\n' '阶段：KFD占用及宿主端口核对'
  runtime gpu-free "$GPUS" || return 1
  local listeners
  listeners="$(timeout "$COMMAND_TIMEOUT" ss -H -4 -ltn "sport = :$PORT")" || return 1
  [ -z "$listeners" ] || { printf '%s\n' '端口已有监听，拒绝驱逐。'; return 1; }
  local -a command=(create --pull=never --restart=no --name "$NAME" --network host
    --label publisher=01ma --label "pkg=$PKG" --label "line=$LC_LINE" --label "launch_id=$LAUNCH_ID" --label "port=$PORT"
    --cpus "$CPUS" --memory "$MEMORY" --pids-limit "$PIDS"
    --volume "$HERE:/kit:ro" --volume "$MODEL_DIR:/model:ro" --entrypoint bash)
  [ -z "$SHM_SIZE" ] || command+=(--shm-size "$SHM_SIZE")
  if [ "$LC_LINE" = 21 ]; then command+=(--read-only --cap-drop ALL --security-opt no-new-privileges --device /dev/kfd --device /dev/dri --tmpfs /tmp:rw,nosuid,nodev)
  else command+=(--ipc host --privileged --init=false); fi
  local key
  for key in HOST PORT IMAGE_REFERENCE COMMAND_TIMEOUT MODEL_TIMEOUT START_TIMEOUT REQUEST_TIMEOUT STOP_TIMEOUT PREPARE_TIMEOUT; do command+=(--env "$key=${!key}"); done
  command+=(--env MODEL_PATH=/model --env "HIP_VISIBLE_DEVICES=$GPUS")
  [ "$LC_LINE" != 22 ] || command+=(--env "MEM_FRACTION=$MEM_FRACTION")
  command+=("$IMAGE" /kit/container.sh /kit "$CFGNAME")
  CID="$(docker "${command[@]}")" || return 1
  [[ "$CID" =~ ^[0-9a-f]{64}$ ]] || return 1
  SLID="$LAUNCH_ID"; observe "$CID" && docker start "$CID" || return 1
  printf '%s\n' '阶段：等待本次进程、监听、引擎、模型、1M配置和真实短请求自证'
  local deadline=$((SECONDS + START_TIMEOUT)) rc
  while ((SECONDS < deadline)); do
    observe "$CID" && [ "$RUNNING" = 1 ] || return 1
    docker exec "$CID" python3 -B /kit/runtime.py attest smoke; rc=$?
    [ "$rc" != 0 ] || return 0
    [ "$rc" = 20 ] || return "$rc"
    sleep 1
  done
  printf '%s\n' '就绪等待超时，保留容器与原始日志。' >&2
  return 124
}

case "$action" in
  state|status) state; exit $?;;
  logs)
    snapshot; [ -n "$SLID" ] || exit 51
    [ ! -f "$HERE/logs/worker-$SLID.log" ] || tail -n 80 "$HERE/logs/worker-$SLID.log"
    observe || exit 22
    LOGARGS=(logs --tail 80); [ "$FOLLOW" = 0 ] || LOGARGS+=(--follow)
    docker "${LOGARGS[@]}" "$CID"; exit $?;;
  __run)
    snapshot; [ -n "$SLID" ] && [ "$SLID" = "${LAUNCH_ID:-}" ] || exit 22
    cfg_args
    exec timeout --foreground --kill-after=5 "$((START_TIMEOUT + MODEL_TIMEOUT + COMMAND_TIMEOUT * 5))" bash "$HERE/up.sh" __stages "${CFGARGS[@]}";;
  __stages)
    snapshot; [ -n "$SLID" ] && [ "$SLID" = "${LAUNCH_ID:-}" ] || exit 22
    export LC_GPUS="$GPUS"
    run_service; exit $?;;
  __worker)
    SLID="$WL"; snapshot; [ "$SLID" = "$WL" ] || exit 22
    lc_write_pid "$WL" "$$"
    trap 'lc_clear_pid "$WL" "$$"' EXIT
    cfg_args
    lc_worker_run "$CFGNAME" "$PORT" "$WL" "$WI" "$GPUS" "${CFGARGS[@]}"; exit $?;;
  start|restart|stop) ;;
  *) printf '%s\n' '仅支持start、state/status、logs、restart、stop。' >&2; exit 2;;
esac

dependencies=(python3 timeout flock)
[ "$action" = stop ] || dependencies+=(setsid nohup ss)
for dependency in "${dependencies[@]}"; do command -v "$dependency" >/dev/null || { printf '缺少依赖：%s\n' "$dependency" >&2; exit 2; }; done
docker info >/dev/null || exit 22
IID="$(lc_new_id)"
mkdir -p "$(lc_dir)" "$HERE/logs"
exec 9>"$(lc_dir)/control.lock"
flock -w "$COMMAND_TIMEOUT" 9 || exit 22
if [ "$action" = stop ]; then stop_instance; exit $?; fi
if [ "$action" = restart ]; then
  snapshot
  [ -n "$SLID" ] && observe && restore || { emit FAILED 22 原容器不存在、配置不全或归属不明，拒绝重启; exit $?; }
  cfg_args
  mapfile -d '' -t VALUES < <(runtime normalize "${CFGARGS[@]}")
  apply_values || exit 22
  IMAGE_INFO="$(docker image inspect "$IMAGE")" || exit 22
  old="$CID"
  stop_instance; rc=$?; [ "$rc" = 51 ] || exit "$rc"
  observe "$old" && [ "$RUNNING" = 0 ] && carrier_remove "$old" || exit 22
else IMAGE_REFERENCE="$IMAGE"; fi
cfg_args
mapfile -d '' -t VALUES < <(runtime normalize "${CFGARGS[@]}")
apply_values || exit 2
cfg_args
IMAGE_INFO="$(docker image inspect "$IMAGE")" || exit 22
IMAGE="$(python3 -B "$HERE/runtime.py" image "$IMAGE" <<<"$IMAGE_INFO")" || exit 22
cfg_args
runtime verify-kit || exit 22
IDENTITY="$(ct_identity "$MODEL_DIR" "$GPUS" docker "$PORT")"
CONFIG_HASH="$(printf '%s\0' "${CFGARGS[@]}" | sha256sum | cut -d ' ' -f1)"
snapshot
if INFO="$(docker inspect "$NAME" 2>/dev/null)"; then
  [ -n "$SLID" ] && observe || { emit FAILED 22 同名实例归属未知，拒绝覆盖; exit $?; }
  previous="$(python3 -B "$HERE/runtime.py" identity "$SLID" "$PORT" <<<"$INFO")" || exit 22
  decision="$(ct_decide "$IDENTITY" "$previous" "$SSTATE" own)" || { emit FAILED 22 "$decision"; exit $?; }
  if [ "$RUNNING" = 1 ]; then
    python3 -B "$HERE/runtime.py" same "$SLID" "$PORT" "${CFGARGS[@]}" <<<"$INFO" || { emit FAILED 22 配置不同，请先停止再启动；restart只恢复原配置; exit $?; }
    state; exit $?
  fi
  stop_instance; rc=$?; [ "$rc" = 51 ] || exit "$rc"
  observe && [ "$RUNNING" = 0 ] && carrier_remove "$CID" || exit 22
elif [ "$SSTATE" = STARTING ] && worker_live_ro; then
  [ "$(lc_read_snapshot_field "$PORT" config_hash)" = "$CONFIG_HASH" ] || { emit FAILED 22 活动Worker配置不同，拒绝覆盖账本; exit $?; }
  emit STARTING 20 已有同配置Worker，不重复派发; exit $?
fi
for file in "$(lc_dir)"/snapshot-*.json; do
  [ -f "$file" ] || continue
  other="${file##*/snapshot-}"; other="${other%.json}"
  [ "$other" != "$PORT" ] || continue
  if [ "$(lc_read_snapshot_field "$other" state)" = STARTING ] && [ "$(ct_gpu_relation "$GPUS" "$(lc_read_snapshot_field "$other" GPUS)")" != disjoint ]; then
    emit FAILED 22 其它端口的启动账本占有所选卡组，拒绝并发抢占; exit $?
  fi
done
SLID="$(lc_new_id)"; export LC_GPUS="$GPUS"
lc_write_snapshot "$PORT" "$SLID" "$IID" STARTING 20 start_dispatched "GPUS=$GPUS" "identity=$IDENTITY" "config_hash=$CONFIG_HASH"
lc_emit_event "$SLID" "$IID" "$PORT" STARTING 20 start_dispatched
WORKER_LOG="$HERE/logs/worker-$SLID.log"
export WORKER_LOG
setsid nohup bash "$HERE/up.sh" __worker "$SLID" "$IID" "$PORT" "$GPUS" "${CFGARGS[@]}" 9>&- >>"$WORKER_LOG" 2>&1 </dev/null &
lc_write_pid "$SLID" "$!"
emit STARTING 20 已派发后台启动，尚未证明服务就绪
exit $?
