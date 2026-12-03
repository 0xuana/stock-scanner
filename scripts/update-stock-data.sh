#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# 脚本位于 scripts，虚拟环境、缓存和日志均以项目根目录为准。
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PYTHON="${PROJECT_ROOT}/.venv/bin/python"
PID_FILE="${PROJECT_ROOT}/logs/update.pid"

cd "${PROJECT_ROOT}"

if [[ "${1:-}" == "stop" ]]; then
    if [[ ! -f "${PID_FILE}" ]]; then
        echo "扫描器未在运行（未找到 PID 文件）。" >&2
        exit 1
    fi
    read -r scanner_pid < "${PID_FILE}"
    if [[ ! "${scanner_pid}" =~ ^[0-9]+$ ]] || ! kill -0 "${scanner_pid}" 2>/dev/null; then
        rm -f -- "${PID_FILE}"
        echo "扫描器未在运行（已清理过期 PID 文件）。" >&2
        exit 1
    fi
    kill -INT "${scanner_pid}"
    echo "已向扫描器 ${scanner_pid} 发送中断信号；如未退出，再执行一次 stop 将强制终止。"
    exit 0
fi

if [[ ! -x "${PYTHON}" ]]; then
    echo "$(date '+%F %T') ERROR 未找到虚拟环境 Python。" >&2
    echo "$(date '+%F %T') ERROR 请先创建 .venv 并安装项目依赖。" >&2
    exit 1
fi

mkdir -p "$(dirname -- "${PID_FILE}")"
if [[ -f "${PID_FILE}" ]]; then
    read -r existing_pid < "${PID_FILE}"
    if [[ "${existing_pid}" =~ ^[0-9]+$ ]] && kill -0 "${existing_pid}" 2>/dev/null; then
        echo "扫描器已在运行（PID ${existing_pid}）。" >&2
        exit 1
    fi
fi

"${PYTHON}" -m stock_updater "$@" &
SCANNER_PID=$!
echo "${SCANNER_PID}" > "${PID_FILE}"

cleanup() {
    if [[ -f "${PID_FILE}" ]]; then
        read -r recorded_pid < "${PID_FILE}"
        if [[ "${recorded_pid}" == "${SCANNER_PID}" ]]; then
            rm -f -- "${PID_FILE}"
        fi
    fi
}
trap cleanup EXIT

wait "${SCANNER_PID}"
