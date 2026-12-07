#!/bin/bash
# ButterVox蝶舞集群工作台 · RDK X5（Linux）启动器
# 桌面图标和终端都调用它。运行环境随包带在 butterfly_station/.vendor 里
# （PySide6 6.8.0.2 arm64 + pyserial），不需要 pip，也不需要联网。
# 板子系统缺的小库由 install_rdk.sh 放进 .vendor/syslibs，这里一并加入库搜索路径。
#
# 本文件放在 butterfly_station 里面、或和 butterfly_station 并排都可以。

STATION_PY="${STATION_PYTHON:-python3}"                 # 换解释器用
STATION_DIALOG="${STATION_DIALOG:-}"                    # 可选：一段 shell 命令，启动失败的日志文本作为 $1 传给它
STATION_STARTUP_LIMIT="${STATION_STARTUP_LIMIT:-15}"    # 秒：启动后这么快就带着错误退出，算“没起来”

show_error() {
    # 从桌面图标启动时没有终端：能弹窗就弹窗。
    local text="$1"
    if [ -n "$STATION_DIALOG" ]; then
        /bin/bash -c "$STATION_DIALOG" _ "$text" 2>/dev/null
    elif command -v zenity >/dev/null 2>&1; then
        zenity --error --no-markup --width=560 --title="工作台没能启动" --text="$text" 2>/dev/null
    elif command -v xfce4-terminal >/dev/null 2>&1; then
        xfce4-terminal --hold --title="工作台没能启动" -x /bin/bash -c 'printf "%s\n" "$1"' _ "$text" 2>/dev/null
    fi
    echo "工作台没能启动：$text" >&2
}

main() {
    local self station status log pid start
    self="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")"
    self="$(cd "$(dirname "$self")" && pwd -P)" || exit 1
    if [ -f "$self/desktop.py" ]; then
        station="$self"
    elif [ -f "$self/butterfly_station/desktop.py" ]; then
        station="$self/butterfly_station"
    else
        echo "找不到工作台程序。请把本文件放到 butterfly_station 文件夹里（或和它并排）。" >&2
        exit 1
    fi
    cd "$station" || exit 1
    if [ ! -x "$(command -v "$STATION_PY" 2>/dev/null)" ]; then
        echo "找不到可用的 Python（${STATION_PY}）。RDK X5 的系统镜像自带 python3；也可以用环境变量 STATION_PYTHON 指定。" >&2
        exit 127
    fi

    # 系统缺的小库（install_rdk.sh 放进来的）优先于系统目录，只影响本程序。
    if [ -d "$station/.vendor/syslibs" ]; then
        export LD_LIBRARY_PATH="$station/.vendor/syslibs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi

    if [ -t 1 ]; then
        # 在终端里：输出直接可见。
        "$STATION_PY" desktop.py "$@"
        exit $?
    fi

    # 从桌面图标启动：没有终端，输出写进日志。启动后很快带错误码退出才算“没起来”，这时把日志末尾显示出来。
    log="$station/artifacts/runtime/startup.log"
    mkdir -p "${log%/*}" 2>/dev/null
    echo "=== $(date '+%Y-%m-%d %H:%M:%S') 启动 ===" >> "$log" 2>/dev/null
    "$STATION_PY" desktop.py "$@" >> "$log" 2>&1 &
    pid=$!
    start=$SECONDS
    while kill -0 "$pid" 2>/dev/null && [ $((SECONDS - start)) -lt "$STATION_STARTUP_LIMIT" ]; do
        sleep 0.2
    done
    wait "$pid"
    status=$?
    if [ "$status" -ne 0 ] && [ $((SECONDS - start)) -lt "$STATION_STARTUP_LIMIT" ]; then
        show_error "$(tail -n 25 "$log" 2>/dev/null)"
    fi
    exit "$status"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
