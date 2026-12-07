# RDK X5 离线部署包 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 生成 Mac 桌面上的 `~/Desktop/RDK` 文件夹，拷到 RDK X5 后运行一次安装脚本，即可双击桌面图标打开最新的群控工作台。

**Architecture:** 运行环境（PySide6 6.8.0.2 arm64 + shiboken6 + pyserial）解开后随包带，放进去即用；板子上缺的系统小库随包带、缺了才复制到工作台私有目录；一次性安装脚本负责复制、补库、串口权限和桌面启动器。构建脚本在 Mac 上组装整个文件夹并校验所有下载。

**Tech Stack:** bash、Python 3.9+ 标准库（`ctypes`、`tarfile`、`urllib`）、PySide6（仅构建时画图标）、`zstandard`（仅构建时解 Ubuntu 包）、`unittest`。

**Spec:** `docs/superpowers/specs/2026-12-06-rdk-x5-package-design.md`

## Global Constraints

- 板子上不联网、不用 pip、不安装/替换系统软件包；唯一需要 sudo 的是 `usermod -aG dialout`。
- 运行库版本固定 `PySide6-Essentials==6.8.0.2`、`shiboken6==6.8.0.2`、`pyserial==3.5`，下载后逐一核对 PyPI 官方 SHA-256。
- 安装位置固定 `~/butterfly_station`；桌面启动器文件名 `ButterVox蝶舞集群工作台.desktop`。
- 重复安装不得覆盖板子上已有的 `mission.local.json`。
- 项目没有 git：不提交；每个任务以测试通过收尾。路径相对 `butterfly_station/`。
- 测试全部离线，沿用 `test_mac_launcher.py` 的沙盒 + 假工具写法。

## Review Focus

1. 安装包文件夹放在带空格、中文的路径或 U 盘上（没有执行位）→ 安装脚本用 `bash install_rdk.sh` 仍能完成，启动器里写的是纯英文的固定路径（Task 3 测试）。
2. 系统缺的库不在随包的 `deps/` 里 → 明确报出库名并非零退出，不留下半截桌面图标（Task 3 测试）。
3. 板子上已有改过的 `mission.local.json` → 重复安装保持不变（Task 3 测试）。
4. 从桌面图标启动（没有终端）且 Qt 起不来 → 有弹窗提示，日志在 `artifacts/runtime/startup.log`（Task 2 测试）。
5. 已经有中文字体或已在 `dialout` 组 → 不做多余动作（Task 3 测试）。

---

### Task 1: `rdk_check.py` — 找出运行库缺哪些系统库

**Files:** Create `rdk_check.py`；Test `test_rdk_launcher.py`（`CheckTest`）

**Interfaces:**
- Produces: `missing_sonames(text) -> list[str]`；`probe(vendor) -> (missing: list[str], errors: list[str])`；命令行 `python3 rdk_check.py <.vendor 目录>`，每行一个缺失库名，`ERROR …` 表示无法判断，退出码 0 表示一切正常。

- [x] **Step 1: 写失败测试**
  - `test_reads_the_missing_library_out_of_a_loader_error`：`missing_sonames('libxcb-cursor.so.0: cannot open shared object file: No such file or directory')` → `['libxcb-cursor.so.0']`；同一段里重复出现只报一次；无关文字返回 `[]`。
  - `test_reports_a_file_it_cannot_load_as_an_error`：`.vendor` 里放一个文本文件冒充 `PySide6/QtCore.abi3.so` → `probe` 返回的 `errors` 里提到这个文件，`missing` 为空。
  - `test_reports_a_bundled_file_that_is_missing`：`.vendor` 目录为空 → `errors` 里提到缺失的文件名。
- [x] **Step 2: 确认失败**：`.venv_mac/bin/python -m unittest test_rdk_launcher` → `ModuleNotFoundError: rdk_check`
- [x] **Step 3: 实现** `rdk_check.py`（要探测的库和插件列表写成模块级常量 `BUNDLED`）
- [x] **Step 4: 确认通过**

### Task 2: `start_station.sh` — Linux 启动器

**Files:** Create `start_station.sh`；Test `test_rdk_launcher.py`（`LauncherTest`）

**Interfaces:**
- Consumes: `desktop.py`；可选目录 `.vendor/syslibs`
- Produces: 环境变量 `STATION_PYTHON`（解释器，默认 `python3`）、`STATION_DIALOG`（失败提示命令，收到日志文本作为参数）、`STATION_STARTUP_LIMIT`（秒，默认 15）；函数库方式加载时提供 `main`。

- [x] **Step 1: 写失败测试**（沙盒里放假的 `desktop.py`，记录被谁、在哪里、带什么参数启动）
  - `test_runs_desktop_from_the_station_folder_with_arguments`
  - `test_exits_with_the_workbench_status`
  - `test_adds_private_system_libs_to_the_library_path`
  - `test_finds_the_station_folder_next_to_it`
  - `test_reports_a_startup_failure_with_the_log`（非零退出 + 调用了 `STATION_DIALOG` + 日志含报错文字）
  - `test_no_dialog_while_the_workbench_stays_up`
  - `test_missing_python_is_reported`（退出码 127，不调 `STATION_DIALOG`）
- [x] **Step 2: 确认失败**：找不到 `start_station.sh`
- [x] **Step 3: 实现** `start_station.sh`
- [x] **Step 4: 确认通过**

### Task 3: `install_rdk.sh` — 板子上的一次性安装

**Files:** Create `install_rdk.sh`；Test `test_rdk_launcher.py`（`InstallerTest`）

**Interfaces:**
- Consumes: 包内 `butterfly_station/`（含 `rdk_check.py`）、`deps/`；环境变量 `RDK_INSTALL_DIR`（默认 `$HOME/butterfly_station`）、`RDK_DESKTOP_DIR`、`RDK_SUDO`（默认 `sudo`）、`RDK_PYTHON`（默认 `python3`）。
- Produces: 安装目录、`.vendor/syslibs/`、`$RDK_DESKTOP_DIR/ButterVox蝶舞集群工作台.desktop`、`~/.local/share/applications/` 下同名副本。

- [x] **Step 1: 写失败测试**
  - `test_installs_into_home_and_creates_the_desktop_icon`
  - `test_reinstall_keeps_the_mission_edited_on_the_board`
  - `test_copies_the_system_libraries_the_board_lacks`
  - `test_stops_when_a_missing_library_is_not_bundled`
  - `test_stops_when_the_bundled_runtime_is_broken`（`ERROR` 行）
  - `test_refuses_a_python_older_than_39`
  - `test_shows_why_the_smoke_test_failed`
  - `test_adds_dialout_only_when_missing`
  - `test_installs_the_bundled_chinese_font_only_when_needed`
- [x] **Step 2: 确认失败**：找不到 `install_rdk.sh`
- [x] **Step 3: 实现** `install_rdk.sh`
- [x] **Step 4: 确认通过**

### Task 4: 图标 — 把工作台的蝴蝶画成 PNG

**Files:** Modify `desktop.py`（`nav_icon`）；Test `verify_workbench.py`（已有，确认重构后仍通过）

- [x] **Step 1: 写失败测试**：`test_rdk_launcher.py` 增加 `test_butterfly_logo_renders_at_any_size`（`desktop.butterfly_logo` 存在，22 与 256 两个尺寸都画出非空像素）
- [x] **Step 2: 确认失败**：没有 `butterfly_logo`
- [x] **Step 3: 实现** `butterfly_logo(painter, size)`，`nav_icon` 的蝴蝶分支改为调用它
- [x] **Step 4: 确认通过**，并重跑 `verify_workbench.py`

### Task 5: `build_rdk_package.py` — 组装桌面上的 RDK 文件夹

**Files:** Create `build_rdk_package.py`；Modify `.gitignore`（加 `.rdk-cache/`）；Test `test_rdk_launcher.py`（`PackageTest`）

**Interfaces:**
- Produces: `ar_member(archive_bytes, name) -> bytes`；`deb_library_files(deb_bytes) -> dict[soname, bytes]`（库文件与指向库的符号链接都解析成实体内容）；`main()` 组装 `~/Desktop/RDK`。

- [x] **Step 1: 写失败测试**
  - `test_reads_a_member_out_of_a_deb_archive`（测试里用 `ar` 和 `tar` 现造一个 data.tar.xz 的小包）
  - `test_resolves_the_library_behind_a_symlink`（包内 `libx.so.0 -> libx.so.0.1.0`）
  - `test_refuses_to_empty_a_folder_that_is_not_ours`
- [x] **Step 2: 确认失败**：没有 `build_rdk_package`
- [x] **Step 3: 实现**（固定三张安装包与各系统包的地址和 SHA-256；zst 用 `zstandard`，缺时装进 `.rdk-cache/tools`）
- [x] **Step 4: 确认通过**
- [x] **Step 5: 真正构建**：`.venv_mac/bin/python build_rdk_package.py`，核对清单与大小
- [x] **Step 6: 用真实产物做一次离线演练**：对 `~/Desktop/RDK` 跑 `InstallerTest` 的沙盒安装

### Task 6: 文档

- [x] **Step 1:** 写 `RDK使用说明.md`（放进包里当 `使用说明.md`）
- [x] **Step 2:** `README.md` 增加“在 RDK X5 上运行”一节
- [x] **Step 3: 全量回归**：`test_station test_workbench test_rdk_launcher`、`verify_workbench.py`、`test_mac_launcher`
