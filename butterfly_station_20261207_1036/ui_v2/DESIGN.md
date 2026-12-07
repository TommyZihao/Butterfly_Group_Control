---
name: ButterVox蝶舞集群工作台 · Qt v2
description: 真实设备接入、证据诊断与米制航线编辑的浅色原生桌面工作台
colors:
  background: '#F4F6FA'
  surface: '#FFFFFF'
  text: '#182337'
  secondary: '#627087'
  accent: '#285CE6'
  accent-hover: '#204EC7'
  accent-disabled: '#B9C8EE'
  focus: '#7192E9'
  selection: '#DCE6FF'
  selected-row: '#EBF1FF'
  border: '#E2E7F0'
  control-border: '#D8E0EC'
  control-hover: '#F0F4FC'
  control-hover-border: '#AEBED8'
  control-pressed: '#E4EBF8'
  disabled-background: '#F3F5F9'
  disabled-text: '#8994A6'
  disabled-border: '#E1E6EF'
  status-background: '#EEF2F8'
  status-text: '#53627A'
  notice-background: '#EAF0FF'
  notice-text: '#244998'
  table-alternate: '#FAFBFE'
  table-header: '#F5F7FB'
  table-rule: '#EDF0F6'
  scrollbar: '#BEC9DA'
  success: '#21724D'
  danger: '#A92F40'
  danger-background: '#FFF1F2'
  danger-hover: '#FCE0E4'
  danger-border: '#E7BBC2'
  armed-background: '#FFF1E0'
  armed-border: '#E3A25A'
  armed-text: '#8A4B00'
  lamp-background: '#FFF8D6'
  lamp-border: '#D9C25A'
  lamp-text: '#6B5600'
  tooltip-border: '#CCD6E6'
  map-border: '#C8D2E2'
  map-grid: '#E9EDF5'
  map-axis: '#748198'
  map-margin: '#BFAE89'
  map-anchor-unknown: '#8491A6'
  map-pose-stale: '#9AA5B5'
  route-teal: '#007E87'
  route-rust: '#B34E27'
  route-violet: '#6751A2'
  route-green: '#3B7C3F'
  route-rose: '#B34773'
  route-olive: '#72612C'
  route-blue: '#276EAB'
  route-brown: '#93562F'
  route-slate: '#5F6974'
typography:
  body:
    fontFamily: 'Microsoft YaHei UI'
    fontSize: '13px'
    fontWeight: 400
  title:
    fontFamily: 'Microsoft YaHei UI'
    fontSize: '25px'
    fontWeight: 600
  brand:
    fontFamily: 'Microsoft YaHei UI'
    fontSize: '21px'
    fontWeight: 700
  section:
    fontFamily: 'Microsoft YaHei UI'
    fontSize: '16px'
    fontWeight: 600
  table-header:
    fontFamily: 'Microsoft YaHei UI'
    fontSize: '13px'
    fontWeight: 500
  nav-selected:
    fontFamily: 'Microsoft YaHei UI'
    fontSize: '13px'
    fontWeight: 600
  map-label:
    fontFamily: 'Microsoft YaHei UI'
    fontSize: '9pt'
    fontWeight: 400
  map-empty:
    fontFamily: 'Microsoft YaHei UI'
    fontSize: '12pt'
    fontWeight: 400
rounded:
  panel: '10px'
  button: '7px'
  field: '6px'
  status: '5px'
  scroll-handle: '4px'
  map-anchor: '2px'
spacing:
  compact: '8px'
  field-x: '10px'
  button-x: '14px'
  panel-gap: '14px'
  diagnostic-gap: '16px'
  page-gap: '18px'
  panel-y: '20px'
  panel-x: '22px'
  page-x: '30px'
components:
  button-secondary:
    backgroundColor: '{colors.surface}'
    textColor: '{colors.text}'
    rounded: '{rounded.button}'
    padding: '8px 14px'
    typography: '{typography.body}'
  button-primary:
    backgroundColor: '{colors.accent}'
    textColor: '{colors.surface}'
    rounded: '{rounded.button}'
    padding: '8px 14px'
    typography: '{typography.body}'
  button-primary-hover:
    backgroundColor: '{colors.accent-hover}'
    textColor: '{colors.surface}'
  button-primary-disabled:
    backgroundColor: '{colors.accent-disabled}'
    textColor: '{colors.surface}'
  button-danger:
    backgroundColor: '{colors.danger-background}'
    textColor: '{colors.danger}'
    rounded: '{rounded.button}'
    padding: '8px 14px'
    typography: '{typography.body}'
  field:
    backgroundColor: '{colors.surface}'
    textColor: '{colors.text}'
    rounded: '{rounded.field}'
    padding: '7px 10px'
    typography: '{typography.body}'
  nav-selected:
    backgroundColor: '{colors.notice-background}'
    textColor: '{colors.accent}'
    rounded: '{rounded.button}'
    padding: '11px 15px'
    typography: '{typography.nav-selected}'
  status:
    backgroundColor: '{colors.status-background}'
    textColor: '{colors.status-text}'
    rounded: '{rounded.status}'
    padding: '6px 10px'
    typography: '{typography.body}'
  notice:
    backgroundColor: '{colors.notice-background}'
    textColor: '{colors.notice-text}'
    rounded: '{rounded.button}'
    padding: '10px 14px'
    typography: '{typography.body}'
  panel:
    backgroundColor: '{colors.surface}'
    rounded: '{rounded.panel}'
    padding: '20px 22px'
  table-header:
    backgroundColor: '{colors.table-header}'
    textColor: '{colors.secondary}'
    padding: '11px 8px'
    typography: '{typography.table-header}'
---

# Design System: ButterVox蝶舞集群工作台 · Qt v2

## Overview

**Creative North Star: "清晰的设备工作台"**

用户确认的浅色工作台以白色工作区、冷灰分隔和蓝色操作建立清楚的层级。表格保留设备身份、单位与更新时间；地图以真实米制坐标表达场地、航点和回传位置。留白分开操作步骤，颜色帮助识别动作和证据状态。

这是 Windows 原生 Qt Widgets / PySide6-Essentials 界面，使用 Qt Fusion 风格。六个独立页面承载连接与发现、蝴蝶机队、基站诊断、航线规划、场地与校准、运行日志；默认进入连接与发现。本文件记录 v2 实现，根目录 DESIGN.md 仍属于旧 Tk 界面。

**Key Characteristics:**

- 浅色工作区与固定任务导航。
- 宽表格、分组表单和可伸缩米制地图。
- 蓝色动作与低饱和状态底色。
- 实机、仿真、无线证据和 USB 查询有明确文字。

实现依据：`../desktop.py` 的 STYLE 与 widget 构建、`../qt_map.py` 的 QPainter 绘制、`../model.py` 的车辆配色。已查看原生截图 `../artifacts/v2/connect-discovery.png`、`anchors.png`、`routes.png`（1480 × 940），以及 `compact-routes.png`（1180 × 800）。这些画面明确处于合成传感器仿真，设备、测距与轨迹不构成实机测试证据。截图不是生成式图像或宣传效果图。sidecar 的 HTML/CSS 仅为元数据组件示意，不是产品实现或验收截图。

## Colors

工作蓝与冷灰构成操作基底；状态色和路线色承担独立含义。frontmatter 是颜色值的规范来源。

### Primary

- **工作蓝（accent）**：连接、配对、保存、执行与选中导航文字。hover、disabled、focus 分别有独立 token。
- **浅蓝提示底（notice-background）**：当前导航整块背景与底部提示；导航选中同时改变字色、字重。

### Secondary

- **测距绿（success）**：新鲜测距、已配对本网关、可控制等正向文字；地图绿色基站仅表示近期测距证据。
- **停止红（danger）**：停止操作及过期、失败、异常文字；危险按钮为浅红底、红描边。
- **解锁琥珀（armed-\*）**：仅表示某只蝴蝶已被操作员逐只解锁，或解锁位仍有效的飞行阶段；不是警告，也不是飞行状态。
- **灯光暖黄（lamp-\*）**：表示这只蝴蝶正在转向（rx 偏离中位超过死区），或正在闪灯识别；回中后熄灭。
- **车辆配色（route-*）**：按车辆编号循环分配九色，关联路线、航点、当前位置与轨迹，不表示健康等级。

### Neutral

- **冷灰工作底（background）**包围白色 panel、侧栏、顶栏和诊断详情；border 分隔结构，control-border 标记控件。
- **深墨正文（text）**表达主要信息；secondary 用于说明、表头与次级数值；disabled-text 表达禁用。
- **状态色（status-*）**用于连接与来源摘要；table-* 用于隔行、表头和横线；selected-row、selection 分别用于行选中与字段文字选中。
- **地图中性色（map-*）**区分场地边框、网格、轴标、边界留量、未知基站与过期位置。

**The Evidence Rule.** 绿色只能表达已取得的具体证据；“尚无测距证据”不能直接判为基站损坏，也不能写成硬件正常。

## Typography

**Display / Body / Label Font:** Microsoft YaHei UI。没有独立展示字体或等宽字体。程序尝试注册 Windows 既有微软雅黑及 Segoe UI 文件；匹配失败时由 Qt 选择系统替代，没有承诺固定 fallback 名称。

STYLE 全局字体以 CSS px 为单位：body（13px，400）覆盖正文、字段、按钮和辅助说明；title（25px，600）用于页面标题；brand（21px，700）用于侧栏品牌；section（16px，600）用于区块标题；表头为 table-header（13px，500），当前导航为 nav-selected（13px，600）。没有显式行高、字距或等宽数字设置。

QApplication 基础 QFont 为 Microsoft YaHei UI（10pt），普通控件仍以 STYLE 的 13px 为准。QPainter 独立设置地图字体：坐标、基站、航点、车辆标签为 map-label（9pt），空地图引导为 map-empty（12pt）。pt 不能直接当作 CSS px；Windows 缩放与 Qt DPI 会影响实际栅格尺寸。

## Layout

固定左栏（188px）；顶栏常驻连接摘要、模式、保存/打开、“停止全部扑翼 F8”。顶栏没有固定高度，当前截图约 64px，内边距为水平 30px、垂直 14px。正文边距为左/右 30px、上 26px、下 18px，主分组间距 18px。侧栏边距为左/上/右/下 18/26/18/20px，导航间距 8px。

标准 panel 边距为水平 22px、垂直 20px，内部间距 14px；诊断左列间距 16px。连接页 splitter 伸缩因子为 4:1，机队、诊断、航线为 3:1；内容与最小尺寸会改变实际比例。航线页右栏最小宽 448px（放飞控制在上、航点列表在下，整栏是一个滚动区，宽度按内容给足，只在窗口过矮时上下滚动），USB 详情最小宽 300px，地图最小 380 × 320px。

默认窗口 1480 × 940px，最小 1120 × 740px。1180 × 800px 截图保留侧栏、全体停止和放飞控制，航线页右栏此时要上下滚动才能看到航点表，地图面积同时被压缩。没有移动导航或 CSS breakpoint。splitter、表格与滚动区随窗口分配空间，设置、USB 详情与航线右栏通过滚动保留控件。下方 Direction contract 是原始方向记录，实际尺寸以本节为准。

## Elevation & Depth

没有自定义投影。白色工作面、冷灰背景、细边框与间距建立层次；选中、hover、focus 通过底色与边框表达。没有自定义过渡动画；地图和状态的数据刷新不属于装饰动画。

## Shapes

panel 使用圆角矩形；按钮与提示条共享较紧圆角，字段更小，状态标签再小一档。表格保持直角、轻横向分隔，不画满格网。地图基站是小圆角空心方块，途经航点是编号空心圆，降落点是实心圆角方块，位置是三角形，起点是套在位置外的虚线圆环；形状帮助区分类型。

## Components

### Buttons

普通按钮白底描边，primary 蓝底白字，停止操作浅红底。padding 为 8px 14px，内容 min-height 为 18px；加 padding 和 1px 边框后总最小高度为 36px。普通 hover 使用 control-hover 和 control-hover-border，pressed 使用 control-pressed。primary hover 保留蓝色层级，danger hover 加深浅红底；更具体的对象选择器可能覆盖通用 pressed 背景，没有独立 primary/danger active token。

通用 keyboard focus 为 2px focus 边框，padding 同时改为 7px 13px保持尺寸。普通 disabled 使用 disabled-*，primary disabled 使用 accent-disabled 与白字。并非所有动作都预先禁用，部分由服务解释缺失条件。全体停止常驻顶栏，F8 为快捷键；停止扑翼不等于降落。放飞控制列表里每只蝴蝶另有一个更紧凑的停止扑翼（padding 5px 10px、min-height 16px，focus 时各减 1px 保持尺寸），仅在已接管或已解锁时可用。

### Inputs / Fields

QLineEdit、QComboBox、QSpinBox、QDoubleSpinBox 为白底、1px control-border、field 圆角、7px 10px padding、18px 内容 min-height。focus 仅将边框改为 accent；disabled 为浅灰底灰字，文本选择底为 selection。combo 下拉按钮区宽 22px、无独立边框；下拉项、spin 箭头和复选框勾选状态由 Qt Fusion 绘制。checkbox indicator 为 15 × 15px、文字间距 8px，没有自定义勾选颜色。

没有自定义字段错误框或 checkbox focus 样式。校验使用普通文字、notice 或消息框。QPlainTextEdit 为白底、轻边框、7px 圆角、8px padding，没有专用 focus/disabled 变体；tooltip 为白底、tooltip-border 描边、6px padding。系统/Qt 的 popup 和对话框细节不由 HTML 示意替代。

### Navigation

六项互斥导航对应六页。默认透明底、secondary 字色；hover 为 background；checked 使用整块 notice-background、accent 字色与 600 字重。图标由 QPainter 以 1.6px 细描边绘制，显示尺寸 21 × 21px，保持 secondary，不自动染蓝。导航继承按钮圆角但自身 border:0 比通用 focus 更具体，当前没有独立导航 focus ring；这是实现限制，不应写成已经完成的键盘可见性保障。

### Tables

普通设备、测距、标签、航点和日志表默认行高 46px，隐藏行头，整行单选，禁止直接编辑。表头 stretch；日志前三列按内容自适应。场地坐标表是单独可编辑表，不继承普通表的全部行为。单元格 padding 8px，表头 padding 11px 8px；隔行底和 selected-row 保持文字可读性。首列为 text，其余通常为 secondary；明确配对、测距、控制或 SPI 正常可用 success，过期/失败/异常可用 danger。状态保留文字。垂直滚动条宽 9px、handle 最小高 30px，水平方向由 Qt 默认绘制。

### Panels, status and notices

panel 为白色细框容器，不用阴影。连接摘要与来源用 status，底部 notice 显示事件或下一步，不等于无条件成功。空列表附带真实下一步，不填入虚构设备。

**The Source Label Rule.** 仿真开启时保留“仿真 / 合成数据”“合成传感器仿真”“仿真已连接”及“退出示例仿真”；实机模式保留“实机 / 未连接”或“实机 / 已连接”。示例不能伪装成真实在线设备。

### Diagnostics

左列显示无线测距证据：坐标、更新年龄、标签与样本数。右列显示当前 USB 设备的芯片 ID、SPI、初始化/运行与错误计数；未查询时为“待查询”或“—”。无线证据不足不等于硬件损坏，USB 查询不等于远程检查所有基站。硬件结果保留来源和查询年龄，参数仅在固件身份确认后出现。仿真阻止真实 USB 操作；合成 USB fixture 必须保留合成标识与禁用操作状态。

### Metric route map

地图外部用 table-alternate，场地内部白色，场地边界用 map-border。随缩放绘制 0.5m、1m 或 2m 网格，边界留量为 map-margin 虚线。选中路线为 2.5px 实线、途经航点半径 10px 并显示编号；其他路线为 1.3px 虚线、航点为 4.5px 小圆；轨迹为 1px 点线。基站方块为 10 × 10px、圆角 2px，近期测距用 success，否则 map-anchor-unknown。过期 pose 使用 map-pose-stale，保留标签和位置，不能称为实时位置。

每条航线从蝴蝶当前位置出发（虚线圆环，标“起点”，不写入任务文件），以点线连到第一个航点，最后一个点是降落点：实心圆角方块，选中时带“降”字与“降落点”说明。图例放在场地上方的外边距、两个基站标签之间，宽度不够时不画。车辆标签最多两行（名称 · 状态、坐标），相邻蝴蝶上下交替；未选中且未解锁的地面蝴蝶只显示名称一行。

左键添加（最后一点即降落点）、拖动、右键删除、双击线段在中间插入、双击航点编辑、点蝴蝶切换规划对象、滚轮缩放、中键平移；任一蝴蝶处于起飞中、航线或降落阶段时编辑锁定。坐标表标明 m；地图用空间比例表达真实尺寸。

### Launch panel

航线页右栏上半部是“放飞控制”，一行一只蝴蝶：名称（车辆配色，可点击切换规划对象）、状态文字、解锁/上锁切换、开灯/关灯切换、停止扑翼。两种切换按钮都是“高亮表示当前状态、再点一次切回”：解锁为 armed-\*，灯光为 lamp-\*；蝴蝶升空后禁用解锁切换。主按钮“起飞”面向全部已解锁且仍在地面的蝴蝶，右侧 status 汇总“待飞 / 飞行中 / 未解锁”数量；“退出所选航线”只作用于当前规划的蝴蝶。下半部是航点列表（行高 30px，编辑/删除/清空并入标题行）和一行起点/状态文字。

## Do's and Don'ts

### Do:

- **Do** 保留白色工作面、冷灰间隔与清晰的分组层级。
- **Do** 给数值标出单位，给诊断标出来源与更新时间。
- **Do** 用整块底色、字色和字重共同表达当前导航。
- **Do** 在仿真截图和界面保留明确的合成数据标识。
- **Do** 将无线测距证据与当前 USB 设备的硬件查询分开解释。

### Don't:

- **Don't** 把 QWidget 的 13px 样式误记成 QApplication 的 10pt 字体。
- **Don't** 用绿色把未知、无证据或过期信息写成健康正常。
- **Don't** 把停止扑翼写成降落，或把退出航线写成停止全部。
- **Don't** 用虚构在线设备填充实机空状态。
- **Don't** 用 HTML 示意或生成图片代替原生 widget 验收截图。


## Direction contract

THESIS: 以“找到设备、验证链路、开始工作”的真实操作顺序组织桌面工作台。

OWN-WORLD: 用户确认的浅色基底，白色工作区、冷灰分隔和蓝色操作按钮；中文系统字体，细描边图标与有单位的测量数字。

STORY: 首屏选择网关并完成发现；设备页直接配对和绑定标签；诊断页检查无线测距证据或连接 USB 做深度查询；航线页画航线、逐只解锁、起飞，飞到降落点后自动降落。

FIRST VIEWPORT: 190px 左导航、80px 顶栏、宽设备表格与右侧引导。网关未连接时明确显示缺少哪一环，不展示虚构在线设备。

FORM: 原生桌面多页面工作台。seed: none (unavailable). 本会话技能加载器已失败，直接根据用户确认的重设计要求实现。

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
