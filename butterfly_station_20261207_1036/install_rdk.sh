#!/bin/bash
# 在 RDK X5（Ubuntu 22.04）上运行一次：装好群控工作台，并在桌面放一个图标。
# 之后双击图标即可打开，不需要再运行本脚本。
#
#     bash install_rdk.sh
#
# 以后换新的 RDK 文件夹再运行一次，就是更新程序（板子上改过的 mission.local.json 不会被覆盖）。
# 不联网、不需要 pip、不安装系统软件包；只有“加入串口权限组”一步用到 sudo。

RDK_PY="${RDK_PYTHON:-python3}"
RDK_INSTALL_DIR="${RDK_INSTALL_DIR:-$HOME/butterfly_station}"
RDK_SUDO="${RDK_SUDO:-sudo}"
DESKTOP_FILE="ButterVox蝶舞集群工作台.desktop"

fail() { echo; echo "没有装完：$1"; exit 1; }
step() { echo; echo "==> $1"; }
have() { command -v "$1" >/dev/null 2>&1; }

desktop_dir() {
    local d="${RDK_DESKTOP_DIR:-}"
    if [ -z "$d" ] && have xdg-user-dir; then
        d="$(xdg-user-dir DESKTOP 2>/dev/null)"
    fi
    if [ -z "$d" ]; then
        if [ -d "$HOME/桌面" ]; then d="$HOME/桌面"; else d="$HOME/Desktop"; fi
    fi
    mkdir -p "$d" 2>/dev/null || fail "无法创建桌面目录 $d"
    echo "$d"
}

write_desktop() {
    local file="$1" target="$2"
    cat > "$file" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=ButterVox蝶舞集群工作台
Comment=设备、诊断与群控
Exec=$target/start_station.sh
Icon=$target/icon.png
Path=$target
Terminal=false
Categories=Utility;
EOF
    chmod +x "$file"
}

main() {
    local pkg station target="$RDK_INSTALL_DIR" py="$RDK_PY" report status round soname desktop
    local -a exclude
    pkg="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")")" && pwd -P)" || exit 1
    station="$pkg/butterfly_station"
    [ -f "$station/desktop.py" ] || fail "找不到 butterfly_station/desktop.py。请在拷过来的 RDK 文件夹里运行本脚本。"

    step "1/6 检查 Python"
    have "$py" || fail "找不到 ${py}。需要 Python 3.9 或更新版本。"
    "$py" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null \
        || fail "需要 Python 3.9 或更新版本（现在是 $("$py" -c 'import sys; print(sys.version.split()[0])' 2>/dev/null)）。"

    step "2/6 复制工作台到 $target"
    mkdir -p "$target" || fail "无法创建 $target"
    exclude=(--exclude=artifacts --exclude=__pycache__)
    [ -f "$target/mission.local.json" ] && exclude+=(--exclude=mission.local.json)   # 板子上改过的任务配置保留
    (cd "$station" && tar cf - "${exclude[@]}" .) | (cd "$target" && tar xf -) || fail "复制失败。"
    chmod +x "$target/start_station.sh" 2>/dev/null

    step "3/6 检查界面运行库需要的系统库"
    for round in 1 2 3 4 5 6 7 8; do
        # 工作台自己的小库目录（下面随缺随补）要先于系统目录，和 start_station.sh 保持一致。
        report="$(LD_LIBRARY_PATH="$target/.vendor/syslibs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
                  "$py" "$target/rdk_check.py" "$target/.vendor" 2>&1)"
        status=$?
        [ "$status" -eq 0 ] && break
        if grep -q '^ERROR ' <<< "$report"; then
            fail "安装包里的运行库有问题（复制不完整，或与这台板子不兼容）：
$(grep '^ERROR ' <<< "$report" | head -n 3)"
        fi
        grep -q '^MISSING ' <<< "$report" || fail "运行库检查没有给出可处理的结果：
$report"
        # 缺的库如果随包带了（deps/），就复制到工作台自己的目录；不安装、不改动系统。
        while read -r soname; do
            [ -f "$pkg/deps/$soname" ] \
                || fail "这台板子的系统缺少 ${soname}，安装包里也没有带。把这行信息发回给做安装包的人，补进去即可。"
            mkdir -p "$target/.vendor/syslibs"
            cp "$pkg/deps/$soname" "$target/.vendor/syslibs/$soname" || fail "复制 $soname 失败"
            echo "    系统缺少 ${soname}，已改用安装包里的副本"
        done < <(grep '^MISSING ' <<< "$report" | cut -d' ' -f2-)
    done
    [ "$status" -eq 0 ] || fail "补了系统库之后仍然缺少：$(grep '^MISSING ' <<< "$report" | cut -d' ' -f2- | tr '\n' ' ')"

    step "4/6 试运行"
    report="$(cd "$target" && LD_LIBRARY_PATH="$target/.vendor/syslibs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
              "$py" desktop.py --help 2>&1)"
    status=$?
    [ "$status" -eq 0 ] || fail "工作台程序在这台板子上启动不起来：
$(tail -n 4 <<< "$report")"

    step "5/6 中文字体和串口权限"
    if have fc-list && [ -z "$(fc-list :lang=zh 2>/dev/null | head -n 1)" ] && ls "$pkg"/deps/fonts/*.tt[cf] >/dev/null 2>&1; then
        mkdir -p "$HOME/.local/share/fonts" && cp "$pkg"/deps/fonts/*.tt[cf] "$HOME/.local/share/fonts/" \
            && echo "    这台板子没有中文字体，已装上安装包里带的（只装到当前用户，不改系统）。"
        have fc-cache && fc-cache -f >/dev/null 2>&1
    fi
    case " $(id -nG 2>/dev/null) " in
        *" dialout "*) ;;
        *)
            if have usermod; then
                # 读写 USB 串口（网关、BU01 配置口）需要 dialout 组。
                # shellcheck disable=SC2086   # RDK_SUDO 允许是一段带参数的命令
                if $RDK_SUDO usermod -aG dialout "$(id -un)" 2>/dev/null; then
                    echo "    已把 $(id -un) 加入 dialout 组（读写 USB 串口需要）。注销后重新登录才生效。"
                else
                    echo "    没能加入 dialout 组。请手动执行：sudo usermod -aG dialout $(id -un)"
                fi
            fi
            ;;
    esac

    step "6/6 在桌面创建图标"
    desktop="$(desktop_dir)"
    write_desktop "$desktop/$DESKTOP_FILE" "$target"
    if mkdir -p "$HOME/.local/share/applications" 2>/dev/null; then
        write_desktop "$HOME/.local/share/applications/$DESKTOP_FILE" "$target"
    fi
    have gio && gio set "$desktop/$DESKTOP_FILE" metadata::trusted true >/dev/null 2>&1

    echo
    echo "装好了。双击桌面上的“ButterVox蝶舞集群工作台”即可打开。"
    echo "程序位置：$target"
    echo "启动有问题时，日志在：$target/artifacts/runtime/startup.log"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
