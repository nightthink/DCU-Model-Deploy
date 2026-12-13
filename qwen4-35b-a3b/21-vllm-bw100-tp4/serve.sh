#!/usr/bin/env bash
# 容器内引擎适配；宿主检查、固定来源核对及生命周期统一由包根up.sh负责。
# @engine vllm
# @version 0.33.0+dtk2610.torch2130.2612042108.g6d95a5
# @image harbor.sourcefind.cn:5443/hcu/admin/base/custom@sha256:105f64ba3609ba3638ec7d45d97c95f6a84fdb2b117baf9ca9ee62f076745b9f
# @port 8000
# @cpus 8
# @memory 128g
# @pids 512
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 HCU_QWEN4_QSA_PREDECODED=0
exec vllm serve "${MODEL_PATH:?必须提供容器模型路径}" \
  --served-model-name Qwen4-35B-A3B --tokenizer-mode qwen4 \
  --tensor-parallel-size 4 --dtype bfloat16 --max-model-len 1048576 \
  --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}" --trust-remote-code \
  --default-chat-template-kwargs '{"enable_thinking":false}' \
  --engram-config '{"cpu_offload":false}'
