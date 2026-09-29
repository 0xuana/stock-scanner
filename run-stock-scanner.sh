#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${SCRIPT_DIR}/.venv/bin/python"

cd "${SCRIPT_DIR}"

if [[ ! -x "${PYTHON}" ]]; then
    echo "$(date '+%F %T') ERROR 未找到虚拟环境 Python：${PYTHON}" >&2
    echo "$(date '+%F %T') ERROR 请先在 ${SCRIPT_DIR} 创建 .venv 并安装项目依赖。" >&2
    exit 1
fi

exec "${PYTHON}" -m stock_scanner.scanner "$@"
