#!/usr/bin/env bash
# 本实例容器内准备；适配只写容器层和/tmp，末尾由真实服务接管PID 1。
set -eo pipefail
KIT="${1:?必须提供包挂载位置}"
CFGNAME="${2:?必须提供线路目录}"
if [ -f /opt/dtk/env.sh ]; then . /opt/dtk/env.sh; fi
set -u
unset HSA_OVERRIDE_GFX_VERSION ROCR_VISIBLE_DEVICES
unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY
export HOME=/tmp XDG_CACHE_HOME=/tmp/cache HF_HOME=/tmp/huggingface
export TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/torchinductor
export QWEN4PORT_STATE_DIR=/tmp/qwen4-port-state PYTHONDONTWRITEBYTECODE=1
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
cd /tmp
printf '%s\n' '阶段：实际引擎版本和四张gfx936设备核验'
timeout --kill-after=5 "$COMMAND_TIMEOUT" python3 -B "$KIT/runtime.py" device
if [[ "$CFGNAME" = 22-* ]]; then
  printf '%s\n' '阶段：固定参考apply与完整适用preflight（跳过项单列）'
  timeout --kill-after=5 "$PREPARE_TIMEOUT" python3 -B "$KIT/preflight.py" "$KIT"
fi
printf '%s\n' '阶段：前台正式服务'
exec bash "$KIT/$CFGNAME/serve.sh"
