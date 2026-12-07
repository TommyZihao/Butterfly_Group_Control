"""Qt workbench entry point, with a workspace-local Qt runtime when installed."""
import argparse
import faulthandler
import json
from pathlib import Path
import sys
import time
import traceback

HERE=Path(__file__).resolve().parent
import importlib.util
# Workspace-local runtime is a fallback: only prepend .vendor when this
# interpreter has no PySide6 of its own (.vendor holds Windows binaries).
if (HERE/'.vendor').exists() and importlib.util.find_spec('PySide6') is None:
    sys.path.insert(0,str(HERE/'.vendor'))

from PySide6.QtCore import Qt, QEvent, QTimer, QSize, QRectF, QPointF
from PySide6.QtGui import QColor,QPainter,QPen,QPixmap,QIcon,QPainterPath,QFont,QFontDatabase,QKeySequence,QShortcut
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,
 QGridLayout,QFormLayout,QStackedWidget,QButtonGroup,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,
 QComboBox,QLineEdit,QSpinBox,QDoubleSpinBox,QCheckBox,QPlainTextEdit,QTextEdit,QAbstractSpinBox,
 QSplitter,QScrollArea,QDialog,QDialogButtonBox,QFileDialog,QMessageBox,QTabWidget,QSlider)

from controls_ui import ArenaPreview,CalibrationPreview,JoystickDialog,StickList
from protocol import STICK_CENTER,STICK_DEADZONE
from distance_view import DistanceView
from station_service import StationService
from devices import AnchorEvidence
from model import Waypoint,default_mission,load_mission,load_startup_mission,save_mission
from external import fit_calibration,to_field
from qt_map import RouteMap
from uwb_view import UwbView

BLUE='#285CE6';INK='#182337';MUTED='#627087'


def one_way_routes(mission):
    """桌面版航线一律以最后一点（降落点）结束。

    旧任务文件或旧默认值里的 loop=true 会把航线首尾闭合：地图上多出一条
    降落点连回 1 号航点的线，飞行时也会绕圈而不降落。加载时统一归零。
    """
    for v in mission.vehicles:
        v.loop = False
    return mission


def signal_entries(service, now=None):
    """Vehicles that have a planned route or are already flying, for the signal-bar list."""
    now = time.monotonic() if now is None else now
    out = []
    for v in service.mission.vehicles:
        r = service.fleet.runtime.get(v.number)
        if r is None:
            continue
        active = bool(v.route) or r.launching or r.running or r.landing or r.stick.armed
        if not active:
            continue
        online = service.fleet.online(v.number, now)
        out.append(dict(number=v.number, name=v.name, tag=v.tag, color=v.color,
                        state=r.state if online else '离线',
                        rx=r.stick.rx, ry=r.stick.ry, online=online))
    return out


STYLE='''
* { font-family:"Microsoft YaHei UI"; font-size:13px; color:#182337; }
QMainWindow, QWidget#workspace { background:#F4F6FA; }
QFrame#sidebar { background:#FFFFFF; border-right:1px solid #E2E7F0; }
QFrame#panel { background:#FFFFFF; border:1px solid #E2E7F0; border-radius:10px; }
QFrame#signalCard { background:#FFFFFF; border:1px solid #E7ECF5; border-radius:8px; }
QFrame#topbar { background:#FFFFFF; border-bottom:1px solid #E2E7F0; }
QWidget#diagnosticPane { background:#FFFFFF; }
QLabel#brand { font-size:21px; font-weight:700; }
QLabel#title { font-size:25px; font-weight:600; }
QLabel#subtitle, QLabel#muted { color:#627087; }
QLabel#section { font-size:16px; font-weight:600; }
QLabel#status { background:#EEF2F8; border-radius:5px; padding:6px 10px; color:#53627A; }
QLabel#notice { background:#EAF0FF; color:#244998; border-radius:7px; padding:10px 14px; }
QPushButton { background:#FFFFFF; border:1px solid #D8E0EC; border-radius:7px; padding:8px 14px; min-height:18px; }
QPushButton:hover { background:#F0F4FC; border-color:#AEBED8; }
QPushButton:pressed { background:#E4EBF8; }
QPushButton:disabled { background:#F3F5F9; color:#8994A6; border-color:#E1E6EF; }
QPushButton:focus { border:2px solid #7192E9; padding:7px 13px; }
QPushButton#primary { background:#285CE6; color:white; border-color:#285CE6; }
QPushButton#primary:hover { background:#204EC7; }
QPushButton#primary:disabled { background:#B9C8EE; border-color:#B9C8EE; color:#FFFFFF; }
QPushButton#danger { background:#FFF1F2; color:#A92F40; border-color:#E7BBC2; }
QPushButton#danger:hover { background:#FCE0E4; }
/* 放飞控制列表：一行一只蝴蝶。琥珀色＝已解锁，暖黄色＝灯亮，红色＝停止扑翼。 */
QPushButton#rowpick { border:0; background:transparent; padding:3px 6px; font-weight:600; text-align:left; }
QPushButton#rowpick:hover { background:#F4F6FA; border-radius:6px; }
QPushButton#rowpick:focus { border:2px solid #7192E9; padding:1px 4px; border-radius:6px; }
QPushButton#arm, QPushButton#lamp, QPushButton#rowstop { padding:5px 10px; min-height:16px; }
QPushButton#arm:focus, QPushButton#lamp:focus, QPushButton#rowstop:focus { padding:4px 9px; }
QPushButton#arm:checked { background:#FFF1E0; border-color:#E3A25A; color:#8A4B00; font-weight:600; }
QPushButton#arm:checked:hover { background:#FDE6CC; }
QPushButton#lamp:checked { background:#FFF8D6; border-color:#D9C25A; color:#6B5600; font-weight:600; }
QPushButton#lamp:checked:hover { background:#FFF2B8; }
QPushButton#rowstop { background:#FFF1F2; color:#A92F40; border-color:#E7BBC2; }
QPushButton#rowstop:hover { background:#FCE0E4; }
QFrame#fleetRow { border-radius:7px; }
QFrame#fleetRow[selected="true"] { background:#EBF1FF; }
QWidget#fleetList { background:transparent; }
/* 航点表比普通表更紧凑：右栏高度有限，要给放飞控制留位置。 */
QTableWidget#waypoints::item { padding:4px 8px; }
QTableWidget#waypoints QHeaderView::section { padding:6px 8px; }
QPushButton#nav { border:0; text-align:left; padding:11px 15px; background:transparent; color:#627087; }
QPushButton#nav:hover { background:#F4F6FA; }
QPushButton#nav:checked { background:#EAF0FF; color:#285CE6; font-weight:600; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background:white; border:1px solid #D8E0EC; border-radius:6px; padding:7px 10px; min-height:18px; selection-background-color:#DCE6FF; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color:#285CE6; }
QLineEdit:disabled,QComboBox:disabled,QSpinBox:disabled,QDoubleSpinBox:disabled { background:#F3F5F9; color:#8994A6; }
QComboBox::drop-down { border:0; width:22px; }
QTableWidget { background:white; border:0; alternate-background-color:#FAFBFE; selection-background-color:#EBF1FF; selection-color:#182337; gridline-color:#EDF0F6; }
QTableWidget::item { padding:8px; border-bottom:1px solid #EDF0F6; }
QHeaderView::section { background:#F5F7FB; color:#627087; border:0; border-bottom:1px solid #E2E7F0; padding:11px 8px; font-weight:500; }
QTableCornerButton::section { background:#F5F7FB; border:0; }
QPlainTextEdit { background:white; border:1px solid #E2E7F0; border-radius:7px; padding:8px; selection-background-color:#DCE6FF; }
QScrollArea { border:0; background:transparent; }
QScrollBar:vertical { background:#F3F5F9; width:9px; margin:0; }
QScrollBar::handle:vertical { background:#BEC9DA; border-radius:4px; min-height:30px; }
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical { height:0; }
QCheckBox { spacing:8px; }
QCheckBox::indicator { width:15px; height:15px; }
QToolTip { background:white; color:#182337; border:1px solid #CCD6E6; padding:6px; }
'''


def label(text='',kind=None,wrap=False):
    w=QLabel(text)
    if kind:w.setObjectName(kind)
    w.setWordWrap(wrap)
    w.setTextFormat(Qt.TextFormat.PlainText)
    return w


def button(text,fn=None,kind=None):
    w=QPushButton(text)
    if kind:w.setObjectName(kind)
    if fn:w.clicked.connect(fn)
    return w


def panel():
    w=QFrame();w.setObjectName('panel');v=QVBoxLayout(w);v.setContentsMargins(22,20,22,20);v.setSpacing(14)
    return w,v


def table(headers):
    w=QTableWidget(0,len(headers));w.setHorizontalHeaderLabels(headers)
    w.verticalHeader().hide();w.verticalHeader().setDefaultSectionSize(46)
    w.setShowGrid(False);w.setAlternatingRowColors(True)
    w.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    w.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    w.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    w.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    w.setMinimumHeight(150)
    return w


def fill_table(w,rows,colors=None):
    selected=w.currentItem()
    key=w.item(w.currentRow(),0).data(Qt.ItemDataRole.UserRole) if selected and w.currentRow()>=0 else None
    colors=colors or {}
    w.setUpdatesEnabled(False);w.blockSignals(True);w.setRowCount(len(rows))
    for i,(rowkey,values) in enumerate(rows):
        for j,value in enumerate(values):
            item=w.item(i,j)
            if item is None:item=QTableWidgetItem();w.setItem(i,j,item)
            colour=colors.get(rowkey) if j==0 else None
            text=('● ' if colour else '')+str(value)
            if item.text()!=text:item.setText(text)
            item.setData(Qt.ItemDataRole.UserRole,rowkey)
            if j==0:item.setForeground(QColor(colour or INK))
            else:
                good=any(k in text for k in ('已配对本网关','测距正在更新','可控制','SPI 正常'))
                bad=any(k in text for k in ('过期','失败','异常'))
                item.setForeground(QColor('#21724D' if good else '#A92F40' if bad else MUTED))
        if rowkey==key:w.selectRow(i)
    w.blockSignals(False);w.setUpdatesEnabled(True)


def selected_key(w):
    item=w.item(w.currentRow(),0)
    return item.data(Qt.ItemDataRole.UserRole) if item else None


def number_input(value,minimum=0,maximum=200,decimals=2):
    w=QDoubleSpinBox();w.setRange(minimum,maximum);w.setDecimals(decimals);w.setValue(value);w.setSingleStep(.1)
    return w


def butterfly_logo(p,size):
    """The butterfly mark in a size×size box: the sidebar draws it at 22 px, the launcher icon at 256 px."""
    p.save();p.scale(size/22,size/22)
    path=QPainterPath(QPointF(11,11));path.cubicTo(0,0,0,17,9,14);path.cubicTo(4,22,11,22,11,12)
    path.cubicTo(22,0,22,17,13,14);path.cubicTo(18,22,11,22,11,12);p.drawPath(path);p.drawLine(11,7,11,18)
    p.restore()


def nav_icon(index):
    pix=QPixmap(22,22);pix.fill(Qt.GlobalColor.transparent)
    p=QPainter(pix);p.setRenderHint(QPainter.RenderHint.Antialiasing);p.setPen(QPen(QColor('#627087'),1.6))
    if index==0:
        p.drawEllipse(QRectF(7,7,8,8));p.drawArc(QRectF(3,3,16,16),30*16,120*16);p.drawArc(QRectF(3,3,16,16),210*16,120*16)
    elif index==1:
        butterfly_logo(p,22)
    elif index==2:
        p.drawRect(QRectF(7,7,8,8));p.drawLine(11,2,11,7);p.drawLine(11,15,11,20);p.drawLine(2,11,7,11);p.drawLine(15,11,20,11)
    elif index==3:
        # Tag-to-anchor distance icon (two nodes linked by dashed measurement line)
        p.drawLine(5,16,17,6);p.drawLine(5,12,5,16);p.drawLine(5,16,9,16);p.drawLine(13,6,17,6);p.drawLine(17,6,17,10)
        p.setBrush(QColor('white'));p.drawEllipse(QRectF(3,14,4,4));p.drawEllipse(QRectF(15,4,4,4))
    elif index==4:
        p.drawLine(4,17,10,5);p.drawLine(10,5,18,14)
        for x,y in ((4,17),(10,5),(18,14)):p.drawEllipse(QRectF(x-2,y-2,4,4))
    elif index==5:
        for x,y in ((5,7),(11,15),(17,8)):
            p.drawLine(x,3,x,19);p.setBrush(QColor('white'));p.drawEllipse(QRectF(x-2,y-2,4,4))
    else:
        p.drawRoundedRect(QRectF(4,3,14,17),2,2)
        for y in (7,11,15):p.drawLine(7,y,15,y)
    p.end();return QIcon(pix)


class PositioningFullscreen(QDialog):
    """Full-screen positioning view: the metric route map, with one read-only stick on each side.

    The sticks mirror what the AI currently commands (rx on the left, ry on the right), so the
    autopilot's steering is visible the same way a turning steering wheel is.
    """

    def __init__(self,service,number=None,parent=None):
        super().__init__(parent)
        self.service=service
        self.setWindowTitle('定位全屏显示')
        if parent is not None:self.setStyleSheet(parent.styleSheet())
        root=QVBoxLayout(self);root.setContentsMargins(18,14,18,14);root.setSpacing(10)
        head=QHBoxLayout();head.addWidget(label('定位全屏显示','section'));self.head_info=label('','muted')
        head.addWidget(self.head_info);head.addStretch()
        self.launch_button=button('起飞',self._launch);self.launch_button.setToolTip('与主界面的“起飞”相同：只起飞已解锁的蝴蝶')
        self.stop_button=button('停止全部扑翼',self._stop,'danger');self.stop_button.setToolTip('立即发送停止扑翼指令（等同主界面“停止全部扑翼”）')
        head.addWidget(self.launch_button);head.addWidget(self.stop_button);head.addWidget(label('Esc 退出','muted'));head.addWidget(button('退出全屏',self.close));root.addLayout(head)
        body=QHBoxLayout();body.setSpacing(14)
        side=QFrame();side.setObjectName('panel');side.setFixedWidth(336)
        sv=QVBoxLayout(side);sv.setContentsMargins(10,10,10,10);sv.setSpacing(7)
        sv.addWidget(label('各蝴蝶实时控制','section'))
        self.stick_list=StickList()
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.stick_list);sv.addWidget(scroll,1)
        body.addWidget(side,0)
        self.map=RouteMap(self.service);self.map.editing=False;self.map.number=number
        self.map.setMinimumSize(240,200);self.map.vehiclePicked.connect(self._pick);body.addWidget(self.map,1)
        root.addLayout(body,1)
        self.timer=QTimer(self);self.timer.timeout.connect(self.sync);self.timer.start(33)
        self.sync()

    def _pick(self,number):
        self.map.number=number;self.sync()

    def _launch(self):
        parent=self.parent()
        if parent is not None and hasattr(parent,'launch_armed'):parent.launch_armed(self)
        self.sync()

    def _stop(self):
        parent=self.parent()
        if parent is not None and hasattr(parent,'stop_all'):parent.stop_all()
        self.sync()

    def sync(self):
        s=self.service
        n=self.map.number;r=s.fleet.runtime.get(n) if n is not None else None
        self.stick_list.sync(signal_entries(s))
        self.map.update()
        ready=s.fleet.link_ready and s.connected;scanning=time.monotonic()<s.discovery_until
        due=[v.number for v in s.mission.vehicles if s.fleet.ready_to_launch(v.number)]
        self.launch_button.setText(f'起飞 · 已解锁 {len(due)} 只' if due else '起飞')
        self.launch_button.setEnabled(ready and bool(due) and not scanning)
        self.stop_button.setEnabled(ready)
        if n is None or r is None:
            self.head_info.setText('');return
        v=s.fleet.vehicle(n)
        pos=f'({r.pose.x:.2f}, {r.pose.y:.2f}, {r.pose.z:.2f}) m' if r.pose else '等待定位'
        self.head_info.setText(f'{v.name} · {r.state} · {pos}')


class Workbench(QMainWindow):
    TITLES=[('连接与发现','连接网关，找到蝴蝶，再完成配对与标签绑定。'),('蝴蝶机队','按真实设备管理控制链路、标签对应关系和手动操作。'),
            ('基站诊断','查看无线测距证据，或连接 USB 查询 BU01 的运行与硬件状态。'),('测距监控','实时查看每个标签到各基站的斜距矩阵、明细与空间测距连线。'),
            ('航线规划','为每只蝴蝶画一条航线：从它的当前位置出发，最后一个点降落。'),
            ('场地与校准','设置基站坐标、飞行边界和每只蝴蝶的控制参数；动捕外部定位（XYZ 回传）在右栏下方，需向下滚动。'),
            ('运行日志','按来源追踪接入、诊断与控制过程，保留原始数据。')]

    def __init__(self,service=None):
        super().__init__()
        # Offscreen/isolated Windows sessions may not enumerate installed fonts.
        # Register the user's existing system fonts without copying or redistributing them.
        for font_path in ('C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/msyhbd.ttc','C:/Windows/Fonts/segoeui.ttf'):
            if Path(font_path).exists():QFontDatabase.addApplicationFont(font_path)
        QApplication.instance().setFont(QFont('Microsoft YaHei UI',10))
        self.service=service or StationService(default_mission(),HERE/'mission.local.json')
        one_way_routes(self.service.mission)
        self.setWindowTitle('ButterVox蝶舞集群工作台 · 设备、诊断与群控')
        available=QApplication.primaryScreen().availableGeometry()
        self.resize(min(1480,available.width()-64),min(940,available.height()-64));self.setMinimumSize(1120,740)
        self.setStyleSheet(STYLE)
        self.last_log=0;self.selected_number=None;self.device_snapshot=None;self.display_revision=0;self._syncing_coords=False
        self.fullscreen=None
        self._build();self.anchor_tabs.currentChanged.connect(lambda _:self.refresh());self.refresh_ports();self.refresh_settings();self.refresh()
        self.timer=QTimer(self);self.timer.timeout.connect(self.pulse);self.timer.start(30)
        self.ui_timer=QTimer(self);self.ui_timer.timeout.connect(self.refresh);self.ui_timer.start(200)
        self.port_timer=QTimer(self);self.port_timer.timeout.connect(self.refresh_ports);self.port_timer.start(2500)
        QShortcut(QKeySequence('F8'),self,activated=self.stop_all)
        QShortcut(QKeySequence('Ctrl+S'),self,activated=self.save)
        QApplication.instance().installEventFilter(self)

    def act(self,fn,*args):
        try:return fn(*args)
        except (ValueError,OSError,KeyError) as exc:
            self.service.log(str(exc),'warning');self.banner.setText(str(exc));return None

    def _build(self):
        root=QWidget();root.setObjectName('workspace');self.setCentralWidget(root)
        row=QHBoxLayout(root);row.setContentsMargins(0,0,0,0);row.setSpacing(0)
        side=QFrame();side.setObjectName('sidebar');side.setFixedWidth(188)
        nav=QVBoxLayout(side);nav.setContentsMargins(18,26,18,20);nav.setSpacing(8)
        # 侧栏固定 188px：品牌名单行放不下，按“英文 / 中文”分两行显示。
        brand=QHBoxLayout();logo=label();logo.setPixmap(nav_icon(1).pixmap(28,28));logo.setContentsMargins(0,3,0,0);logo.setAlignment(Qt.AlignmentFlag.AlignTop)
        brand.addWidget(logo);brand.addWidget(label('ButterVox\n蝶舞集群','brand'));brand.addStretch();nav.addLayout(brand)
        nav.addWidget(label('群控工作台','muted'));nav.addSpacing(28)
        self.nav_group=QButtonGroup(self);self.nav_group.setExclusive(True)
        for i,(name,_) in enumerate(self.TITLES):
            b=button(name,lambda checked=False,k=i:self.navigate(k),'nav');b.setCheckable(True);b.setIcon(nav_icon(i));b.setIconSize(QSize(21,21))
            self.nav_group.addButton(b,i);nav.addWidget(b)
        self.nav_group.button(0).setChecked(True);nav.addStretch()
        nav.addWidget(label('数据来源','muted'))
        self.source_badge=label('实机 / 未连接','status');nav.addWidget(self.source_badge)
        self.demo_button=button('打开示例仿真',self.toggle_demo);nav.addWidget(self.demo_button);nav.addSpacing(12)
        nav.addWidget(label('支持 V54 三路遥测\n自动航线需完整反馈','muted',True));row.addWidget(side)
        main=QVBoxLayout();main.setContentsMargins(0,0,0,0);main.setSpacing(0);row.addLayout(main,1)
        top=QFrame();top.setObjectName('topbar');topbar=QHBoxLayout(top);topbar.setContentsMargins(30,14,30,14)
        self.top_status=label('网关未连接','status');topbar.addWidget(self.top_status);topbar.addStretch()
        # 外部定位启用后，顶栏显示动捕系统（公司）名称和数据状态；机载模式下隐藏。
        self.position_badge=label('','status');self.position_badge.hide();topbar.addWidget(self.position_badge)
        self.mode_label=label('实机模式','muted');topbar.addWidget(self.mode_label)
        topbar.addWidget(button('保存任务',self.save));topbar.addWidget(button('打开任务',self.open))
        self.stop_button=button('停止全部扑翼  F8 / 空格',self.stop_all,'danger');self.stop_button.setToolTip('飞行中按空格也可立即停止全部扑翼，不做二次确认；在输入框里打字不会触发。');topbar.addWidget(self.stop_button);main.addWidget(top)
        content=QVBoxLayout();content.setContentsMargins(30,26,30,18);content.setSpacing(18);main.addLayout(content,1)
        self.page_title=label(self.TITLES[0][0],'title');self.subtitle=label(self.TITLES[0][1],'subtitle')
        content.addWidget(self.page_title);content.addWidget(self.subtitle)
        self.stack=QStackedWidget();content.addWidget(self.stack,1)
        self._connection_page();self._fleet_page();self._anchor_page();self._distance_page();self._route_page();self._settings_page();self._logs_page()
        self.banner=label('先插入 AI BOX1 网关。不会自动打开串口、解锁或起飞。','notice',True);content.addWidget(self.banner)

    def page(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(0,0,0,0);v.setSpacing(18);self.stack.addWidget(w);return w,v

    def _connection_page(self):
        _,layout=self.page()
        box,v=panel();top=QHBoxLayout();top.addWidget(label('AI BOX1 网关','section'));top.addStretch();self.gateway_detail=label('未检测到协议握手','muted');top.addWidget(self.gateway_detail);v.addLayout(top)
        line=QHBoxLayout();self.gateway_ports=QComboBox();self.gateway_ports.setMinimumWidth(270);line.addWidget(self.gateway_ports,2)
        self.gateway_baud=QComboBox();self.gateway_baud.addItems(['921600','115200']);line.addWidget(self.gateway_baud)
        line.addWidget(button('刷新串口',self.refresh_ports));self.connect_button=button('连接网关',self.connect_gateway,'primary');line.addWidget(self.connect_button);v.addLayout(line)
        self.gateway_hint=label('网关握手成功后，才能开始无线发现。串口列表只显示 USB 设备。','muted',True);v.addWidget(self.gateway_hint);layout.addWidget(box)
        area=QSplitter(Qt.Orientation.Horizontal)
        box,v=panel();head=QHBoxLayout();head.addWidget(label('发现的蝴蝶','section'));head.addStretch()
        self.scan_button=button('发现蝴蝶',lambda:self.act(self.service.discover,False));self.pair_button=button('配对 30 秒',lambda:self.act(self.service.discover,True),'primary')
        head.addWidget(self.scan_button);head.addWidget(self.pair_button);v.addLayout(head)
        self.scan_state=label('发现包括未登记和绑定到其他遥控器的蝴蝶。','muted',True);v.addWidget(self.scan_state)
        self.discovery_table=table(['设备名称','蝴蝶 MAC','配对状态','电量','RSSI','最近接收'])
        self.discovery_table.itemSelectionChanged.connect(self.discovery_selection);v.addWidget(self.discovery_table,1)
        self.discovery_empty=label('暂未收到蝴蝶状态帧。先连接网关，再开启发现窗口，并在窗口内给蝴蝶上电。','muted',True);v.addWidget(self.discovery_empty)
        actions=QHBoxLayout();actions.addWidget(button('登记 / 绑定标签',self.register_selected,'primary'));self.pair_selected_button=button('单播配对所选',self.pair_selected);actions.addWidget(self.pair_selected_button);actions.addWidget(button('结束发现',lambda:self.service.cancel_discovery()));actions.addStretch();v.addLayout(actions);area.addWidget(box)
        box,v=panel();box.setMinimumWidth(225);v.addWidget(label('首次接入','section'))
        for title,body in [('1  连接网关','插入 AI BOX1，选择它的 USB 串口，等待显示网关 MAC 与信道。'),('2  发现并配对','先开配对窗口，再给地面上的蝴蝶上电或重启。Wi-Fi 热点不是 ESP-NOW 遥控模式。'),('3  绑定定位标签','选中设备，填写搭载的 BU01 标签 ID。控制地址与定位标签将在任务里保存。')]:
            v.addWidget(label(title,'section'));v.addWidget(label(body,'muted',True));v.addSpacing(8)
        self.discovered_detail=label('选中左侧设备查看绑定目标。','muted',True);v.addStretch();v.addWidget(self.discovered_detail);area.addWidget(box)
        area.setStretchFactor(0,4);area.setStretchFactor(1,1);layout.addWidget(area,1)

    def _fleet_page(self):
        _,layout=self.page();line=QHBoxLayout();line.addWidget(button('从发现列表添加',lambda:self.navigate(0),'primary'))
        line.addWidget(button('手动登记 MAC',lambda:self.registration_dialog()));line.addWidget(button('绑定 / 修改标签',self.bind_fleet));line.addWidget(button('移出机队',self.remove_fleet));line.addStretch()
        line.addWidget(button('摇杆识别 / 试动',self.open_joystick,'primary'));line.addWidget(button('连接所选蝴蝶',self.connect_butterfly));layout.addLayout(line)
        split=QSplitter(Qt.Orientation.Horizontal);box,v=panel()
        self.fleet_table=table(['蝴蝶','标签','空间坐标 (X, Y, Z) / m','控制链路','状态回传','电量','MAC']);self.fleet_table.itemSelectionChanged.connect(self.fleet_selection)
        self.fleet_table.itemDoubleClicked.connect(lambda _:self.open_joystick())
        self.fleet_table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeMode.ResizeToContents)
        self.fleet_table.horizontalHeader().setSectionResizeMode(6,QHeaderView.ResizeMode.ResizeToContents)
        v.addWidget(self.fleet_table);self.fleet_empty=label('机队为空。发现并登记真实蝴蝶后，会出现在这里。','muted',True);v.addWidget(self.fleet_empty)
        v.addWidget(label('提示：双击任意蝴蝶行可打开虚拟摇杆窗口，支持闪灯识别与左右/前后轻晃辨认实体机身。','muted',True));split.addWidget(box)
        box,v=panel();box.setMinimumWidth(250);head=QHBoxLayout()
        self.fleet_dot=QLabel('●');self.fleet_dot.setStyleSheet('color:#C9D1DE; font-size:16px;')
        self.fleet_dot.setToolTip('颜色与航线规划、地图上的该蝴蝶一致')
        head.addWidget(self.fleet_dot);head.addWidget(label('所选蝴蝶','section'));head.addStretch();v.addLayout(head)
        self.fleet_detail=label('请先选择设备。','muted',True);v.addWidget(self.fleet_detail)
        grid=QGridLayout();self.manual_buttons=[]
        names=[('开关灯','light'),('解锁','arm'),('起飞','takeoff'),('左转','left'),('直飞','straight'),('右转','right'),('拉高','climb'),('降低','dive'),('特技切换','stunt'),('停止扑翼','stop')]
        for i,(text,cmd) in enumerate(names):
            b=button(text,lambda checked=False,c=cmd:self.manual(c),'danger' if cmd=='stop' else None)
            if cmd=='stop':grid.addWidget(b,3,0,1,3)
            else:grid.addWidget(b,i//3,i%3)
            self.manual_buttons.append(b)
        v.addLayout(grid);v.addWidget(label('先确认地面控制链路。停止扑翼会清除解锁位；它不等于降落。','muted',True));v.addStretch()
        v.addWidget(button('为它规划航线',self.route_for_selected,'primary'));split.addWidget(box);split.setStretchFactor(0,3);split.setStretchFactor(1,1);layout.addWidget(split,1)

    def _anchor_page(self):
        _,layout=self.page();split=QSplitter(Qt.Orientation.Horizontal)
        left=QWidget();leftbox=QVBoxLayout(left);leftbox.setContentsMargins(0,0,0,0);leftbox.setSpacing(16)
        box,v=panel();v.addWidget(label('无线测距状态','section'));self.anchor_table=table(['基站','坐标 / m','测距状态','最近更新','标签','有效样本'])
        v.addWidget(self.anchor_table);v.addWidget(label('“尚无测距证据”不能直接判为基站损坏。它也可能是标签未运行、信道不一致或未开启转发。','muted',True));leftbox.addWidget(box,2)
        box,v=panel();v.addWidget(label('标签接收情况','section'));self.tag_table=table(['标签 ID','基站覆盖','最近更新','所属蝴蝶','样本数']);v.addWidget(self.tag_table);leftbox.addWidget(box,1)
        self.anchor_tabs=QTabWidget();self.anchor_tabs.addTab(left,'基站概览');self.uwb_view=UwbView(self.service);self.anchor_tabs.addTab(self.uwb_view,'UWB 数据');split.addWidget(self.anchor_tabs)
        scroll=QScrollArea();scroll.setWidgetResizable(True);content=QWidget();content.setObjectName('diagnosticPane');v=QVBoxLayout(content);v.setContentsMargins(20,18,12,12);v.setSpacing(13)
        v.addWidget(label('USB 深度诊断','section'));v.addWidget(label('把要检查的 C3 用 USB 接到电脑。这里查询的是当前 USB 设备，不是自动远程检查所有基站。','muted',True))
        self.usb_ports=QComboBox();v.addWidget(self.usb_ports);line=QHBoxLayout();self.usb_connect_button=button('连接配置口',self.usb_connect,'primary');line.addWidget(self.usb_connect_button);line.addWidget(button('重新查询',lambda:self.act(self.service.usb_query)));v.addLayout(line)
        self.usb_summary=label('未连接 BU01 配置口。','muted',True);v.addWidget(self.usb_summary)
        self.usb_checks=label('芯片 ID：待查询\nSPI：待查询\n初始化：待查询\n测距运行：待查询\n错误计数：待查询','muted',True);v.addWidget(self.usb_checks)
        line=QHBoxLayout();self.usb_start=button('初始化并启动',lambda:self.act(self.service.usb_run,True));self.usb_stop=button('停止测距',lambda:self.act(self.service.usb_run,False));line.addWidget(self.usb_start);line.addWidget(self.usb_stop);v.addLayout(line)
        self.usb_parameter_widget=QWidget();params=QVBoxLayout(self.usb_parameter_widget);params.setContentsMargins(0,12,0,0);params.setSpacing(13)
        params.addWidget(label('设备参数','section'));form=QFormLayout();form.setSpacing(9);self.usb_fields={}
        for key,title,maximum in [('ADDR','设备地址',255),('ANCHORS','基站数量',45),('PERIOD_MS','周期 / ms',60000),('CH','ESP-NOW 信道',13),('TXPWR','发射功率 / dBm',20),('TAGS','标签总数',12)]:
            w=QSpinBox();w.setRange(0,maximum);self.usb_fields[key]=w
        role=QComboBox();role.addItems(['ANCHOR','TAG']);self.usb_fields['ROLE']=role
        form.addRow('角色',role)
        for key,title in [('ADDR','设备地址'),('ANCHORS','基站数量'),('PERIOD_MS','周期 / ms'),('CH','ESP-NOW 信道'),('TXPWR','功率 / dBm'),('TAGS','标签总数')]:form.addRow(title,self.usb_fields[key])
        peer=QLineEdit();peer.setPlaceholderText('网关 MAC');self.usb_fields['PEER']=peer;form.addRow('转发目标',peer)
        for key,title in [('SWARM','多标签调度'),('ESPNOW','无线转发'),('AUTORUN','上电自动运行')]:
            w=QCheckBox(title);self.usb_fields[key]=w;form.addRow('',w)
        params.addLayout(form);params.addWidget(button('填入当前网关',self.fill_gateway_peer));self.apply_usb_button=button('应用并保存到设备',self.usb_apply,'primary');params.addWidget(self.apply_usb_button)
        params.addWidget(label('应用参数会暂停测距、重新初始化并保存。SPI 接线与天线校准值不会被本表覆盖。','muted',True));v.addWidget(self.usb_parameter_widget)
        self.usb_parameter_hint=label('连接并查询 BU01 后，会显示可编辑参数。','muted',True);v.addWidget(self.usb_parameter_hint);v.addStretch();scroll.setWidget(content);scroll.setMinimumWidth(300);split.addWidget(scroll)
        split.setStretchFactor(0,3);split.setStretchFactor(1,1);layout.addWidget(split,1)

    def _distance_page(self):
        _,layout=self.page()
        self.distance_view=DistanceView(self.service)
        layout.addWidget(self.distance_view,1)

    def _route_page(self):
        # 航线 = 蝴蝶当前位置（起点）→ 途经航点 → 最后一个点（降落点）。起点不存进航线。
        _,layout=self.page();bar=QHBoxLayout();bar.addWidget(label('规划对象'));self.route_vehicle=QComboBox();self.route_vehicle.setMinimumWidth(150);self.route_vehicle.currentIndexChanged.connect(self.route_selection);bar.addWidget(self.route_vehicle)
        self.edit_check=QCheckBox('编辑航点');self.edit_check.setChecked(True);self.edit_check.toggled.connect(lambda v:setattr(self.map,'editing',v));bar.addWidget(self.edit_check)
        bar.addSpacing(10);bar.addWidget(label('新增航点高度 / m'));self.route_height=number_input(1,.1,30);self.route_height.valueChanged.connect(lambda x:setattr(self.map,'new_height',x));bar.addWidget(self.route_height)
        bar.addStretch();self.fullscreen_button=button('全屏定位',self.open_fullscreen);self.fullscreen_button.setToolTip('全屏查看定位地图与两个虚拟摇杆，按 Esc 或“退出全屏”返回')
        bar.addWidget(self.fullscreen_button);bar.addWidget(button('适应场地',lambda:self.map.fit()));layout.addLayout(bar)
        split=QSplitter(Qt.Orientation.Horizontal);box,v=panel();v.setContentsMargins(0,0,0,0);self.map=RouteMap(self.service);self.map.routeChanged.connect(self.route_changed)
        self.map.vehiclePicked.connect(self.pick_route_vehicle)
        # 双击航点打开编辑框：放到下一轮事件循环，不在鼠标事件里套一个模态循环。
        self.map.waypointActivated.connect(lambda index:QTimer.singleShot(0,lambda index=index:self.edit_waypoint(index)));v.addWidget(self.map,1)
        # 这行提示平时说明画法，鼠标在地图上时临时换成光标坐标，移开后恢复。
        self.map_hint='虚线环＝起点（蝴蝶当前位置），方块＝降落点；彩色实线＝所选蝴蝶航线，彩色虚线＝其他蝴蝶航线，点线＝本次飞行轨迹（落地后隐藏）。点击添加航点，最后一个点就是降落点；双击线段可在中间插入，拖动调整，右键删除；点蝴蝶可切换规划对象。'
        self.cursor=label(self.map_hint,'muted',True);self.map.cursorChanged.connect(self.cursor.setText);self.map.cursorLeft.connect(lambda:self.cursor.setText(self.map_hint));v.addWidget(self.cursor);split.addWidget(box)
        side=QWidget();side.setMinimumSize(448,600);sv=QVBoxLayout(side);sv.setContentsMargins(0,0,0,0);sv.setSpacing(18)
        # AI 信号条：每只已规划/已起飞的蝴蝶一行，同时显示 rx 转向和 ry 升降；只读。
        box,v=panel();head=QHBoxLayout();head.addWidget(label('AI 虚拟信号条','section'));head.addStretch();self.autopilot_state=label('未启动','status');head.addWidget(self.autopilot_state);v.addLayout(head)
        self.ai_sticks=StickList()
        signal_scroll=QScrollArea();signal_scroll.setWidgetResizable(True);signal_scroll.setFrameShape(QFrame.Shape.NoFrame)
        signal_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        signal_scroll.setWidget(self.ai_sticks);signal_scroll.setMinimumHeight(172);signal_scroll.setMaximumHeight(340)
        v.addWidget(signal_scroll)
        self.stick_hint=label('每只蝴蝶两行：转向 rx 与升降 ry；彩色条越长表示偏离中位越多。','muted',True);v.addWidget(self.stick_hint);sv.addWidget(box)
        # 放飞控制：逐只解锁 → 一个入口启动全部已解锁蝴蝶的 AI 自动驾驶（含起飞与沿线导航）。
        box,v=panel();head=QHBoxLayout();head.addWidget(label('放飞控制','section'));head.addStretch();self.launch_state=label('','status');head.addWidget(self.launch_state);v.addLayout(head)
        line=QHBoxLayout();self.launch_button=button('启动所有蝴蝶 AI 自动驾驶',self.launch_armed,'primary');line.addWidget(self.launch_button,2)
        self.route_pause_button=button('退出所选航线 · 人工接管',self.pause_current);line.addWidget(self.route_pause_button,3);v.addLayout(line)
        self.launch_button.setToolTip('对全部已解锁且仍在地面的蝴蝶：先做起飞前校验，再一键起飞并沿各自航线自动飞行，到达降落点自动降落；实机起飞前会确认。')
        v.addWidget(label('只有已解锁的蝴蝶会启动；未解锁的收不到起飞与航线指令。','muted',True))
        # 高度数据开关：取消勾选＝只按平面位置引导。随时生效，随任务保存。
        self.use_height=QCheckBox('使用高度数据（气压计）');self.use_height.setChecked(self.service.mission.use_height)
        self.use_height.setToolTip('取消勾选＝只按平面位置引导：定位、到点和边界不看高度，不发升降舵，飞到最后一个点直接上锁停翅（从当时的高度落下）。随时可以切换，随任务保存。')
        self.use_height.toggled.connect(self.toggle_height);v.addWidget(self.use_height)
        # 航线引导方式：沿线＝航点拟合平滑样条后连续跟踪；追点＝沿用逐航点追点，便于对比。
        mode_row=QHBoxLayout();mode_row.addWidget(label('航线引导'))
        self.route_mode=QComboBox();self.route_mode.addItem('沿线跟踪（平滑样条）','path');self.route_mode.addItem('追点（逐航点）','point')
        self.route_mode.setCurrentIndex(self.route_mode.findData(self.service.mission.route_mode))
        self.route_mode.setToolTip('沿线：把途经点拟合成平滑弧线，配合前视距离和位置预测提前转弯；追点：逐航点追点，使用原有的转向提前参数。')
        self.route_mode.currentIndexChanged.connect(self.toggle_route_mode);mode_row.addWidget(self.route_mode,1);v.addLayout(mode_row)
        # 解锁后实时显示启动前检查结果：缺什么一眼可见，不必点了“启动”才被拒绝。
        self.launch_check=label('','notice',True);self.launch_check.setVisible(False);v.addWidget(self.launch_check)
        holder=QWidget();holder.setObjectName('fleetList');self.fleet_layout=QVBoxLayout(holder);self.fleet_layout.setContentsMargins(0,0,0,0);self.fleet_layout.setSpacing(6)
        self.fleet_scroll=QScrollArea();self.fleet_scroll.setWidgetResizable(True);self.fleet_scroll.setFrameShape(QFrame.Shape.NoFrame);self.fleet_scroll.setWidget(holder);self.fleet_scroll.setFixedHeight(0)
        v.addWidget(self.fleet_scroll);self.fleet_rows={};sv.addWidget(box)
        box,v=panel();head=QHBoxLayout();head.addWidget(label('航点列表','section'));head.addStretch()
        for text,fn in (('编辑',self.edit_waypoint),('删除',self.delete_waypoint),('清空',self.clear_route)):head.addWidget(button(text,fn))
        v.addLayout(head);self.route_status=label('','muted',True);v.addWidget(self.route_status)
        self.waypoint_table=table(['航点','X / m','Y / m','Z / m']);self.waypoint_table.setObjectName('waypoints');self.waypoint_table.verticalHeader().setDefaultSectionSize(30)
        self.waypoint_table.itemDoubleClicked.connect(lambda item:self.edit_waypoint());v.addWidget(self.waypoint_table,1)
        sv.addWidget(box,1)
        # 右栏整体可滚动：窗口较矮（如 1180×800）时两条面板都还能用，不会被压扁。
        column=QScrollArea();column.setWidgetResizable(True);column.setFrameShape(QFrame.Shape.NoFrame);column.setWidget(side)
        # 滚动区只负责“窗口太矮时上下滚动”：宽度必须按内容给定，不能让分割器把它压窄。
        column.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);column.setMinimumWidth(side.minimumWidth()+column.verticalScrollBar().sizeHint().width())
        split.addWidget(column);split.setStretchFactor(0,3);split.setStretchFactor(1,1);layout.addWidget(split,1)

    def _fleet_row(self,number):
        v=self.service.fleet.vehicle(number);frame=QFrame();frame.setObjectName('fleetRow');frame.setProperty('selected',False)
        h=QHBoxLayout(frame);h.setContentsMargins(8,4,8,4);h.setSpacing(8)
        shown=v.name if len(v.name)<=6 else v.name[:5]+'…'
        name=button(shown,lambda checked=False,n=number:self.pick_route_vehicle(n),'rowpick');name.setToolTip(f'{v.name}   标签 T{v.tag}   {v.mac}')
        name.setStyleSheet(f'color:{v.color};');h.addWidget(name)
        state=label('','muted');state.setMaximumWidth(84);h.addWidget(state);h.addStretch()
        arm=button('解锁',lambda checked=False,n=number:self.toggle_arm(n),'arm');arm.setCheckable(True);arm.setToolTip('只解锁这一只，机翼不动；解锁后再次点击即上锁（仅地面）')
        lamp=button('灯灭',None,'lamp');lamp.setCheckable(True);lamp.setEnabled(False);lamp.setToolTip('转向指示灯：手动摇杆或 AI 航线的 rx 离开中位时自动亮，回中自动灭')
        stop=button('停止扑翼',lambda checked=False,n=number:self.stop_one(n),'rowstop');stop.setToolTip('清除解锁位。飞行中会立即停翅，不等于降落')
        for w in (arm,lamp,stop):h.addWidget(w)
        self.fleet_layout.addWidget(frame)
        return dict(frame=frame,state=state,color=None,arm=arm,lamp=lamp,stop=stop)

    @staticmethod
    def _set_toggle(w,checked,text,enabled):
        w.blockSignals(True);w.setChecked(checked);w.setText(text);w.setEnabled(enabled);w.blockSignals(False)

    @staticmethod
    def _flight_state(v,r):
        """Short state shown in the launch list, with the colour it deserves."""
        if r.launching:return '起飞中',INK
        if r.running:
            count=len(v.route);return (f'航线 {min(r.waypoint+1,count)}/{count}' if count>1 else '飞往降落点'),INK
        if r.landing or r.state=='已降落':return '降落中' if r.landing else '已降落','#21724D'
        if r.state in ('人工接管','已停止'):return r.state,'#A92F40'
        if r.unlocked and r.stick.armed:return '待起飞',BLUE
        return r.state,None

    def refresh_launch(self,now):
        s=self.service;ready=s.fleet.link_ready and s.connected;vehicles=s.mission.vehicles
        for n in [n for n in self.fleet_rows if n not in s.fleet.runtime]:
            self.fleet_layout.removeWidget(self.fleet_rows[n]['frame']);self.fleet_rows[n]['frame'].deleteLater();self.fleet_rows.pop(n)
        for v in vehicles:
            if v.number not in self.fleet_rows:self.fleet_rows[v.number]=self._fleet_row(v.number)
        self.fleet_scroll.setFixedHeight(min(190,len(vehicles)*36+(len(vehicles)-1)*6+2) if vehicles else 0)
        due=[v.number for v in vehicles if s.fleet.ready_to_launch(v.number)];scanning=now<s.discovery_until
        self.launch_button.setText(f'启动所有蝴蝶 AI 自动驾驶 · {len(due)} 只' if due else '启动所有蝴蝶 AI 自动驾驶')
        self.launch_button.setEnabled(ready and bool(due) and not scanning)
        self._refresh_launch_check(due)
        flying=[v.number for v in vehicles if any(getattr(s.fleet.runtime[v.number],k) for k in ('launching','running','landing'))]
        locked=[v.number for v in vehicles if not s.fleet.runtime[v.number].stick.armed and v.number not in flying]
        self.launch_state.setText('发现窗口进行中' if scanning else '尚无蝴蝶' if not vehicles else
                                  ' / '.join(x for x in (f'待启动 {len(due)} 只' if due else '',f'飞行中 {len(flying)} 只' if flying else '',f'未解锁 {len(locked)} 只' if locked else '') if x))
        for v in vehicles:
            row=self.fleet_rows[v.number];r=s.fleet.runtime[v.number];on=ready and s.fleet.online(v.number,now)
            airborne=s.fleet.in_flight(v.number);armed=r.unlocked and r.stick.armed;text,color=self._flight_state(v,r)
            if row['state'].text()!=text:row['state'].setText(text)
            if row['color']!=color:row['state'].setStyleSheet(f'color:{color};' if color else '');row['color']=color
            self._set_toggle(row['arm'],armed,'上锁' if armed else '解锁',on and not airborne)
            self._set_toggle(row['lamp'],r.stick.light,'转向灯' if r.stick.light else '灯灭',False)
            row['stop'].setEnabled(ready and r.bound and (r.control_active or armed))
            selected=v.number==self.route_vehicle.currentData()
            if row['frame'].property('selected')!=selected:
                row['frame'].setProperty('selected',selected);row['frame'].style().unpolish(row['frame']);row['frame'].style().polish(row['frame'])
        n=self.route_vehicle.currentData()
        self.route_pause_button.setEnabled(n is not None and any(getattr(s.fleet.runtime[n],k) for k in ('launching','running','landing')))

    def pick_route_vehicle(self,number):
        index=self.route_vehicle.findData(number)
        if index>=0:self.route_vehicle.setCurrentIndex(index)

    def toggle_arm(self,number):
        r=self.service.fleet.runtime[number]
        self.act(self.service.arm,number,not (r.unlocked and r.stick.armed));self.refresh()


    def stop_one(self,number):
        self.act(self.service.stop_one,number);self.refresh()

    def toggle_height(self,value):
        self.act(self.service.set_use_height,value)

    def toggle_route_mode(self):
        self.act(self.service.set_route_mode,self.route_mode.currentData())

    def launch_refusals(self):
        """Why no unlocked butterfly may take off right now; [] when the takeoff may go on."""
        s=self.service
        try:numbers=s.launch_targets()
        except ValueError as exc:return [str(exc)]
        return s.fleet.preflight(numbers,time.monotonic())

    def _refresh_launch_check(self,due):
        text='';failures=[]
        if due:
            failures=self.launch_refusals()
            text='启动前检查未通过：'+'\n'.join(failures) if failures else '启动前检查：通过，可以启动'
        if text!=self.launch_check.text():
            self.launch_check.setText(text);self.launch_check.setVisible(bool(text))
            self.launch_check.setStyleSheet('color:#A92F40;' if failures else '')

    @staticmethod
    def launch_help(failures):
        """The way out for each refusal, in the operator's words."""
        text='\n'.join(failures);tips=[]
        if '校准' in text:tips.append('校准：到“场地与校准”勾选“已通过实机方向与响应校准”并点“保存当前校准”；蝴蝶还处于解锁状态时先点该行的“停止扑翼”，保存后再重新解锁。')
        if '航线' in text or '降落点' in text:tips.append('航线：回到地图至少画一个航点，最后一个点就是降落点。')
        if '状态帧' in text:tips.append('状态帧：确认蝴蝶已上电并处于 ESP-NOW 遥控模式；必要时到“连接与发现”点“配对 30 秒”。')
        if '回执' in text:tips.append('回执：等 1–2 秒再点一次“启动”；仍不行就检查蝴蝶是否已解锁、网关是否在转发。')
        if '边界' in text:tips.append('边界：把蝴蝶或航点移回场地虚线框以内。')
        if '发现窗口' in text:tips.append('发现窗口：点“结束发现”后再启动。')
        if '网关' in text or '握手' in text:tips.append('网关：到“连接与发现”重新连接网关。')
        return ('\n\n'+'\n'.join(tips)) if tips else ''

    def launch_armed(self,anchor=None):
        s=self.service;parent=anchor or self
        due=[v.name for v in s.mission.vehicles if s.fleet.ready_to_launch(v.number)]
        if not due:
            text='没有可启动的已解锁蝴蝶。请先逐只点击“解锁”，再启动 AI 自动驾驶。';self.banner.setText(text)
            if anchor is not None:QMessageBox.warning(parent,'无法启动',text)
            return
        names='、'.join(due)
        # 解锁、定位、航线、回执等检查全部在这一个入口里完成；未通过时不发起飞位。
        failures=self.launch_refusals()
        if failures:
            text='\n'.join(failures);s.log('启动前检查未通过：'+text,'warning','航线')
            QMessageBox.warning(parent,'现在不能启动',text+self.launch_help(failures))
            self.refresh();return
        if not s.sim:
            # 实机先检查再确认：点完“是”才被拒绝，看上去就像按钮没反应。
            answer=QMessageBox.question(parent,'确认启动 AI 自动驾驶',
                                        f'即将启动 {len(due)} 只已解锁的蝴蝶：{names}。\n'
                                        f'它们会先起飞，再沿各自航线自动飞行，到达最后一个点后自动降落。\n\n'
                                        f'未解锁的蝴蝶不会启动。确认启动吗？',
                                        QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
            if answer!=QMessageBox.StandardButton.Yes:return
        self.act(s.launch);self.refresh()

    def _settings_page(self):
        _,layout=self.page();scroll=QScrollArea();scroll.setWidgetResizable(True);page=QWidget();columns=QHBoxLayout(page);columns.setContentsMargins(0,0,0,0);columns.setSpacing(18)
        # Left column: Visual arena + compact parameter grid + editable anchor table
        box,v=panel()
        head=QHBoxLayout();head.addWidget(label('场地与基站可视化布局','section'));head.addStretch();head.addWidget(label('修改数值或直接拖动绿框实时预览','muted'));v.addLayout(head)
        self.arena_preview=ArenaPreview(self.service);self.arena_preview.anchorMoved.connect(self._on_anchor_dragged);v.addWidget(self.arena_preview,2)
        grid=QGridLayout();grid.setHorizontalSpacing(14);grid.setVerticalSpacing(8);self.scene_fields={}
        specs=[
            ('width','场地 X / m',200,0,0),('depth','场地 Y / m',200,0,2),('ceiling','高度上限 / m',30,0,4),
            ('margin','边界留量 / m',10,1,0),('arrival_radius','到点半径 / m',10,1,2),('min_separation','机间提醒 / m',10,1,4),
            ('range_ttl','测距有效 / s',10,2,0),('height_ttl','高度有效 / s',5,2,2),('max_rms','残差上限 / m',5,2,4),
            ('arrival_height','到点高度容差 / m',5,3,0),
            ('flat_height','平面定位假定高度 / m',30,3,2),
            ('turn_lead','转向提前 / s',10,3,4),
        ]
        for key,title,hi,r_idx,c_idx in specs:
            w=number_input(getattr(self.service.mission,key),0 if key=='turn_lead' else .1,hi)
            w.valueChanged.connect(self._sync_arena_preview)
            self.scene_fields[key]=w
            grid.addWidget(label(title,'muted'),r_idx,c_idx);grid.addWidget(w,r_idx,c_idx+1)
        v.addLayout(grid)
        anchor_bar=QHBoxLayout();anchor_bar.addWidget(label('UWB 基站坐标（地面 Z=0，高度实测填写）','section'));anchor_bar.addStretch()
        anchor_bar.addWidget(button('填充四角',self.fill_corners));anchor_bar.addWidget(button('+ 新增基站',self.add_anchor_row));anchor_bar.addWidget(button('删除选中',self.remove_anchor_row));v.addLayout(anchor_bar)
        self.coords=QTableWidget(4,4);self.coords.setHorizontalHeaderLabels(['ID','X / m','Y / m','Z / m'])
        self.coords.verticalHeader().hide();self.coords.verticalHeader().setDefaultSectionSize(34)
        self.coords.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch);self.coords.setMinimumHeight(135);self.coords.setMaximumHeight(185)
        self.coords.itemChanged.connect(self._sync_arena_preview);v.addWidget(self.coords)
        save_row=QHBoxLayout();self.scale_check=QCheckBox('按比例缩放已有航线 X/Y');self.scale_check.setChecked(True);save_row.addWidget(self.scale_check);save_row.addStretch()
        save_row.addWidget(button('保存场地与坐标',self.apply_scene,'primary'));v.addLayout(save_row);columns.addWidget(box,3)

        # Right column: Guided visual single-vehicle calibration + barometer interface
        box,v=panel();box.setMinimumWidth(330)
        cal_head=QHBoxLayout();cal_head.addWidget(label('单机控制校准','section'));cal_head.addStretch()
        self.cal_badge=label('未校准','status');cal_head.addWidget(self.cal_badge);v.addLayout(cal_head)
        veh_row=QHBoxLayout();self.cal_vehicle=QComboBox();self.cal_vehicle.currentIndexChanged.connect(self.load_calibration);veh_row.addWidget(self.cal_vehicle,1)
        veh_row.addWidget(button('打开摇杆实测',self.open_cal_joystick));v.addLayout(veh_row)
        form=QFormLayout();form.setSpacing(10)
        self.turn_sign=QComboBox();self.turn_sign.addItem('rx 增大时向右转',-1);self.turn_sign.addItem('rx 增大时向左转',1)
        self.turn_sign.currentIndexChanged.connect(self._sync_cal_preview);form.addRow('转向方向',self.turn_sign)
        self.turn_slider=QSlider(Qt.Orientation.Horizontal);self.turn_slider.setRange(50,2000)
        self.turn_gain=number_input(800,50,2000,0);self.turn_gain.setSingleStep(50)
        self.turn_slider.valueChanged.connect(lambda val:self.turn_gain.setValue(val))
        self.turn_gain.valueChanged.connect(lambda val:(self.turn_slider.blockSignals(True),self.turn_slider.setValue(int(round(val))),self.turn_slider.blockSignals(False),self._sync_cal_preview()))
        tr_row=QHBoxLayout();tr_row.addWidget(self.turn_slider,1);tr_row.addWidget(self.turn_gain);form.addRow('转向增益',tr_row)
        self.climb_slider=QSlider(Qt.Orientation.Horizontal);self.climb_slider.setRange(50,3000)
        self.climb_gain=number_input(1000,50,3000,0);self.climb_gain.setSingleStep(50)
        self.climb_slider.valueChanged.connect(lambda val:self.climb_gain.setValue(val))
        self.climb_gain.valueChanged.connect(lambda val:(self.climb_slider.blockSignals(True),self.climb_slider.setValue(int(round(val))),self.climb_slider.blockSignals(False),self._sync_cal_preview()))
        cl_row=QHBoxLayout();cl_row.addWidget(self.climb_slider,1);cl_row.addWidget(self.climb_gain);form.addRow('高度增益',cl_row)
        v.addLayout(form)
        self.cal_preview=CalibrationPreview();v.addWidget(self.cal_preview)
        v.addWidget(label('步骤：1. 点“打开摇杆实测”右推 rx 确认转向方向 → 2. 拖动滑块观察响应幅度 → 3. 实测无误后勾选并保存。','muted',True))
        self.calibrated=QCheckBox('已通过实机方向与响应校准');v.addWidget(self.calibrated)
        v.addWidget(button('保存当前校准',self.save_calibration,'primary'))
        v.addSpacing(14);v.addWidget(label('气压计高度源','section'))
        v.addWidget(label('已默认启用 V54 飞控 32 B 遥测气压高（带 58 B IMU 融合滤波）；如需外部高度源覆盖，可开启本机 UDP 19103。','muted',True))
        baro_row=QHBoxLayout();baro_row.addWidget(button('开启 UDP 19103',lambda:self.act(self.service.height_start)));baro_row.addWidget(button('接口说明',self.height_help));v.addLayout(baro_row)
        # 外部定位：动捕 XYZ 直接回传。标题带动捕系统（公司）名称；标定提示写明物体要贴地。
        v.addSpacing(14);self.external_title=label('外部定位','section');v.addWidget(self.external_title)
        self.position_source=QComboBox();self.position_source.addItem('机载 UWB + 气压计','onboard');self.position_source.addItem('外部 XYZ（动捕回传）','external')
        self.external_vendor=QLineEdit();self.external_vendor.setMaxLength(40)
        self.external_ttl=number_input(.5,.1,5,1);self.external_agree=number_input(1.,0,10,1)
        ext_form=QFormLayout();ext_form.setSpacing(10)
        ext_form.addRow('定位来源',self.position_source);ext_form.addRow('动捕系统名称',self.external_vendor)
        ext_form.addRow('数据有效期 / s',self.external_ttl);ext_form.addRow('起飞前与 UWB 核对上限 / m',self.external_agree);v.addLayout(ext_form)
        v.addWidget(label('核对上限填 0 表示起飞前不与机载 UWB 比对。','muted',True))
        udp_row=QHBoxLayout();self.position_button=button('开启 UDP 19104',lambda:self.act(self.service.position_start))
        self.position_state=label('未开启','muted')
        udp_row.addWidget(self.position_button);udp_row.addWidget(button('接口说明',self.position_help));udp_row.addStretch();udp_row.addWidget(self.position_state);v.addLayout(udp_row)
        self.external_axis=label('','muted',True);v.addWidget(self.external_axis)
        v.addWidget(label('蝴蝶 ↔ 动捕刚体名（桥接程序发来的 name）','section'))
        self.external_name_box=QWidget();self.external_name_rows={};self._external_rows=None;self._ext_zero=None
        self.external_name_layout=QVBoxLayout(self.external_name_box);self.external_name_layout.setContentsMargins(0,0,0,0);self.external_name_layout.setSpacing(6);v.addWidget(self.external_name_box)
        v.addWidget(label('三点标定：把一个被跟踪的物体贴地依次放到场地的三个角，各点一次「读取」','section'))
        self.ext_subject=QComboBox();subject_row=QHBoxLayout();subject_row.addWidget(label('被跟踪的物体','muted'));subject_row.addWidget(self.ext_subject,1);v.addLayout(subject_row)
        self.ext_points={};cal_form=QFormLayout();cal_form.setSpacing(8)
        for key,title in (('p00','场地 (0, 0)'),('px','场地 (宽, 0)'),('py','场地 (0, 深)')):
            row=QHBoxLayout();edit=QLineEdit();edit.setPlaceholderText('x, y, z')
            row.addWidget(edit,1);row.addWidget(button('读取',lambda checked=False,k=key:self.act(self.ext_capture,k)))
            self.ext_points[key]=edit;cal_form.addRow(title,row)
        v.addLayout(cal_form)
        self.ext_dx=number_input(10.,.1,200,2);self.ext_dy=number_input(8.,.1,200,2)
        dist_form=QFormLayout();dist_form.setSpacing(8);dist_form.addRow('实测距离 X / m',self.ext_dx);dist_form.addRow('实测距离 Y / m',self.ext_dy);v.addLayout(dist_form)
        cal_buttons=QHBoxLayout();cal_buttons.addWidget(button('检查标定',self.ext_fit));cal_buttons.addWidget(button('交换 X / Y 两角',self.ext_swap));v.addLayout(cal_buttons)
        self.ext_quality=label('尚未检查','muted',True);v.addWidget(self.ext_quality)
        self.ext_zero_vehicle=QComboBox();zero_row=QHBoxLayout();zero_row.addWidget(self.ext_zero_vehicle,1);zero_row.addWidget(button('读取为地面',self.ext_zero));v.addLayout(zero_row)
        self.ext_zero_label=label('地面零点：0 m','muted',True);v.addWidget(self.ext_zero_label)
        v.addWidget(label('实时回传','section'));self.external_live=label('等待数据','muted',True);v.addWidget(self.external_live)
        v.addWidget(button('保存外部定位设置',self.save_external,'primary'))
        v.addStretch();columns.addWidget(box,2)
        scroll.setWidget(page);layout.addWidget(scroll)

    def _logs_page(self):
        _,layout=self.page();bar=QHBoxLayout();self.log_filter=QComboBox();self.log_filter.addItems(['全部来源','系统','网关','发现','蝴蝶','机队','控制','航线','BU01','USB 发送','USB 接收']);self.log_filter.currentTextChanged.connect(self.rebuild_logs);bar.addWidget(self.log_filter);bar.addStretch();bar.addWidget(button('导出事件日志',self.export_logs));bar.addWidget(button('导出原始数据',self.export_wire));layout.addLayout(bar)
        box,v=panel();self.log_table=table(['时间','级别','来源','消息']);self.log_table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.ResizeToContents);self.log_table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.ResizeToContents);self.log_table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeMode.ResizeToContents);v.addWidget(self.log_table);layout.addWidget(box,1)

    def navigate(self,index):
        self.stack.setCurrentIndex(index);self.nav_group.button(index).setChecked(True);self.page_title.setText(self.TITLES[index][0]);self.subtitle.setText(self.TITLES[index][1]);self.refresh()

    def refresh_ports(self):
        from serial.tools.list_ports import comports
        ports=[p for p in comports() if p.vid is not None]
        signature=tuple((p.device,p.serial_number,p.description) for p in ports)
        if getattr(self,'port_signature',None)==signature:return
        self.port_signature=signature
        for combo,placeholder in ((self.gateway_ports,'选择网关 USB 串口'),(self.usb_ports,'选择 C3 配置串口')):
            current=combo.currentData();combo.blockSignals(True);combo.clear();combo.addItem(placeholder,None)
            for p in ports:combo.addItem(f'{p.device}   {p.description}',p.device)
            index=combo.findData(current) if current else -1
            if index<0 and combo is self.gateway_ports:
                preferred=next((p.device for p in ports if p.serial_number=='5909066111'),None)
                index=combo.findData(preferred) if preferred else -1
            combo.setCurrentIndex(max(0,index));combo.blockSignals(False)
        self.usb_ports.setToolTip('诊断会先查询固件身份，不会自动改参数。')

    def connect_gateway(self):
        if self.service.serial or self.service.connected:self.act(self.service.disconnect)
        else:self.act(self.service.connect,self.gateway_ports.currentData() or '',int(self.gateway_baud.currentText()),False)
        self.refresh()

    def toggle_demo(self):
        was_demo=bool(self.service.sim)
        if self.service.serial or self.service.connected:
            self.act(self.service.disconnect)
            if self.service.connected or self.service.serial:return
        if not was_demo:self.act(self.service.connect,'',921600,True)
        self.refresh_settings();self.refresh()

    def discovery_selection(self):
        mac=selected_key(self.discovery_table);bf=self.service.inventory.butterflies.get(mac)
        if not bf:
            self.discovered_detail.setText('选中设备查看绑定目标与三路帧状态。');return
        now=time.monotonic()
        lines=[
            f'名称：{bf.name or "未命名"}',
            f'MAC：{bf.mac}',
            f'绑定目标：{bf.bound_mac or "待 40 B 状态信标"}',
            '能力：'+('支持无动作发现' if bf.caps&1 else '旧协议，地面配对' if bf.status_packets else '待确认'),
            f'40B 状态：{bf.status_packets} 帧 ({bf.rate_hz("status",now):.1f} Hz)',
            f'32B 遥测：{bf.telemetry_packets} 帧 ({bf.rate_hz("telemetry",now):.1f} Hz)',
            f'58B IMU：{bf.raw_imu_packets} 帧 ({bf.rate_hz("raw_imu",now):.1f} Hz)，丢包 {bf.raw_imu_dropped}',
        ]
        if bf.telemetry:
            t=bf.telemetry
            lines.append(f'姿态：R {t["roll_deg"]:+.1f}° / P {t["pitch_deg"]:+.1f}° / H {t["heading_deg"]:.1f}°')
            lines.append(f'飞控气压高：{t["alt_m"]:.2f} m（UWB 锚点 {t["uwb_anchor_count"] if t["uwb_valid"] else 0}）')
        if bf.raw_imu:
            lines.append(f'传感器：磁力计{"有效" if bf.has_mag else "无/无效"} · 气压计{"可用" if bf.has_baro else "不可用"}')
        reg=next((v for v in self.service.mission.vehicles if v.mac==mac),None)
        if reg:
            rt=self.service.fleet.runtime.get(reg.number)
            if rt and rt.pose:
                lines.append(f'空间坐标：({rt.pose.x:.2f}, {rt.pose.y:.2f}, {rt.pose.z:.2f}) m')
        self.discovered_detail.setText('\n'.join(lines))

    def pair_selected(self):
        mac=selected_key(self.discovery_table)
        if not mac:self.banner.setText('请先在发现列表里选中目标蝴蝶。');return
        self.act(self.service.pair_target,mac)

    def register_selected(self):
        mac=selected_key(self.discovery_table)
        if not mac:self.banner.setText('请先在发现列表里选中蝴蝶；也可在机队页面手动登记 MAC。');return
        self.registration_dialog(mac)

    def registration_dialog(self,mac=''):
        existing=next((v for v in self.service.mission.vehicles if v.mac==mac),None)
        bf=self.service.inventory.butterflies.get(mac)
        dialog=QDialog(self);dialog.setWindowTitle('登记蝴蝶与 UWB 标签');dialog.setMinimumWidth(440);v=QVBoxLayout(dialog);v.setContentsMargins(24,24,24,24);v.setSpacing(16)
        v.addWidget(label('把真实蝴蝶和它搭载的定位标签对应起来。','muted',True));form=QFormLayout()
        address=QLineEdit(mac);address.setPlaceholderText('AA:BB:CC:DD:EE:FF');name=QLineEdit(existing.name if existing else bf.name if bf else '')
        tag=QSpinBox();tag.setRange(0,255);used={x.tag for x in self.service.mission.vehicles};available=next((t for t in self.service.inventory.tags if t not in used),None)
        tag.setValue(existing.tag if existing else available if available is not None else next((n for n in range(1,256) if n not in used),1))
        form.addRow('蝴蝶 MAC',address);form.addRow('显示名称',name);form.addRow('BU01 标签 ID',tag);v.addLayout(form)
        v.addWidget(label('标签 ID 对应 C3 的 AT+ADDR。这里填写蝴蝶飞控 MAC，不是 BU01 标签的 Wi-Fi MAC。','muted',True))
        error=label('','muted',True);v.addWidget(error);buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel);v.addWidget(buttons)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存绑定');buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        def apply():
            try:
                n=self.service.register(address.text().strip(),tag.value(),name.text().strip())
                self.selected_number=n;dialog.accept();self.refresh();self.navigate(1)
            except (ValueError,OSError) as exc:error.setText(str(exc))
        buttons.accepted.connect(apply);buttons.rejected.connect(dialog.reject);dialog.exec()

    def fleet_selection(self):
        key=selected_key(self.fleet_table)
        if key is not None:self.selected_number=key

    def bind_fleet(self):
        if self.selected_number is not None:self.registration_dialog(self.service.fleet.vehicle(self.selected_number).mac)
        else:self.banner.setText('请先选择一只已登记的蝴蝶。')

    def remove_fleet(self):
        if self.selected_number is not None:
            self.act(self.service.remove,self.selected_number);self.selected_number=None;self.refresh()

    def connect_butterfly(self):
        n=self.selected_number
        if n is None:self.banner.setText('请先选择一只蝴蝶。');return
        def connect():
            self.service.require_gateway();r=self.service.fleet.runtime[n]
            if not self.service.fleet.online(n,time.monotonic()):raise ValueError('尚未收到绑定到本网关的状态帧，请回到发现页完成配对。')
            if r.armed_report:raise ValueError('蝴蝶已解锁；请先确认人工接管与地面状态。')
            r.control_active=True;self.service.log('控制心跳已开启，等待该蝴蝶的无线回执。',source='控制')
        self.act(connect)

    def manual(self,command):
        if self.selected_number is not None:self.act(self.service.manual,self.selected_number,command)

    def open_joystick(self,number=None):
        target=self.selected_number if number is None or isinstance(number,bool) else number
        if target is None or target not in self.service.fleet.runtime:
            self.banner.setText('请先选择一只已登记的蝴蝶，再打开摇杆试动窗口。');return
        dialog=JoystickDialog(self.service,target,self)
        dialog.exec()
        self.refresh()

    def open_cal_joystick(self):
        n=self.cal_vehicle.currentData()
        if n is None:
            self.banner.setText('尚无已登记的蝴蝶，请先在“连接与发现”中登记。');return
        self.open_joystick(n)

    def stop_all(self):self.service.stop_all();self.refresh()

    def eventFilter(self,obj,event):
        """空格＝紧急停翅，只在有蝴蝶飞行时生效；焦点在输入框时不拦截。"""
        if (event.type()==QEvent.Type.KeyPress and event.key()==Qt.Key.Key_Space
                and not event.isAutoRepeat()
                and event.modifiers() in (Qt.KeyboardModifier.NoModifier,Qt.KeyboardModifier.KeypadModifier)
                and self._any_in_flight() and not self._typing(obj)):
            self.stop_all();return True
        return super().eventFilter(obj,event)

    def _any_in_flight(self):
        return any(self.service.fleet.in_flight(n) for n in self.service.fleet.runtime)

    @staticmethod
    def _typing(obj=None):
        # focusWidget() is authoritative; fall back to the event receiver for offscreen tests.
        w=QApplication.focusWidget() or obj
        if isinstance(w,(QLineEdit,QPlainTextEdit,QTextEdit,QAbstractSpinBox)):return True
        return bool(isinstance(w,QComboBox) and w.isEditable())

    def route_for_selected(self):
        if self.selected_number is not None:
            self.navigate(4);index=self.route_vehicle.findData(self.selected_number)
            if index>=0:self.route_vehicle.setCurrentIndex(index)

    def usb_connect(self):
        if self.service.device:self.service.usb_disconnect()
        else:self.act(self.service.usb_connect,self.usb_ports.currentData() or '')

    def fill_gateway_peer(self):
        if self.service.gateway_mac:self.usb_fields['PEER'].setText(self.service.gateway_mac)
        else:self.banner.setText('网关尚未连接，无法取得它的 MAC。')

    def usb_apply(self):
        values={}
        for key,w in self.usb_fields.items():
            values[key]=w.currentText() if isinstance(w,QComboBox) else w.text().strip() if isinstance(w,QLineEdit) else int(w.isChecked()) if isinstance(w,QCheckBox) else w.value()
        self.act(self.service.usb_apply,values)

    def route_selection(self):
        self.map.number=self.route_vehicle.currentData();self.refresh_waypoints();self.map.update()

    def refresh_waypoints(self):
        v=self.map.vehicle();rows=[]
        if v:
            count=len(v.route)
            # 最后一个点是降落点；它的高度是开始下降的高度。
            rows=[(i,[str(i+1) if i<count-1 else f'{i+1} 降落点' if count>1 else '降落点',f'{p.x:.2f}',f'{p.y:.2f}',f'{p.z:.2f}']) for i,p in enumerate(v.route)]
        fill_table(self.waypoint_table,rows)

    def route_changed(self):self.act(self.service.persist);self.refresh_waypoints()

    def edit_waypoint(self,index=None):
        v=self.map.vehicle()
        if type(index) is not int:index=selected_key(self.waypoint_table)
        if not v or index is None or index>=len(v.route) or not self.map.editable():return
        landing=index==len(v.route)-1
        wp=v.route[index];dialog=QDialog(self);dialog.setWindowTitle('编辑降落点' if landing else '编辑航点');layout=QVBoxLayout(dialog);form=QFormLayout()
        fields=[number_input(x,-200,200) for x in (wp.x,wp.y,wp.z)]
        for text,w in zip(('X / m','Y / m','下降前高度 / m' if landing else 'Z / m'),fields):form.addRow(text,w)
        layout.addLayout(form)
        if landing:layout.addWidget(label('这是航线的最后一个点：蝴蝶飞到这里后原地下降，贴地即停止扑翼。','muted',True))
        err=label('','muted',True);layout.addWidget(err);buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel);layout.addWidget(buttons)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存航点');buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        def apply():
            xyz=[w.value() for w in fields]
            if not self.service.mission.contains(*xyz):err.setText('航点超出当前边界');return
            wp.x,wp.y,wp.z=xyz;self.route_changed();dialog.accept();self.map.update()
        buttons.accepted.connect(apply);buttons.rejected.connect(dialog.reject);dialog.exec()

    def delete_waypoint(self):
        v=self.map.vehicle();i=selected_key(self.waypoint_table)
        if v and i is not None and self.map.editable():v.route.pop(i);self.route_changed();self.map.update()

    def clear_route(self):
        if self.map.vehicle() and self.map.editable():self.map.vehicle().route.clear();self.route_changed();self.map.update()

    def pause_current(self):
        # 只退出所选蝴蝶的自动飞行（起飞中 / 航线 / 降落），摇杆回中交给人工；不动其他蝴蝶。
        n=self.route_vehicle.currentData()
        if n is not None:self.service.pause_routes([n]);self.refresh()

    def open_fullscreen(self):
        if self.fullscreen is not None:
            self.fullscreen.raise_();self.fullscreen.activateWindow();return
        number=self._stick_target()
        if number is None:number=self.map.number if self.map.number is not None else self.route_vehicle.currentData()
        self.fullscreen=PositioningFullscreen(self.service,number,self)
        self.fullscreen.finished.connect(lambda _=0:self._fullscreen_closed())
        self.fullscreen.showFullScreen()

    def _fullscreen_closed(self):
        self.fullscreen=None

    def _stick_target(self):
        """The butterfly whose commands the read-only sticks mirror.

        Prefer the currently selected butterfly while it is auto-flying; otherwise follow whichever
        butterfly is auto-flying. This keeps the sticks alive during flight even if another butterfly
        is selected in the route planner.
        """
        s=self.service;selected=self.route_vehicle.currentData()
        def auto(n):
            r=s.fleet.runtime.get(n) if n is not None else None
            return bool(r and (r.launching or r.running or r.landing))
        if auto(selected):return selected
        for v in s.mission.vehicles:
            if auto(v.number):return v.number
        return selected

    def refresh_ai_sticks(self,now=None):
        """Mirror every planned/flying butterfly's live rx/ry in the signal-bar list."""
        if not hasattr(self,'ai_sticks'):return
        s=self.service;now=time.monotonic() if now is None else now
        entries=signal_entries(s,now);self.ai_sticks.sync(entries)
        n=self._stick_target()
        r=s.fleet.runtime.get(n) if n is not None else None
        if r is None:
            self.autopilot_state.setText('未启动');self.autopilot_state.setStyleSheet('')
            self.stick_hint.setText(f'{len(entries)} 只蝴蝶有航线或已解锁；每只两行：转向 rx、升降 ry。')
            return
        dx,dy=r.stick.rx-STICK_CENTER,r.stick.ry-STICK_CENTER
        turn='向右修正' if dx>STICK_DEADZONE else '向左修正' if dx<-STICK_DEADZONE else '方向保持'
        climb='爬升' if dy>STICK_DEADZONE else '下降' if dy<-STICK_DEADZONE else '高度保持'
        auto=r.launching or r.running or r.landing;v=s.fleet.vehicle(n)
        auto_count=sum(1 for item in s.mission.vehicles
                       if (rr:=s.fleet.runtime.get(item.number)) and (rr.launching or rr.running or rr.landing))
        if auto:
            self.autopilot_state.setText(f'AI 自动驾驶 · {auto_count} 只');self.autopilot_state.setStyleSheet('color:#285CE6;')
            self.stick_hint.setText(f'{v.name}：{turn} · {climb}（rx {r.stick.rx} / ry {r.stick.ry}）；上方列出全部 {len(entries)} 只。')
        elif r.stick.armed:
            self.autopilot_state.setText('已解锁');self.autopilot_state.setStyleSheet('')
            self.stick_hint.setText(f'{v.name}：rx 直通 {turn} · {climb}（rx {r.stick.rx} / ry {r.stick.ry}）；上方共 {len(entries)} 只。')
        else:
            self.autopilot_state.setText('未启动');self.autopilot_state.setStyleSheet('')
            self.stick_hint.setText(f'{len(entries)} 只蝴蝶有航线或已解锁；每只两行：转向 rx、升降 ry。')

    def refresh_settings(self):
        m=self.service.mission
        for key,w in self.scene_fields.items():
            w.blockSignals(True);w.setValue(getattr(m,key));w.blockSignals(False)
        self._syncing_coords=True
        self.coords.setRowCount(len(m.anchors))
        for i,(aid,xyz) in enumerate(m.anchors.items()):
            for j,value in enumerate((aid,*xyz)):self.coords.setItem(i,j,QTableWidgetItem(f'{value:g}'))
        self._syncing_coords=False
        self._sync_arena_preview()
        self._sync_cal_preview()
        self._load_external_settings()

    def _read_anchor_rows(self):
        anchors=[]
        for i in range(self.coords.rowCount()):
            try:
                vals=[self.coords.item(i,j).text().strip() if self.coords.item(i,j) else '' for j in range(4)]
                if not all(vals):continue
                anchors.append((i,int(vals[0]),float(vals[1]),float(vals[2]),float(vals[3])))
            except ValueError:
                continue
        return anchors

    def _sync_arena_preview(self,*_):
        if self._syncing_coords or not hasattr(self,'arena_preview'):return
        self.arena_preview.set_scene(
            self.scene_fields['width'].value(),self.scene_fields['depth'].value(),
            self.scene_fields['ceiling'].value(),self.scene_fields['margin'].value(),
            self.scene_fields['arrival_radius'].value(),self.scene_fields['min_separation'].value(),
            self._read_anchor_rows(),
        )

    def _on_anchor_dragged(self,row,x,y):
        if 0<=row<self.coords.rowCount():
            self._syncing_coords=True
            self.coords.setItem(row,1,QTableWidgetItem(f'{x:g}'))
            self.coords.setItem(row,2,QTableWidgetItem(f'{y:g}'))
            self._syncing_coords=False
            self._sync_arena_preview()

    def add_anchor_row(self):
        existing={a[1] for a in self._read_anchor_rows()}
        next_id=next((i for i in range(45) if i not in existing),0)
        row=self.coords.rowCount();self._syncing_coords=True
        self.coords.insertRow(row)
        cx=round(self.scene_fields['width'].value()/2,1);cy=round(self.scene_fields['depth'].value()/2,1)
        for j,val in enumerate((next_id,cx,cy,1.6)):self.coords.setItem(row,j,QTableWidgetItem(f'{val:g}'))
        self._syncing_coords=False;self._sync_arena_preview()

    def remove_anchor_row(self):
        row=self.coords.currentRow()
        if row<0:row=self.coords.rowCount()-1
        if self.coords.rowCount()<=3:self.banner.setText('至少需要保留 3 个不共线基站。');return
        if row>=0:
            self._syncing_coords=True;self.coords.removeRow(row);self._syncing_coords=False;self._sync_arena_preview()

    def fill_corners(self):
        w=self.scene_fields['width'].value();d=self.scene_fields['depth'].value();self._syncing_coords=True
        self.coords.setRowCount(4)
        for i,(x,y) in enumerate(((0,0),(w,0),(w,d),(0,d))):
            for j,value in enumerate((i,x,y,1.6)):self.coords.setItem(i,j,QTableWidgetItem(str(value)))
        self._syncing_coords=False;self._sync_arena_preview()

    def apply_scene(self):
        def apply():
            if self.service.connected or self.service.serial:raise ValueError('请先断开网关，再修改场地坐标。')
            import copy
            old=self.service.mission;m=copy.deepcopy(old)
            for key,w in self.scene_fields.items():setattr(m,key,w.value())
            m.anchors={}
            for i in range(self.coords.rowCount()):
                items=[self.coords.item(i,j).text() if self.coords.item(i,j) else '' for j in range(4)];aid=int(items[0])
                if aid in m.anchors:raise ValueError('基站 ID 重复')
                m.anchors[aid]=tuple(float(x) for x in items[1:])
            if self.scale_check.isChecked():
                for v in m.vehicles:
                    for p in v.route:
                        p.x=max(m.margin,min(m.width-m.margin,p.x*m.width/old.width));p.y=max(m.margin,min(m.depth-m.margin,p.y*m.depth/old.depth))
            m.validate();self.service.mission=m;self.service.fleet.mission=m;self.service.persist();self.map.fit();self._sync_arena_preview();self.service.log('场地与基站坐标已保存。',source='系统')
        self.act(apply)

    def _sync_cal_preview(self,*_):
        if hasattr(self,'cal_preview'):
            self.cal_preview.set_params(self.turn_sign.currentData() or -1,self.turn_gain.value(),self.climb_gain.value())

    def load_calibration(self):
        n=self.cal_vehicle.currentData()
        if n is None:
            self.cal_badge.setText('无设备');self._sync_cal_preview();return
        v=self.service.fleet.vehicle(n);self.turn_sign.setCurrentIndex(self.turn_sign.findData(v.turn_sign));self.turn_gain.setValue(v.turn_gain);self.climb_gain.setValue(v.climb_gain);self.calibrated.setChecked(v.calibrated)
        self.cal_badge.setText('已校准' if v.calibrated else '未校准')
        self._sync_cal_preview()

    def save_calibration(self):
        n=self.cal_vehicle.currentData()
        if n is None:return
        def apply():
            if self.service.owned_armed():raise ValueError('请先停止控制再修改校准：点该蝴蝶的“停止扑翼”，保存校准后再重新解锁')
            v=self.service.fleet.vehicle(n);v.turn_sign=self.turn_sign.currentData();v.turn_gain=self.turn_gain.value();v.climb_gain=self.climb_gain.value();v.calibrated=self.calibrated.isChecked();self.service.persist()
            self.cal_badge.setText('已校准' if v.calibrated else '未校准');self.service.log('单机校准参数已保存。',source='系统')
        self.act(apply)

    def height_help(self):
        QMessageBox.information(self,'气压计高度接口','已原生支持 V54 飞控 32 B 遥测帧中的 alt_cm（上电地面零点，自动低通滤波）及 58 B 原始 IMU 帧的 alt_rel_cm / alt_abs_cm。\n\n如需外部高度源覆盖，仍可通过 UDP 127.0.0.1:19103 或 ESP-NOW 发送 JSON：\ntype=height, tag, z_m, timestamp（PC Unix 秒）, valid=true, source=barometer, frame=room, unit=m, demo=false。')

    # ---- 外部定位（动捕 XYZ 直接回传） ----
    def position_help(self):
        QMessageBox.information(self,'外部定位接口','先运行桥接程序（python vicon_bridge.py），它把动捕刚体的原始坐标发到本机 UDP 127.0.0.1:19104，一条报文一个刚体：\ntype=position, name（刚体名）, frame=vicon, unit=mm, x, y, z, timestamp（电脑 Unix 秒）, valid=true, demo=false。\n\n在上方的“外部定位”区：开启 UDP、填每只蝴蝶对应的刚体名、做三点标定和地面归零，再把定位来源改为“外部 XYZ”并保存。\n外部数据过期、无效或超出场地时，航线会退出并提示接管，不会退回 UWB。')

    def _load_external_settings(self):
        m=self.service.mission;c=m.external_calib
        self.position_source.setCurrentIndex(self.position_source.findData(m.position_source))
        self.external_vendor.setText(m.external_vendor);self.external_ttl.setValue(m.external_ttl);self.external_agree.setValue(m.external_agree)
        for key,edit in self.ext_points.items():
            edit.setText(', '.join(f'{v:g}' for v in c[key]) if c else '')
        if c:self.ext_dx.setValue(c['dx']);self.ext_dy.setValue(c['dy'])
        self._ext_zero=self._ext_zero_corners=None
        self.ext_zero_label.setText(f"地面零点：{c.get('zero',0.):g} m" if c else '地面零点：0 m')
        self.ext_quality.setText('尚未检查')
        self._sync_external_rows()

    def _sync_external_rows(self):
        """One rigid-body-name field per butterfly; rebuilt only when the fleet or its names change elsewhere."""
        vehicles=[(v.number,v.name,v.external_name) for v in self.service.mission.vehicles]
        if vehicles==self._external_rows:return
        self._external_rows=vehicles
        while self.external_name_layout.count():
            item=self.external_name_layout.takeAt(0)
            if item.widget():item.widget().deleteLater()
        self.external_name_rows={}
        for number,name,external in vehicles:
            row=QHBoxLayout();edit=QLineEdit();edit.setMaxLength(40);edit.setText(external);edit.setPlaceholderText(f'{name} 对应的刚体名')
            row.addWidget(label(f'{name}   #{number}','muted'));row.addWidget(edit,1)
            line=QWidget();line.setLayout(row);self.external_name_layout.addWidget(line);self.external_name_rows[number]=edit
        self.external_name_box.setVisible(bool(vehicles))
        current=self.ext_zero_vehicle.currentData();self.ext_zero_vehicle.blockSignals(True);self.ext_zero_vehicle.clear()
        for number,name,_ in vehicles:self.ext_zero_vehicle.addItem(f'{name}   #{number}',number)
        self.ext_zero_vehicle.setCurrentIndex(max(0,self.ext_zero_vehicle.findData(current)) if vehicles else -1)
        self.ext_zero_vehicle.blockSignals(False)

    def _refresh_external(self,now):
        s,f,m=self.service,self.service.fleet,self.service.mission
        self.external_title.setText(f'外部定位 · {m.external_vendor}')
        link=s.position_link
        self.position_state.setText(f'已监听 127.0.0.1:{link.port}' if link and link.is_alive() else '未开启')
        self._sync_external_rows()
        seen=[name for name,(_,stamp) in f.external_seen.items() if now-stamp<=5]
        if [(self.ext_subject.itemText(i),self.ext_subject.itemData(i)) for i in range(self.ext_subject.count())]!=[(n,n) for n in seen]:
            current=self.ext_subject.currentText();self.ext_subject.blockSignals(True);self.ext_subject.clear()
            for name in seen:self.ext_subject.addItem(name,name)
            self.ext_subject.setCurrentIndex(max(0,self.ext_subject.findText(current)) if seen else -1);self.ext_subject.blockSignals(False)
        self.external_axis.setText(f'动捕服务器坐标轴：{f.external_axis}' if f.external_axis else '')
        if m.external_position:
            self.position_badge.setText(f'定位：{m.external_vendor} 动捕 · {f.external_status(now)}');self.position_badge.show()
        else:self.position_badge.hide()
        lines=[]
        for v in m.vehicles:
            r=f.runtime[v.number];sample,accepted=r.external,r.external_ok;name=v.external_name or '未填刚体名'
            if f.external_pose_fresh(v.number,now) and accepted and accepted['field'] is not None:
                x,y,z=accepted['field'];text=f'{v.name}（{name}）  X {x:.2f}  Y {y:.2f}  Z {z:.2f} m   {now-accepted["stamp"]:.2f} s 前'
                if sample is not accepted:text+='   最新一帧已剔除，沿用上一个位置'
            elif sample:
                state='外部定位数据过期' if now-sample['stamp']>m.external_ttl else sample['reason'] or '等待外部定位数据'
                text=f'{v.name}（{name}）  {state}'
            else:text=f'{v.name}（{name}）  等待外部定位数据'
            if r.external_dropped:text+=f'   已剔除跳变 {r.external_dropped} 帧'
            lines.append(text)
        self.external_live.setText('\n'.join(lines) if lines else '尚无已登记的蝴蝶。')

    def ext_capture(self,point):
        """Fill one corner field with the latest raw reading of the tracked object chosen in the combo."""
        name=self.ext_subject.currentText()
        seen=self.service.fleet.external_seen.get(name)
        if not seen:raise ValueError('还没有读到这个物体，请确认桥接程序在运行并选中了正确的名字')
        self.ext_points[point].setText(', '.join(f'{v:g}' for v in seen[0]))

    def ext_points_values(self):
        """The corner fields as {corner: [x, y, z]}; empty fields are left out."""
        points={}
        for key,edit in self.ext_points.items():
            parts=[p for p in edit.text().replace('，',',').split(',') if p.strip()]
            if not parts:continue
            if len(parts)!=3:raise ValueError(f'读数应为 x, y, z 三个数：{edit.text()}')
            try:points[key]=[float(p) for p in parts]
            except ValueError:raise ValueError(f'读数里有不是数字的内容：{edit.text()}')
        return points

    def ext_fit(self):
        """Check the three corner readings and show how far they are from a perfect right angle and 1000 mm/m."""
        def apply():
            points=self.ext_points_values()
            if len(points)!=3:raise ValueError('请先读取三个角的坐标')
            fit=fit_calibration({**points,'dx':self.ext_dx.value(),'dy':self.ext_dy.value()})
            self.ext_quality.setText(f"直角偏差 {fit['angle_error_deg']:.2f}°   比例偏差 {fit['scale_error']*100:.2f}%。请抬高物体确认 Z 增大；变小则点“交换 X / Y 两角”。")
        self.act(apply)

    def ext_swap(self):
        """Corners read the wrong way round give a Z axis pointing down: swap the X and Y corners to fix it."""
        a,b=self.ext_points['px'].text(),self.ext_points['py'].text()
        self.ext_points['px'].setText(b);self.ext_points['py'].setText(a)
        dx,dy=self.ext_dx.value(),self.ext_dy.value()
        self.ext_dx.setValue(dy);self.ext_dy.setValue(dx);self.ext_fit()

    def ext_zero(self):
        """Remember where a butterfly parked on the floor reads, so the floor becomes field Z = 0.

        The height is taken before any ground zero is applied (straight from the raw reading), so reading the
        floor a second time gives the same value instead of undoing the first reading. Only a sample the jump
        gate accepted may be used.
        """
        def apply():
            n=self.ext_zero_vehicle.currentData()
            if n is None:raise ValueError('尚无已登记的蝴蝶')
            f=self.service.fleet
            if not f.external_pose_fresh(n,time.monotonic()) or not f.runtime[n].external_ok:
                raise ValueError('这只蝴蝶还没有有效的外部位置：先填刚体名，并确认动捕正在跟踪它')
            points=self.ext_points_values()
            if len(points)==3:calib={**points,'dx':self.ext_dx.value(),'dy':self.ext_dy.value()}
            elif self.service.mission.external_calib:calib=self.service.mission.external_calib
            else:raise ValueError('请先完成三点标定，再读取地面')
            z=to_field({**calib,'zero':0.},f.runtime[n].external_ok['raw'])[2]
            self._ext_zero=z;self._ext_zero_corners=(sorted(points.items()),calib['dx'],calib['dy'])
            self.ext_zero_label.setText(f'地面零点 {z:.3f} m（保存后生效）')
        self.act(apply)

    def save_external(self):
        def apply():
            if self.service.connected or self.service.serial:raise ValueError('请先断开网关，再修改外部定位设置。')
            import copy
            old=self.service.mission;m=copy.deepcopy(old)
            m.position_source=self.position_source.currentData() or 'onboard'
            m.external_vendor=self.external_vendor.text().strip();m.external_ttl=self.external_ttl.value();m.external_agree=self.external_agree.value()
            for v in m.vehicles:
                edit=self.external_name_rows.get(v.number)
                if edit is not None:v.external_name=edit.text().strip()
            points=self.ext_points_values()
            if len(points)==3:
                before=old.external_calib
                same=bool(before) and all([float(x) for x in before.get(k,[])]==points[k] for k in points) \
                    and before.get('dx')==self.ext_dx.value() and before.get('dy')==self.ext_dy.value()
                # The ground zero only means something for the corners it was read with: new corners start from 0.
                read_for=self._ext_zero_corners
                pending=self._ext_zero if self._ext_zero is not None and read_for==(sorted(points.items()),self.ext_dx.value(),self.ext_dy.value()) else None
                zero=pending if pending is not None else float(before.get('zero',0.)) if same else 0.
                m.external_calib={**points,'dx':self.ext_dx.value(),'dy':self.ext_dy.value(),'zero':zero}
                fit_calibration(m.external_calib)
            elif points:raise ValueError('三个角的读数要全部填写或全部清空')
            else:m.external_calib={}
            m.validate();self.service.mission=m;self.service.fleet.mission=m;self.service.persist()
            self._load_external_settings()
            self.service.log('外部定位设置已保存。',source='外部定位')
        self.act(apply)

    def save(self):
        path,_=QFileDialog.getSaveFileName(self,'保存航线任务',str(HERE/'mission.json'),'任务 JSON (*.json)')
        if path:self.act(save_mission,path,self.service.mission)

    def open(self):
        if self.service.connected or self.service.serial:self.banner.setText('请先断开连接再打开其他任务。');return
        path,_=QFileDialog.getOpenFileName(self,'打开航线任务',str(HERE),'任务 JSON (*.json)')
        if not path:return
        def apply():
            from flight import Fleet
            m=one_way_routes(load_mission(path));self.service.mission=m;self.service.fleet=Fleet(m);self.service.persist();self.selected_number=None;self.refresh_settings();self.refresh();self.map.fit()
        self.act(apply)

    def rebuild_logs(self):
        current=self.log_filter.currentText();rows=[]
        for e in self.service.logs:
            if current=='全部来源' or e['source']==current:
                rows.append((e['seq'],[time.strftime('%H:%M:%S',time.localtime(e['time'])),{'info':'信息','warning':'注意','error':'错误'}.get(e['level'],e['level']),e['source'],e['text']]))
        fill_table(self.log_table,rows)

    def export_logs(self):
        path,_=QFileDialog.getSaveFileName(self,'导出事件日志',str(HERE/'events.jsonl'),'JSON Lines (*.jsonl)')
        if path:Path(path).write_text('\n'.join(json.dumps(e,ensure_ascii=False) for e in self.service.logs),encoding='utf-8')

    def export_wire(self):
        path,_=QFileDialog.getSaveFileName(self,'导出接收原始数据',str(HERE/'received.jsonl'),'JSON Lines (*.jsonl)')
        if path:Path(path).write_text('\n'.join(json.dumps(e,ensure_ascii=False) for e in self.service.wire),encoding='utf-8')

    def pulse(self):
        try:self.service.tick()
        except Exception as exc:self.service.log(f'运行异常：{exc}','error');traceback.print_exc()
        self.refresh_ai_sticks()

    def refresh(self):
        s=self.service;now=time.monotonic();ready=s.fleet.link_ready and s.connected
        self.connect_button.setText('断开网关' if s.serial or s.connected else '连接网关')
        self.top_status.setText(('仿真已连接' if s.sim else f'{s.port} 已连接' if ready else '等待网关握手' if s.serial else '网关未连接'))
        self.source_badge.setText('仿真 / 合成数据' if s.sim else '实机 / 已连接' if ready else '实机 / 未连接');self.mode_label.setText('合成传感器仿真' if s.sim else '实机模式')
        self.demo_button.setText('退出示例仿真' if s.sim else '打开示例仿真')
        # 任务里的高度开关才是准的（切换失败、进出仿真时界面都要跟着走），回写时不再触发一次切换。
        if self.use_height.isChecked()!=s.mission.use_height:
            self.use_height.blockSignals(True);self.use_height.setChecked(s.mission.use_height);self.use_height.blockSignals(False)
        if self.route_mode.currentData()!=s.mission.route_mode:
            self.route_mode.blockSignals(True);self.route_mode.setCurrentIndex(self.route_mode.findData(s.mission.route_mode));self.route_mode.blockSignals(False)
        self.gateway_detail.setText(f'{s.gateway_mac}   信道 {s.channel}   收包 {s.inventory.gateway_stats.get("RX",s.inventory.radio_count)} / 丢包 {s.inventory.gateway_stats.get("DROP",0)}' if s.gateway_mac else '未检测到协议握手')
        self.scan_button.setEnabled(ready);self.pair_button.setEnabled(ready);self.pair_selected_button.setEnabled(ready)
        active=max(0,int(s.discovery_until-now))
        self.scan_state.setText(f'{"配对" if s.pair_until>now else "发现"}窗口剩余 {active} 秒，请现在给蝴蝶上电。' if active else '发现列表包含所有已接收到状态/遥测帧的蝴蝶，包括未登记设备。')
        has_ports=bool(self.port_signature)
        self.gateway_hint.setText('已连接。若只看到蝴蝶 Wi-Fi 热点，请在发现窗口内重启蝴蝶，进入 ESP-NOW 遥控模式。' if ready else '未检测到上次的 CH343 网关。请检查 USB 数据线；若通过 USB 转串口连接 J3，手动选择对应端口，以协议握手为准。' if not any('CH343' in x[2] for x in self.port_signature) else '选择 AI BOX1 串口并连接；看到网关 MAC 后才能发现蝴蝶。')
        rows=[]
        for mac,b in sorted(s.inventory.butterflies.items()):
            age=now-b.stamp
            pair_text=(b.pairing(s.gateway_mac) if now-b.status_stamp<=5 else '状态信标过期') if b.status_packets else ('待状态信标' if age<=5 else '状态已过期')
            batt_text=f'{b.battery:.2f} V' if b.battery>0 else '未知'
            rows.append((mac,[b.name or '未命名蝴蝶',mac,pair_text,batt_text,f'{b.rssi} dBm',f'{age:.1f} s']))
        fill_table(self.discovery_table,rows);self.discovery_empty.setVisible(not rows);self.discovery_selection()
        fleet_rows=[]
        pose_ttl=s.mission.pose_table_ttl
        for v in s.mission.vehicles:
            r=s.fleet.runtime[v.number];on=s.fleet.online(v.number,now)
            control='可控制' if on and r.control_active and now-r.delivery_stamp<2 else '仿真可用' if s.sim and on else '待连接控制' if on else '未配对 / 离线'
            batt_text=f'{r.battery:.2f} V' if (on or now-r.telemetry_stamp<=5) and r.battery>0 else '—'
            if r.pose:
                # 高度关闭时坐标里的 Z 只是假定值，不当成测量结果显示。
                z_text='—' if s.mission.flat else f'{r.pose.z:.2f}'
                coord_text=f'({r.pose.x:.2f}, {r.pose.y:.2f}, {z_text})'+('' if now-r.pose.stamp<=pose_ttl else ' 过期')
            elif s.mission.flat:
                coord_text='等待定位'
            elif r.height and now-r.height[1]<=s.mission.height_ttl:
                coord_text=f'—, —, {r.height[0]:.2f}'
            else:
                coord_text='等待定位'
            fleet_rows.append((v.number,[v.name,f'T{v.tag}',coord_text,control,r.state if on else '无新鲜状态',batt_text,v.mac]))
        fill_table(self.fleet_table,fleet_rows,{v.number:v.color for v in s.mission.vehicles});self.fleet_empty.setVisible(not fleet_rows)
        if self.selected_number not in s.fleet.runtime:self.selected_number=s.mission.vehicles[0].number if s.mission.vehicles else None
        n=self.selected_number
        if n is not None:
            v=s.fleet.vehicle(n);r=s.fleet.runtime[n]
            self.fleet_dot.setStyleSheet(f'color:{v.color}; font-size:16px;')
            detail=[
                f'{v.name}  ({v.mac})',
                f'定位标签：T{v.tag}   下行失败：{r.delivery_fails}',
                f'状态：{"已解锁" if r.armed_report else "未解锁"} · {"飞行中" if r.flying else "地面/未飞行"}',
            ]
            if r.pose:
                p=r.pose;age=max(0.,now-p.stamp)
                detail.append(f'空间坐标：X {p.x:.2f}  Y {p.y:.2f}  Z {p.z:.2f} m')
                detail.append(f'速度：({p.vx:+.2f}, {p.vy:+.2f}, {p.vz:+.2f}) m/s')
                rej=f'  剔除飞点 {r.fusion.outliers_rejected}' if r.fusion.outliers_rejected else ''
                detail.append(f'融合定位：{p.mode}  RMS {p.rms:.3f}m  ({age:.1f}s){rej}')
                if r.reason:
                    detail.append(f'提示：{r.reason}')
            else:
                detail.append(f'空间坐标：等待定位（{r.reason or "等待 UWB 与气压计"}）')
            if r.roll_deg is not None:
                mag_hint='' if r.has_mag is not False else '（无磁力计）'
                detail.append(f'姿态：R {r.roll_deg:+.1f}°  P {r.pitch_deg:+.1f}°  H {r.heading_deg:.1f}°{mag_hint}')
                uwb_info=f'T{r.uwb_tag_report} / {r.uwb_anchor_count}锚点 #{r.uwb_seq}' if r.uwb_valid else '独立 BU01'
                detail.append(f'UWB 通道：{uwb_info}')
            alt_parts=[]
            if r.alt_baro_m is not None: alt_parts.append(f'飞控 {r.alt_baro_m:.2f}m')
            if r.alt_rel_m is not None: alt_parts.append(f'解锁相对 {r.alt_rel_m:+.2f}m')
            if r.alt_abs_m is not None: alt_parts.append(f'海拔 {r.alt_abs_m:.1f}m')
            if alt_parts:
                detail.append('气压高：'+' · '.join(alt_parts))
            if r.raw_imu_packets:
                temp_str=f'{r.imu_temp_c:.1f}°C' if r.imu_temp_c is not None else '—'
                mount_str=f'{r.mount_deg:.0f}°' if r.mount_deg is not None else '—'
                detail.append(f'58B IMU：{r.raw_imu_packets}帧(丢{r.raw_imu_dropped})  温度 {temp_str}  安装角 {mount_str}')
            self.fleet_detail.setText('\n'.join(detail))
        else:
            self.fleet_detail.setText('尚无已登记的蝴蝶。先从发现列表添加设备。')
            self.fleet_dot.setStyleSheet('color:#C9D1DE; font-size:16px;')
        can_control=ready and n is not None and s.fleet.online(n,now)
        for b in self.manual_buttons:b.setEnabled(can_control)
        anchor_rows=[]
        for aid in sorted(set(s.mission.anchors)|set(s.inventory.anchors)):
            a=s.inventory.anchors.get(aid,AnchorEvidence(aid));xyz=s.mission.anchors.get(aid)
            anchor_rows.append((aid,[f'A{aid}',', '.join(f'{x:g}' for x in xyz) if xyz else '未配置坐标',a.health(now,s.mission.range_ttl),f'{now-a.stamp:.1f} s' if a.packets else '—',', '.join(f'T{x}' for x in sorted(a.tags)) or '—',a.packets]))
        fill_table(self.anchor_table,anchor_rows)
        fill_table(self.tag_table,[(tag,[f'T{tag}',', '.join(f'A{x}' for x in sorted(t['anchors'])),f'{now-t["stamp"]:.1f} s',next((v.name for v in s.mission.vehicles if v.tag==tag),'未绑定'),t['packets']]) for tag,t in sorted(s.inventory.tags.items())])
        if self.stack.currentIndex()==2 and self.anchor_tabs.currentIndex()==1:self.uwb_view.refresh(now)
        if self.stack.currentIndex()==3:self.distance_view.refresh(now)
        self.usb_connect_button.setText('断开配置口' if s.device else '连接配置口')
        cfg,st=s.device_config,s.device_status
        self.usb_summary.setText(f'{s.device_port} · {s.device_version}\n角色 {cfg.get("ROLE","—")}   地址 {cfg.get("ADDR","—")}\nWi-Fi MAC {s.device_mac or "—"}\n'+('正在执行命令…' if s.device_busy else s.device_error or '查询完成') if s.device else '未连接 BU01 配置口。')
        checks=[f'芯片 ID：{s.device_id.get("chip","待查询")}',f'SPI：{"SPI 正常" if s.device_id.get("ok") else "SPI 异常" if s.device_id else "待查询"}',f'初始化：{st.get("INIT","—")}   运行：{st.get("RUN","—")}',f'成功测距：{st.get("GOOD","—")}   失败：{st.get("FAILED","—")}',f'总线错误：{st.get("IO_ERRORS","—")}',f'最近错误：{st.get("LAST_ERROR","—")}']
        if s.device_status:checks.append(f'以上为 {max(0,now-s.last_device_status):.1f} 秒前的 USB 查询结果')
        self.usb_checks.setText('\n'.join(checks));self.apply_usb_button.setEnabled(s.device_confirmed and not s.device_busy and not s.sim)
        self.usb_parameter_widget.setVisible(s.device_confirmed);self.usb_parameter_hint.setVisible(not s.device_confirmed)
        self.usb_parameter_widget.setEnabled(not s.device_busy and not s.sim)
        self.usb_connect_button.setEnabled(not s.sim);self.usb_start.setEnabled(s.device_confirmed and not s.device_busy and not s.sim);self.usb_stop.setEnabled(s.device_confirmed and not s.device_busy and not s.sim)
        signature=(s.device_snapshot_revision,tuple(sorted(cfg.items())))
        if cfg and signature!=self.device_snapshot:
            self.device_snapshot=signature
            for key,w in self.usb_fields.items():
                if key not in cfg:continue
                value=cfg[key]
                if isinstance(w,QComboBox):w.setCurrentText(value)
                elif isinstance(w,QLineEdit):w.setText(value)
                elif isinstance(w,QCheckBox):w.setChecked(value=='1')
                else:
                    try:w.setValue(int(value))
                    except ValueError:pass
            self.usb_fields['SWARM'].setEnabled('SWARM' in cfg);self.usb_fields['TAGS'].setEnabled('TAGS' in cfg)
        vehicles=[(v.number,v.name) for v in s.mission.vehicles]
        for combo in (self.route_vehicle,self.cal_vehicle):
            data=[(combo.itemData(i),combo.itemText(i)) for i in range(combo.count())]
            if data!=vehicles:
                current=combo.currentData();combo.blockSignals(True);combo.clear()
                for number,name in vehicles:combo.addItem(name,number)
                index=combo.findData(current);combo.setCurrentIndex(max(0,index) if vehicles else -1);combo.blockSignals(False)
                if combo is self.route_vehicle:self.route_selection()
                else:self.load_calibration()
        self.refresh_launch(now)
        self.refresh_ai_sticks(now)
        self._refresh_external(now)
        self.map.update()
        route_v=self.map.vehicle()
        if route_v:
            r=s.fleet.runtime[route_v.number];count=len(route_v.route);fresh=r.pose and now-r.pose.stamp<=pose_ttl
            if fresh and s.mission.flat:first=f'起点＝当前位置 ({r.pose.x:.2f}, {r.pose.y:.2f}) m · 未使用高度'
            elif fresh:first=f'起点＝当前位置 ({r.pose.x:.2f}, {r.pose.y:.2f}, {r.pose.z:.2f}) m'
            else:first='起点＝当前位置：等待定位'+(f'（{r.reason}）' if r.reason else '')
            where=f' · 航点 {min(r.waypoint+1,count)}/{count}' if r.running and count>1 else ''
            self.route_status.setText(first+f'\n状态：{r.state}{where}'+(f'   {r.pose.mode} · RMS {r.pose.rms:.2f} m' if fresh else ''))
        else:self.route_status.setText('请先登记蝴蝶，或打开示例仿真。')
        if s.logs and s.logs[-1]['seq']!=self.last_log:
            self.last_log=s.logs[-1]['seq'];self.banner.setText(s.logs[-1]['text']);self.rebuild_logs()

    def closeEvent(self,event):
        if self.service.owned_armed() and not self.service.sim:
            result=QMessageBox.question(self,'控制仍在进行','退出会中断控制心跳。请确认已人工接管或停止，仍要退出吗？')
            if result!=QMessageBox.StandardButton.Yes:event.ignore();return
        self.service.close();event.accept()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--demo',action='store_true');parser.add_argument('--connect',action='store_true');args=parser.parse_args()
    logs=HERE/'artifacts/runtime';logs.mkdir(parents=True,exist_ok=True)
    fault=(logs/'qt-fault.log').open('a',encoding='utf-8');faulthandler.enable(fault)
    app=QApplication(sys.argv);app.setStyle('Fusion');app.setFont(QFont('Microsoft YaHei UI',10));app.setApplicationName('ButterVox蝶舞集群工作台')
    mission,problem=load_startup_mission(HERE/'mission.local.json')
    service=StationService(mission,HERE/'mission.local.json',logs)      # logs are kept on disk under artifacts/runtime/record_*/
    window=Workbench(service);window.show()
    if problem:window.service.log(problem,'error','系统')
    if service.recorder.session:window.service.log(f'本次运行的记录自动保存在 {service.recorder.session}（事件日志、串口收发、控制指令、起飞时的航线）。','info','记录')
    if args.demo:QTimer.singleShot(100,window.toggle_demo)
    elif args.connect:
        def auto_connect():
            if window.service.serial or window.service.connected:return
            window.refresh_ports()
            combo=window.gateway_ports
            if not combo.currentData():
                for i in range(1,combo.count()):
                    text=combo.itemText(i)
                    if 'usbserial' in text or 'CP2102' in text or 'CH340' in text:
                        combo.setCurrentIndex(i);break
            if combo.currentData():
                window.connect_gateway()
            else:
                QTimer.singleShot(1000,auto_connect)
        QTimer.singleShot(500,auto_connect)
    sys.exit(app.exec())


if __name__=='__main__':main()
