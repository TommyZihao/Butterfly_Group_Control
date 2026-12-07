#!/bin/bash
# ButterVox蝶舞集群工作台 · Mac 双击启动器（换哪台 Mac 都能用）
# 第一次双击会在 butterfly_station/.venv_mac 里自动建好运行环境，之后每次双击直接开。
# 本文件放在 butterfly_station 里面、或和 butterfly_station 并排都可以。

PYSIDE_PIN="PySide6-Essentials==6.10.3"   # Mac 自带 Python 3.9 能装的最高版本；6.12.1 要 Python 3.10+
PYSERIAL_REQ="pyserial>=3.5,<4"
PIP_INDEX="https://pypi.tuna.tsinghua.edu.cn/simple"
SYS_PY=/usr/bin/python3
CLT_PY=/Library/Developer/CommandLineTools/usr/bin/python3
XCODE_SELECT=/usr/bin/xcode-select

pause() { read -r -p "按回车关闭窗口..."; }
fail() { echo "$1"; pause; exit 1; }

tools_installed() { "$XCODE_SELECT" -p >/dev/null 2>&1; }

py_usable() {
    [ -x "$1" ] && "$1" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1
}

find_base_python() {
    local c
    for c in "$SYS_PY" "$CLT_PY" "$(command -v python3 2>/dev/null)"; do
        # 没装开发者工具时，系统的 python3 只是个占位程序，一运行就弹安装窗：先不碰它
        [ "$c" = "$SYS_PY" ] && ! tools_installed && continue
        py_usable "$c" && { echo "$c"; return 0; }
    done
    return 1
}

env_ok() { [ -x "$PY" ] && "$PY" -c "import PySide6.QtWidgets, serial" >/dev/null 2>&1; }

ensure_env() {
    env_ok && return 0
    local base
    echo "首次运行：正在准备运行环境（只需这一次，约几分钟，需要联网下载约 110 MB）。"
    base=$(find_base_python) || {
        echo
        echo "这台 Mac 还没有可用的 Python。它随 Apple 的“命令行开发者工具”一起提供，装一次就行，大约 10 分钟。"
        echo "现在为你请求安装：如果弹出安装窗口，请点“安装”，等它装完后重新双击本文件。"
        "$XCODE_SELECT" --install >/dev/null 2>&1
        echo "如果没有弹出安装窗口：打开“终端”，执行下面这一行，再回来双击本文件。"
        echo "    xcode-select --install"
        fail ""
    }
    "$base" -m venv --clear "$VENV" || fail "创建 Python 环境失败（$base）。"
    if ! "$PY" -m pip install --disable-pip-version-check -i "$PIP_INDEX" "$PYSIDE_PIN" "$PYSERIAL_REQ"; then
        echo
        echo "镜像站没有连上，改用默认的下载源再试一次..."
        "$PY" -m pip install --disable-pip-version-check "$PYSIDE_PIN" "$PYSERIAL_REQ" \
            || fail "下载运行环境失败（原因见上面的报错）。请确认这台 Mac 能上网，然后重新双击本文件。"
    fi
}

main() {
    local self status
    self="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)" || exit 1
    if [ -f "$self/desktop.py" ]; then
        STATION="$self"
    elif [ -f "$self/butterfly_station/desktop.py" ]; then
        STATION="$self/butterfly_station"
    else
        echo "找不到工作台程序。请把本文件放到 butterfly_station 文件夹里（或和它并排），再双击。"
        pause
        exit 1
    fi
    cd "$STATION" || exit 1
    VENV="$STATION/.venv_mac"
    PY="$VENV/bin/python"

    ensure_env
    "$PY" desktop.py "$@"
    status=$?
    if [ $status -ne 0 ]; then
        echo "工作台异常退出 (代码 $status)。"
        pause
    fi
    exit $status
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
