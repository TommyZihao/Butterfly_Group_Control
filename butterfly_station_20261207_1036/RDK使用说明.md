# RDK 文件夹使用说明（群控工作台 · RDK X5 版）

这个文件夹里是最新版群控工作台，以及它在 RDK X5（Ubuntu 22.04）上需要的全部运行环境。
拷到板子上后运行一次安装脚本，以后双击桌面图标就能打开，全程不用联网。

## 1. 拷到板子上

两种办法任选其一：

- **U 盘**：把整个 `RDK` 文件夹拷进 U 盘，再拷到板子上的任意位置（比如主目录文件夹）。
- **网线**（Mac 用 USB 网卡直连板子时，在 Mac 的终端里执行）：

      rsync -av ~/Desktop/RDK/ sunrise@192.168.127.10:~/RDK/

要拷**整个文件夹**。里面有隐藏的 `.vendor` 文件夹（约 250 MB 的运行库），用 U 盘时注意别漏掉。

## 2. 安装（只做一次）

在板子上打开终端：

    cd <RDK 文件夹的位置>/RDK
    bash install_rdk.sh

大约十几秒。脚本会做这几件事：

1. 把工作台装到 `~/butterfly_station`。
2. 检查界面运行库。板子的系统缺哪个小库，就用这个文件夹里带的副本，不改动系统。
3. 试运行一次工作台程序。
4. 板子上没有中文字体时，装上文件夹里带的文泉驿微米黑（只装到当前用户）。
5. 把当前用户加入串口权限组 `dialout`（需要 sudo）。
6. 在桌面和应用菜单里创建“ButterVox蝶舞集群工作台”图标。

如果脚本停下来并提示“这台板子的系统缺少 xxx，安装包里也没有带”，把这一行发回给做安装包的人，补进去即可。

## 3. 打开

双击桌面上的“ButterVox蝶舞集群工作台”。

安装时如果提示已加入 `dialout` 组，要先**注销并重新登录**一次，工作台才能打开网关串口。

## 4. 连接网关

1. 插上 AI BOX1 网关。在“连接与发现”页的串口列表里会出现 `/dev/ttyUSB0` 这类端口，选中后点“连接网关”。
2. 场地、蝴蝶绑定和航线的配置（`mission.local.json`）随文件夹带着。之后在板子上修改的配置只保存在板子上，不会同步回 Mac，两边各自独立。

## 5. 以后更新程序

在 Mac 上重新生成 RDK 文件夹（项目里的 `build_rdk_package.py`），拷到板子上覆盖旧的，再运行一次 `bash install_rdk.sh`。
板子上改过的 `mission.local.json` 不会被覆盖。

## 6. 启动不了时看哪里

日志在 `~/butterfly_station/artifacts/runtime/startup.log`。从桌面图标启动时如果程序起不来，会弹窗显示日志末尾。

## 文件夹里有什么

| 路径 | 内容 |
|---|---|
| `butterfly_station/` | 工作台程序、任务配置、Linux 启动脚本 `start_station.sh`、图标 `icon.png` |
| `butterfly_station/.vendor/` | 运行库：PySide6 6.8.0.2（arm64）+ shiboken6 + pyserial，已解开，不需要 pip |
| `deps/` | 板子可能缺的系统小库，以及中文字体；出处和校验值见 `deps/SOURCES.txt` |
| `install_rdk.sh` | 第 2 步的安装脚本 |
| `.rdk-package.json` | 这个文件夹的生成记录（时间、版本、校验值） |

## 为什么板子上的版本和 Mac 不一样

Mac 和 Windows 用的是 PySide6 6.10 / 6.12，板子系统（glibc 2.35）装不上它们，能用的是 6.8.0.2。
工作台的测试和界面验证在 6.8.0.2 上也跑过，程序代码完全相同；只是板子上不要执行 `pip install -r requirements.txt`。
