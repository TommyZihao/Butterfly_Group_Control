# RDK X5 离线部署包 · 设计（2026-12-06）

## 意图
用户明天自己把最新的群控工作台拷到 RDK X5（Ubuntu 22.04 arm64，XFCE 桌面，按记录没有外网），要求“点开就能用”。
交付物是 Mac 桌面上的 `RDK` 文件夹：自包含，U 盘或网线都能拷。

## 目标 / 非目标 / 反目标
- **目标**：拷过去 → 在板子上运行一次 `bash install_rdk.sh` → 以后双击桌面图标即可打开。全程不联网、不需要 pip、不需要改系统软件包。
- **非目标**：不搬 BU01 烧录工具、UWB 上位机等别的工具；不升级板子系统；不在 Mac 上模拟真机。
- **反目标**：重复安装不能覆盖板子上已修改的 `mission.local.json`；不能靠安装/替换系统软件包来补依赖（避免弄坏板子的包管理）。

## 约束（已查证）
- 板子能用的最高 PySide6 是 **6.8.0.2**：从 6.8.1 起 arm64 安装包要求 glibc ≥ 2.39，板子是 2.35。项目锁定的 6.12.1 和 Mac 用的 6.10.3 都装不上。
- 工作台代码在 6.8.0.2 下兼容：Mac 上用该版本跑单元测试 68 项通过、界面验证通过。
- 运行库审计（对解包后的 258 个二进制）：要求 glibc ≥ 2.30、GLIBCXX ≤ 3.4.28，板子满足；工作台启动时需要的系统库里，Qt 6 新增、板子上可能没有的只有 `libxcb-cursor.so.0` 等少数几个。
- 板子此刻连不上 Mac，板端事实来自 12-05 的工作记录：XFCE 桌面、`sunrise` 免密 sudo、没有外网、VeriSilicon GPU 没有 Mesa 驱动。这些明天连上后要再核实。
- 运行库由两个包组成：`PySide6_Essentials` 和它依赖的 `shiboken6`；加上纯 Python 的 `pyserial`。

## 方案
1. **随包带解开的运行库 + 一次性安装脚本（采用）**：板子上只要有 `python3`（≥ 3.9）。缺的系统小库随包带，安装脚本检测到系统缺才复制到工作台自己的目录，不碰系统。
2. 板子上用 pip 联网安装：板子没有外网，而且锁定的版本装不上——不采用。
3. 在 Mac 上运行、把界面投到板子屏幕：离不开 Mac，不符合“在板子上点开就能用”——不采用。

## 设计
`~/Desktop/RDK/`
```
RDK/
├── 使用说明.md
├── install_rdk.sh            在板子上运行一次
├── deps/                     板子可能缺的系统小库（从 Ubuntu 22.04 arm64 官方包里抽出的 .so）和中文字体
└── butterfly_station/
    ├── 程序源码、README、mission.local.json、start_station.sh、rdk_check.py、icon.png
    └── .vendor/              PySide6 6.8.0.2 + shiboken6 + pyserial（已解开）
```
- **安装位置**：固定 `~/butterfly_station`（纯英文路径，不依赖 RDK 文件夹被放在哪里、是不是在 U 盘上）。
- **安装脚本 `install_rdk.sh`**（可重复运行，用于更新程序）：复制程序 → 用 `rdk_check.py` 探测运行库缺哪些系统库 → 缺的从 `deps/` 复制到 `.vendor/syslibs/`（循环探测，直到不缺；包里没有的库则报出名字并停止）→ 冒烟测试 `desktop.py --help` → 没有中文字体就装包里带的 → 把当前用户加入 `dialout` 组（唯一用到 sudo 的一步）→ 在桌面和应用菜单写入启动器。
- **启动器 `start_station.sh`**：把 `.vendor/syslibs` 加进库搜索路径后启动 `desktop.py`。从桌面图标启动时没有终端，输出写进 `artifacts/runtime/startup.log`；启动后 15 秒内退出且非零时，弹出提示显示日志末尾。
- **`rdk_check.py`**：用 `ctypes` 逐个加载工作台启动用得到的 Qt 库和插件，按行输出找不到的系统库名。
- **图标**：工作台侧栏那只蝴蝶，由程序自己按 256 px 画出来（为此把 `desktop.py` 里的画法抽成 `butterfly_logo()`，`nav_icon` 改为调用它，行为不变）。
- **构建脚本 `build_rdk_package.py`**：从项目目录组装出 `~/Desktop/RDK`。下载安装包时逐一核对 PyPI 官方 SHA-256，系统库按固定地址和官方哈希下载；所有下载缓存在 `butterfly_station/.rdk-cache/`。只有带 `.rdk-package.json` 标记的文件夹才会被它清空重建。
- 桌面启动器文件名：`ButterVox蝶舞集群工作台.desktop`。

## 留给实现者
- 板端未验证项（明天连上后第一件事）：`python3` 版本、XFCE 桌面目录名、串口设备节点（预计 `/dev/ttyUSB0`）、软件渲染下的流畅度。
- 测试放 `test_rdk_launcher.py`，沿用 `test_mac_launcher.py` 的沙盒 + 假工具写法，全部离线。
