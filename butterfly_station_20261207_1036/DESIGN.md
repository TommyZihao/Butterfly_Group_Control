---
name: ButterVox蝶舞集群
description: 继承 BU01 监视器视觉语言的 Windows 多蝴蝶航线控制工具
colors:
  bg: "#EDF3F6"
  paper: "#FFFFFF"
  ink: "#173B4B"
  muted: "#536C79"
  accent: "#007681"
  select: "#D7EEF0"
  bad: "#AC3239"
  button-border: "#B9CDD5"
  button-active: "#E1EFF1"
  button-disabled: "#E9EEF0"
  text-disabled: "#6F8088"
  accent-active: "#00636D"
  accent-disabled: "#A8BDBF"
  bad-active: "#8B272E"
  table-heading: "#E4EDF1"
  frame-border: "#CDDBE0"
  caution: "#80531D"
  map-bg: "#F8FBFC"
  map-boundary: "#B8CCD2"
  map-grid: "#E6EEF1"
  map-label: "#536D7A"
  map-margin: "#B9A376"
  anchor: "#476673"
  stale: "#88969C"
  route-1: "#007E87"
  route-2: "#B34E27"
  route-3: "#6751A2"
  route-4: "#3B7C3F"
  route-5: "#B34773"
  route-6: "#72612C"
  route-7: "#276EAB"
  route-8: "#93562F"
  route-9: "#5F6974"
typography:
  title:
    fontFamily: "Microsoft YaHei UI"
    fontSize: "19pt"
    fontWeight: 700
  section:
    fontFamily: "Microsoft YaHei UI"
    fontSize: "12pt"
    fontWeight: 700
  subheading:
    fontFamily: "Microsoft YaHei UI"
    fontSize: "11pt"
    fontWeight: 700
  body:
    fontFamily: "Microsoft YaHei UI"
    fontSize: "10pt"
    fontWeight: 400
  label-bold:
    fontFamily: "Microsoft YaHei UI"
    fontSize: "10pt"
    fontWeight: 700
  compact:
    fontFamily: "Microsoft YaHei UI"
    fontSize: "9pt"
    fontWeight: 400
  compact-bold:
    fontFamily: "Microsoft YaHei UI"
    fontSize: "9pt"
    fontWeight: 700
  map-number:
    fontFamily: "Segoe UI"
    fontSize: "9pt"
    fontWeight: 400
  waypoint-number:
    fontFamily: "Segoe UI"
    fontSize: "8pt"
    fontWeight: 700
  code:
    fontFamily: "Consolas"
    fontSize: "11pt"
    fontWeight: 400
spacing:
  tight: "4px"
  field: "6px"
  control-x: "10px"
  control-y: "7px"
  gap: "8px"
  section: "12px"
  shell: "18px"
  dialog: "20px"
components:
  button:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    padding: "7px 10px"
  button-active:
    backgroundColor: "{colors.button-active}"
  button-disabled:
    backgroundColor: "{colors.button-disabled}"
    textColor: "{colors.text-disabled}"
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.paper}"
    typography: "{typography.body}"
    padding: "7px 10px"
  button-primary-active:
    backgroundColor: "{colors.accent-active}"
  button-primary-disabled:
    backgroundColor: "{colors.accent-disabled}"
  button-stop:
    backgroundColor: "{colors.bad}"
    textColor: "{colors.paper}"
    typography: "{typography.body}"
    padding: "7px 10px"
  button-stop-active:
    backgroundColor: "{colors.bad-active}"
  fleet-table:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    typography: "{typography.compact}"
  fleet-row-selected:
    backgroundColor: "{colors.select}"
    textColor: "{colors.ink}"
    height: "31px"
  metric-map:
    backgroundColor: "{colors.map-bg}"
  event-log:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.muted}"
    typography: "{typography.compact}"
---

# Design System: ButterVox蝶舞集群

## Overview

**Creative North Star: "清晰的场地操作台"**

这是对现有实现的描述性命名，继承 BU01 距离监视器的浅蓝灰底、白色工作区、深青文字和青色主操作。它是中文 Windows/Tkinter 操作工具；视觉重点是辨认设备、理解位置和确认控制状态。当前实现在 `app.py`、`map_view.py` 和 `model.py`，不是待实现的视觉提案。

界面保持紧凑的桌面信息密度，通过标题、表格、分隔线和一致的标准控件建立秩序。航线颜色区分设备；停止控件、连接模式、定位数据年龄和事件文字共同帮助操作者判断当前状态。这个系统不依赖装饰图像。

**Key Characteristics:**

- 继承既有 BU01 工具的浅色桌面语言。
- 同时呈现机队、米制地图与当前单机操作。
- 青色用于主要执行，红色用于停止扑翼，设备颜色用于空间身份。
- 通过明确文字区分仿真、实机、离线、等待和指令发送状态。

## Colors

前置 token 对应代码中的实际颜色；名称沿用 `PALETTE`，补充项按用途命名。颜色细微差异来自现有实现，不应未经验证合并为同一值。配套 sidecar 的八级色带是根据这些颜色生成的面板预览元数据，不是应用正在使用的额外色阶或 token。

### Primary

`accent` 是连接、执行航线和配置应用按钮的青色；`accent-active`、`accent-disabled` 是对应状态。`select` 是表格选中行的浅青底，与深色 `ink` 配合。

### Secondary

`bad` 和 `bad-active` 用于停止全部扑翼与配置错误。`caution` 用于定位原因和配置提示，当前也承载正常的仿真传感器文字；不要把它自动解释为仅有故障才出现的警报色。

`route-1` 至 `route-9` 是 `model.py` 的九色循环，依据设备编号稳定分配。它们独立于操作按钮的语义色。`stale` 替代过期位置的设备标记色；同时保留数据年龄文字。

### Neutral

`bg` 承载窗口和侧栏，`paper` 承载表格、日志与场地矩形。`muted` 用于辅助文字，`ink` 用于主文字。按钮、表头、容器分别使用 `button-border`、`table-heading`、`frame-border`。

地图外围为 `map-bg`，场地边缘为 `map-boundary`，网格为 `map-grid`，坐标文字为 `map-label`，内缩虚线为 `map-margin`，基站方块和标签为 `anchor`。

**The Identity and Action Rule.** 设备航线色表达身份；青色和红色按钮表达操作。保留文字、编号、线型和状态信息，使颜色不是唯一线索。

## Typography

中文界面使用 Microsoft YaHei UI；地图刻度和航点编号使用 Segoe UI；场地基站坐标与设备映射的多行文本编辑器使用 Consolas。字体由 Windows 和 Tk 提供，代码没有自定义字体资源或显式后备字体链。

窗口标题使用 `title`；机队、地图、航点标题使用 `section`；机队操作使用 `subheading`。正文和按钮使用 `body`，手动控制和配置分组使用 `label-bold`。表格、辅助说明、日志和地图中文标签使用 `compact`，表头与当前位置名称使用 `compact-bold`。

**The Native Type Rule.** 保留 Tk 正数字号的点单位；不要把字体点数当作屏幕像素。行高、字距和控件焦点由 Tk/clam 处理，当前没有额外的排印 token。

## Layout

窗口默认尺寸受屏幕约束：最大初始尺寸为 (1480 × 900)，屏幕预留为宽 (80)、高 (100)；最小窗口尺寸为 (1140 × 740)。这些是 Tk 布局单位，实际截图会受 Windows DPI 影响。外框使用 `shell` 内边距；主要行间距使用 `section`。

桌面主区为水平可调三栏。左侧滚动列的画布请求宽度为 (235)，右侧为 (290)，中间地图取得剩余空间；这两个数值不是包含滚动条的最终可见宽度。左右列独立纵向滚动，列内内容随画布宽度伸缩。缩小窗口时保持三栏，不切换为移动端导航。

标题行保留全局停止按钮和连接状态；连接、场地配置、设备映射与任务文件工具位于下一行。左侧包含机队表、当前设备遥测、定位原因及机队操作；右侧包含航点、循环选项、航线执行和九个手动按钮。底部是当前通知、收发计数和五行高的事件日志。

**The Reachable Stop Rule.** 顶部“停止全部扑翼 · F8”位于侧栏滚动区外；即使侧栏滚动或窗口缩小，也保留这个全局入口。侧栏中的同名按钮是补充入口。

地图按真实场地比例绘制 X/Y 米制坐标；自适应留白、缩放和平移不改变场地数据。鼠标位置显示两位小数的米制坐标。地图标题栏和底部操作提示分别位于画布外。

## Elevation & Depth

当前采用平面容器、细边线和标准 clam 控件的边缘层次。地图场地矩形、表格选中底和日志边线用于分区，没有应用定义的阴影、模糊、悬浮卡片或背景材质 token。

**The Structural Edge Rule.** 用已有背景和边线区分工作区域；保持窗口工具的平面感。操作系统窗口框与原生对话框的阴影不属于应用设计 token。

## Shapes

标准 ttk 按钮、输入框、组合框、表格和分隔线沿用 clam 主题轮廓。代码没有定义圆角半径，因此没有 `rounded` token。地图以矩形场地和方形基站、圆形编号航点、三角形朝向标记构成空间图形。

选中航线使用较粗实线 (2.5)，其他航线使用较细虚线 (1.3)；轨迹为点划线。选中设备航点为白底圆形，半径 (9)，设备色描边并带编号。失效位置仍可显示，但标记改为 `stale`。

## Components

**Buttons.** 普通按钮为白底深色文字，主要按钮为青底白字，全局停止为红底白字；统一内边距为纵向 `control-y`、横向 `control-x`。悬停/active 和禁用状态使用前置 token。焦点轮廓、按压细节遵循 ttk 主题，未建立自定义动画。当前单机“停止扑翼”采用普通按钮，全局停止采用红色按钮。

**Fields and dialogs.** 使用标准 ttk Entry、Spinbox、只读模式/速率 Combobox、Checkbutton 以及原生文件对话框。场地与设备配置使用相同字体和按钮语言；坐标/MAC 表格文本采用 `code`。输入框的主题边缘与焦点样式没有被覆盖，不提取新的自定义 token。

**Fleet and waypoint tables.** 白色表格采用紧凑字体，表头加粗、浅灰蓝底；行高为 (31)。机队单选时使用浅青选中底和深色文字。两张表各有纵向滚动条，独立于整列的滚动条。航点表列出编号、X/Y/Z 与米制单位，坐标保留两位小数。没有单独的应用导航组件或状态胶囊。

**Metric map.** 网格步长随缩放变化为 (0.5 / 1 / 2 m)。外框是场地范围，内缩虚线是可飞行留量；基站标签含编号和高度。路线箭头、编号航点、当前朝向、轨迹和目标连线共同解释空间状态。点击添加、拖动航点、右键删除、滚轮缩放、中键平移；“适应场地”恢复视野。执行期间编辑受状态条件限制。

**State and log.** 启动显示“未连接 · 无控制输出”；仿真连接显示合成测距与高度，实机显示端口、信道和网关 MAC。当前设备信息持续展示位置、残差、数据年龄、方向、电池、RSSI、航点进度及摇杆值。事件日志只读、自动滚到底部，带时间戳；底部通知反映最新事件，不是永久固定的仿真免责声明。

**The Explicit State Rule.** 保留“仿真”“实机”“无控制输出”等明确文字。手动动作文本说明发送指令不等于动作完成；退出航线、停止扑翼和降落的含义不能合并。

## Do's and Don'ts

### Do:

- **Do** 延用现有 BU01 浅蓝灰、白、深青与青色操作配色。
- **Do** 保持顶部全局停止入口、明确中文标签和 F8 快捷键可见。
- **Do** 将设备颜色、编号、线型和状态文字一起呈现。
- **Do** 在地图、坐标表和遥测中明确米制单位与定位数据年龄。
- **Do** 用标准 Tk/ttk 控件与一致的文字层级扩展配置和操作。

### Don't:

- **Don't** 把仿真连接或指令发送显示成实机动作完成。
- **Don't** 将“退出航线”“停止扑翼”和“降落”合并为同一个状态或按钮含义。
- **Don't** 把侧栏滚动作为到达唯一全局停止入口的前提。
- **Don't** 把未定义的阴影、圆角、焦点动画或字体后备链记录成现有实现。
- **Don't** 将设计面板的 HTML/CSS 预览视为 Tkinter 控件的像素级复刻。

<!-- Evidence: extracted from app.py, map_view.py and model.py on 2026-12-03; visually checked against unobscured native-window captures artifacts/desktop-running.png (1480 x 850) and artifacts/desktop-compact.png (1140 x 740). Native control details remain theme/DPI dependent. -->
