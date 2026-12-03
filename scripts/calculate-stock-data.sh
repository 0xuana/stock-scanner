#!/usr/bin/env bash
set -euo pipefail

# ==================== 筛选配置：平时只修改这里 ====================
# 下面每一行是一个选项；在行首加 # 可停用，去掉 # 可启用。
# 日 daily / 周 weekly / 月 monthly，参数前缀可以互换。
# --monthly                  只展示月线列，不参与筛选
# --monthly-bars 0 4         最近五根月柱发生过金叉（0 当前柱，4 前四柱）
# --monthly-dates 2026-01-01 2026-11-30  指定日期范围发生过金叉（含首尾）
# --monthly-upcoming         包含即将金叉；单独启用时只筛即将金叉
# --monthly-bullish          额外要求当前 DIF >= DEA
# 同周期：范围金叉 或 即将金叉；不同周期：必须同时满足。
# 至少保留一个 bars / dates / upcoming / bullish 条件，只有展示项不能执行。
# 即将金叉默认连续收敛 3 次，按近期速度预计 2 根柱内交叉。
# 当前配置：月线最近五柱金叉或即将金叉，日线和周线仅展示。
# 本文件的配置独立生效；修改另一个执行脚本不会自动同步到这里。
FILTER_ARGS=(
    # --daily
    # --weekly
    # --daily-bars 0 5
    --monthly-bars 0 0
    # --monthly-upcoming
    # --weekly-bars 0 4
    # --daily-dates 2026-01-01 2026-11-30
    # --monthly-bullish
    # --convergence-steps 3
    # --upcoming-horizon 2
)
# 其他命令行参数会附加在配置后面；重复的数值或范围参数以命令行为准。
# 如需完全忽略这里的默认条件，将 --no-script-filters 放在第一个参数：
# 从项目根目录运行：./scripts/calculate-stock-data.sh --no-script-filters --daily-bars 0 10 --monthly
if [[ "${1:-}" == "--no-script-filters" ]]; then
    FILTER_ARGS=()
    shift
fi
# ==================== 筛选配置结束 ====================

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# 脚本位于 scripts，虚拟环境、缓存和日志均以项目根目录为准。
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PYTHON="${PROJECT_ROOT}/.venv/bin/python"
PID_FILE="${PROJECT_ROOT}/logs/calculate.pid"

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

"${PYTHON}" -m stock_calculator "${FILTER_ARGS[@]}" "$@" &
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
