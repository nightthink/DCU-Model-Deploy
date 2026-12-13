#!/usr/bin/env bash
# 容器内正式适配：复用固定参考的参数构造，只通过已披露补丁增加前台模式。
# @engine sglang
# @version 0.5.18+dtk2604.torch2110.2609201917.g2b8d2b
# @image harbor.sourcefind.cn:5443/hcu/admin/base/custom@sha256:35925278f0cbe5e21c9c1bf94d8b39f9272fb5a7d71e985a21d5072fe3e2ed49
# @port 30400
# @cpus 32
# @memory 220g
# @pids 8192
set -euo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export MODEL_PATH="${MODEL_PATH:?必须提供容器模型路径}"
export HOST="${HOST:-0.0.0.0}" PORT="${PORT:-30400}"
export DTYPE=bfloat16 TP=4 CONTEXT_LENGTH=1048576 MEM_FRACTION="${MEM_FRACTION:-0.78}"
export Q4_LM_ONLY=0 Q4_OVERLAY=0 LOAD_FORMAT='' SKIP_PORT_CHECK=0 TRUST_REMOTE_CODE=1
export EXTRA_ARGS='--served-model-name Qwen4-35B-A3B --default-chat-template-kwargs {"enable_thinking":false}'
exec bash "$KIT/third_party/qwen4-port/dcu/start_qwen4.sh" --foreground
