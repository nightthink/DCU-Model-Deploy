#!/usr/bin/env bash
# 仅构建已准备资产；不隐式下载、安装依赖或连接Docker。
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec timeout "${BUILD_TIMEOUT:-300}" python3 -B "$HERE/tools/prepare_assets.py" build "$@"
