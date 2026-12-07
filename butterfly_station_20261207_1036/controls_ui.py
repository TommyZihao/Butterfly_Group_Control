"""Interactive virtual joystick dialog and visual arena/calibration widgets."""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from flight import AUTO_TURN_GAIN, AUTO_TURN_LIMIT
from protocol import STICK_CENTER, STICK_DEADZONE


class VirtualJoystick(QWidget):
    """Spring-return 2D joystick outputting rx, ry in 0..4095 (center 2048)."""

    changed = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rx = STICK_CENTER
        self.ry = STICK_CENTER
        self._dragging = False
        self._keys = set()
        self.read_only = False
        self.setMinimumSize(236, 236)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def set_read_only(self, value=True):
        """Display-only stick: the knob still follows AI/manual commands, but mouse and keys do nothing."""
        self.read_only = bool(value)
        self._dragging = False
        self._keys.clear()
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus if self.read_only else Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor if self.read_only else Qt.CursorShape.OpenHandCursor)

    def _geometry(self):
        side = min(self.width(), self.height()) - 28
        radius = max(48.0, side / 2.0)
        return QPointF(self.width() / 2.0, self.height() / 2.0), radius

    def set_stick(self, rx, ry, emit=True):
        rx = max(0, min(4095, int(round(rx))))
        ry = max(0, min(4095, int(round(ry))))
        if rx == self.rx and ry == self.ry:
            return
        self.rx, self.ry = rx, ry
        self.update()
        if emit:
            self.changed.emit(self.rx, self.ry)

    def reset_center(self, emit=True):
        self._dragging = False
        self._keys.clear()
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.set_stick(STICK_CENTER, STICK_CENTER, emit=emit)

    def _update_from_pos(self, pos):
        center, radius = self._geometry()
        dx = pos.x() - center.x()
        dy = center.y() - pos.y()  # Up is +ry
        dist = math.hypot(dx, dy)
        if dist > radius and dist > 0:
            dx = dx / dist * radius
            dy = dy / dist * radius
        rx = round(STICK_CENTER + (dx / radius) * 2047.0)
        ry = round(STICK_CENTER + (dy / radius) * 2047.0)
        self.set_stick(rx, ry, emit=True)

    def mousePressEvent(self, event):
        if not self.read_only and event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._dragging = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._update_from_pos(event.position())
            self.setFocus()

    def mouseMoveEvent(self, event):
        if not self.read_only and self._dragging and self.isEnabled():
            self._update_from_pos(event.position())

    def mouseReleaseEvent(self, event):
        if not self.read_only and event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self.reset_center(emit=True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self._dragging or self._keys:
            self.reset_center(emit=True)

    def _apply_keys(self):
        kx = (1 if Qt.Key.Key_D in self._keys or Qt.Key.Key_Right in self._keys else 0) - (
            1 if Qt.Key.Key_A in self._keys or Qt.Key.Key_Left in self._keys else 0
        )
        ky = (1 if Qt.Key.Key_W in self._keys or Qt.Key.Key_Up in self._keys else 0) - (
            1 if Qt.Key.Key_S in self._keys or Qt.Key.Key_Down in self._keys else 0
        )
        self.set_stick(STICK_CENTER + kx * 1200, STICK_CENTER + ky * 1200, emit=True)

    def keyPressEvent(self, event):
        if self.read_only or event.isAutoRepeat() or not self.isEnabled():
            return
        if event.key() in (
            Qt.Key.Key_W, Qt.Key.Key_A, Qt.Key.Key_S, Qt.Key.Key_D,
            Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right,
        ):
            self._keys.add(event.key())
            self._apply_keys()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self.read_only or event.isAutoRepeat():
            return
        if event.key() in self._keys:
            self._keys.discard(event.key())
            self._apply_keys()
        else:
            super().keyReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        center, radius = self._geometry()
        active = self.isEnabled()

        # Outer base disc
        p.setPen(QPen(QColor('#CBD5E6' if active else '#E2E7F0'), 2))
        p.setBrush(QColor('#F7F9FD' if active else '#F3F5F9'))
        p.drawEllipse(center, radius, radius)

        # Mid guide ring (50%)
        p.setPen(QPen(QColor('#E2E8F2'), 1, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, radius * 0.55, radius * 0.55)

        # Deadzone ring (±200 / 2048)
        dz_r = radius * (STICK_DEADZONE / 2048.0)
        p.setPen(QPen(QColor('#D0D9E8'), 1))
        p.setBrush(QColor('#EDF2FA'))
        p.drawEllipse(center, dz_r, dz_r)

        # Crosshair axes
        p.setPen(QPen(QColor('#D5DEEC'), 1))
        p.drawLine(QPointF(center.x() - radius, center.y()), QPointF(center.x() + radius, center.y()))
        p.drawLine(QPointF(center.x(), center.y() - radius), QPointF(center.x(), center.y() + radius))

        # Direction labels
        p.setFont(QFont('Microsoft YaHei UI', 8))
        p.setPen(QColor('#627087'))
        p.drawText(QRectF(center.x() - 48, center.y() - radius + 6, 96, 18), Qt.AlignmentFlag.AlignCenter, '前 / 升  ry+')
        p.drawText(QRectF(center.x() - 48, center.y() + radius - 22, 96, 18), Qt.AlignmentFlag.AlignCenter, '后 / 降  ry-')
        p.drawText(QRectF(center.x() - radius + 6, center.y() - 10, 44, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, '左 rx-')
        p.drawText(QRectF(center.x() + radius - 50, center.y() - 10, 44, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, '右 rx+')

        # Thumb position
        nx = (self.rx - STICK_CENTER) / 2047.0
        ny = (self.ry - STICK_CENTER) / 2047.0
        knob = QPointF(center.x() + nx * radius, center.y() - ny * radius)
        out_of_dz = abs(self.rx - STICK_CENTER) > STICK_DEADZONE or abs(self.ry - STICK_CENTER) > STICK_DEADZONE

        if knob != center:
            p.setPen(QPen(QColor('#285CE6' if out_of_dz else '#8FA3C4'), 3))
            p.drawLine(center, knob)

        # Thumb knob
        knob_r = 22.0
        knob_color = QColor('#285CE6' if (active and out_of_dz) else '#4D7AE8' if active else '#B0BACB')
        p.setPen(QPen(QColor('white'), 2.5))
        p.setBrush(knob_color)
        p.drawEllipse(knob, knob_r, knob_r)

        p.setPen(QColor('white'))
        p.setFont(QFont('Microsoft YaHei UI', 8, QFont.Weight.Bold))
        p.drawText(QRectF(knob.x() - knob_r, knob.y() - knob_r, knob_r * 2, knob_r * 2),
                   Qt.AlignmentFlag.AlignCenter, ('读' if self.read_only else '控') if active else '锁')
        p.end()


class SignalBar(QWidget):
    """One horizontal control-signal strip: centre is neutral, fill shows the live value."""

    changed = Signal(int)

    def __init__(self, color='#285CE6', read_only=True, spring=True, parent=None):
        super().__init__(parent)
        self.value = STICK_CENTER
        self.color = QColor(color)
        self.read_only = bool(read_only)
        self.spring = bool(spring)
        self._dragging = False
        self.setMinimumHeight(22)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.ArrowCursor if self.read_only else Qt.CursorShape.PointingHandCursor)

    def set_read_only(self, value=True):
        self.read_only = bool(value)
        if self.read_only:
            self._dragging = False
        self.setCursor(Qt.CursorShape.ArrowCursor if self.read_only else Qt.CursorShape.PointingHandCursor)

    def set_value(self, value, emit=False):
        value = max(0, min(4095, int(round(value))))
        if value == self.value:
            return
        self.value = value
        self.update()
        if emit:
            self.changed.emit(self.value)

    def _value_at(self, x):
        pad = 10.0
        span = max(1.0, self.width() - pad * 2.0)
        return round((x - pad) / span * 4095.0)

    def mousePressEvent(self, event):
        if self.read_only or event.button() != Qt.MouseButton.LeftButton or not self.isEnabled():
            return
        self._dragging = True
        self.set_value(self._value_at(event.position().x()), emit=True)

    def mouseMoveEvent(self, event):
        if self.read_only or not self._dragging or not self.isEnabled():
            return
        self.set_value(self._value_at(event.position().x()), emit=True)

    def mouseReleaseEvent(self, event):
        if self.read_only or not self._dragging or event.button() != Qt.MouseButton.LeftButton:
            return
        self._dragging = False
        if self.spring:
            self.set_value(STICK_CENTER, emit=True)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.isEnabled()
        pad = 10.0
        x0, x1 = pad, max(pad + 1.0, self.width() - pad)
        cy = self.height() / 2.0
        track = QRectF(x0, cy - 7.0, x1 - x0, 14.0)

        p.setPen(QPen(QColor('#D6DFEC' if active else '#E3E8F0'), 1))
        p.setBrush(QColor('#F5F7FB' if active else '#F8F9FC'))
        p.drawRoundedRect(track, 7, 7)

        def pos(value):
            return x0 + value / 4095.0 * (x1 - x0)

        centre = pos(STICK_CENTER)
        dz_lo, dz_hi = pos(STICK_CENTER - STICK_DEADZONE), pos(STICK_CENTER + STICK_DEADZONE)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#E8EDF6'))
        p.drawRect(QRectF(dz_lo, cy - 5.0, dz_hi - dz_lo, 10.0))

        value_x = pos(self.value)
        fill = QColor(self.color)
        fill.setAlpha(90 if active else 45)
        if value_x >= centre:
            band = QRectF(centre, cy - 5.0, value_x - centre, 10.0)
        else:
            band = QRectF(value_x, cy - 5.0, centre - value_x, 10.0)
        p.setBrush(fill)
        p.drawRoundedRect(band, 5, 5)

        p.setPen(QPen(QColor('#AEBBD0' if active else '#C9D1DE'), 1))
        p.drawLine(QPointF(centre, cy - 9.0), QPointF(centre, cy + 9.0))
        p.setPen(QPen(self.color if active else QColor('#AEB8C8'), 2.5))
        p.drawLine(QPointF(value_x, cy - 10.0), QPointF(value_x, cy + 10.0))
        p.end()


class StickBars(QWidget):
    """Two signal bars (rx turn, ry lift) replacing the old round joystick graphic.

    In read-only mode it mirrors the values the workbench sends; interactive mode
    keeps the same set_stick/reset_center API and spring-returns on release.
    """

    changed = Signal(int, int)

    def __init__(self, parent=None, read_only=False, compact=False, color='#285CE6'):
        super().__init__(parent)
        self.rx = STICK_CENTER
        self.ry = STICK_CENTER
        self.read_only = bool(read_only)
        self._keys = set()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus if self.read_only else Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(56 if compact else 104)

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(7)
        grid.setVerticalSpacing(3)
        self.rx_bar = SignalBar(color, self.read_only, spring=not self.read_only)
        self.ry_bar = SignalBar(color, self.read_only, spring=not self.read_only)
        self.rx_value = QLabel('2048 · 中')
        self.ry_value = QLabel('2048 · 中')
        for lbl in (self.rx_value, self.ry_value):
            lbl.setMinimumWidth(72)
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lbl.setStyleSheet('color:#53627A; font-size:11px;')
        for idx, (name, bar, value) in enumerate((
            ('转向 rx', self.rx_bar, self.rx_value),
            ('升降 ry', self.ry_bar, self.ry_value),
        )):
            grid.addWidget(QLabel(name), idx, 0)
            grid.addWidget(bar, idx, 1)
            grid.addWidget(value, idx, 2)
        grid.setColumnStretch(1, 1)
        self.rx_bar.changed.connect(self._rx_changed)
        self.ry_bar.changed.connect(self._ry_changed)

    def _rx_changed(self, value):
        self.rx = value
        self._show_values()
        self.setFocus()
        self.changed.emit(self.rx, self.ry)

    def _ry_changed(self, value):
        self.ry = value
        self._show_values()
        self.setFocus()
        self.changed.emit(self.rx, self.ry)

    @staticmethod
    def _word(axis, value):
        if axis == 'rx':
            if value < STICK_CENTER - STICK_DEADZONE:
                return '左'
            if value > STICK_CENTER + STICK_DEADZONE:
                return '右'
            return '中'
        if value < STICK_CENTER - STICK_DEADZONE:
            return '降'
        if value > STICK_CENTER + STICK_DEADZONE:
            return '升'
        return '中'

    def _show_values(self):
        self.rx_value.setText(f'{self.rx} · {self._word("rx", self.rx)}')
        self.ry_value.setText(f'{self.ry} · {self._word("ry", self.ry)}')

    def set_stick(self, rx, ry, emit=True):
        rx = max(0, min(4095, int(round(rx))))
        ry = max(0, min(4095, int(round(ry))))
        if rx == self.rx and ry == self.ry:
            return
        self.rx, self.ry = rx, ry
        self.rx_bar.set_value(rx, emit=False)
        self.ry_bar.set_value(ry, emit=False)
        self._show_values()
        if emit:
            self.changed.emit(self.rx, self.ry)

    def reset_center(self, emit=True):
        self._keys.clear()
        self.set_stick(STICK_CENTER, STICK_CENTER, emit=emit)

    def set_read_only(self, value=True):
        self.read_only = bool(value)
        self._keys.clear()
        self.rx_bar.set_read_only(self.read_only)
        self.ry_bar.set_read_only(self.read_only)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus if self.read_only else Qt.FocusPolicy.StrongFocus)

    def _apply_keys(self):
        kx = (1 if Qt.Key.Key_D in self._keys or Qt.Key.Key_Right in self._keys else 0) - (
            1 if Qt.Key.Key_A in self._keys or Qt.Key.Key_Left in self._keys else 0
        )
        ky = (1 if Qt.Key.Key_W in self._keys or Qt.Key.Key_Up in self._keys else 0) - (
            1 if Qt.Key.Key_S in self._keys or Qt.Key.Key_Down in self._keys else 0
        )
        self.set_stick(STICK_CENTER + kx * 1200, STICK_CENTER + ky * 1200, emit=True)

    def keyPressEvent(self, event):
        if self.read_only or event.isAutoRepeat() or not self.isEnabled():
            return
        if event.key() in (
            Qt.Key.Key_W, Qt.Key.Key_A, Qt.Key.Key_S, Qt.Key.Key_D,
            Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right,
        ):
            self._keys.add(event.key())
            self._apply_keys()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self.read_only or event.isAutoRepeat():
            return
        if event.key() in self._keys:
            self._keys.discard(event.key())
            self._apply_keys()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if not self.read_only and (self._keys or self.rx != STICK_CENTER or self.ry != STICK_CENTER):
            self.reset_center(emit=True)


class VehicleStickCard(QFrame):
    """One butterfly's live signal card: identity, state, turn and lift bars."""

    def __init__(self, number, name, tag, color, parent=None):
        super().__init__(parent)
        self.setObjectName('signalCard')
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(8)
        head = QVBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(0)
        dot = QLabel('●')
        dot.setStyleSheet(f'color:{color}; font-size:10px;')
        short = name.split('·')[0]
        self.title = QLabel(f'{number} · {short}  T{tag}')
        self.title.setStyleSheet('font-weight:600; font-size:12px;')
        self.title.setToolTip(name)
        self.state = QLabel('待命')
        self.state.setStyleSheet('color:#627087; font-size:11px;')
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)
        top.addWidget(dot)
        top.addWidget(self.title)
        top.addStretch()
        head.addLayout(top)
        head.addWidget(self.state)
        lay.addLayout(head)
        self.bars = StickBars(read_only=True, compact=True, color=color)
        lay.addWidget(self.bars, 1)

    def update_values(self, state, rx, ry, online=True):
        self.state.setText(state if online else f'{state} · 离线')
        self.state.setStyleSheet('color:#627087;' if online else 'color:#A92F40;')
        self.bars.set_stick(rx, ry, emit=False)


class StickList(QWidget):
    """Reconciled list of per-butterfly signal cards, used on the map and fullscreen pages."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cards = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)
        self.empty = QLabel('暂无已规划或已起飞的蝴蝶')
        self.empty.setObjectName('muted')
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setMinimumHeight(64)
        outer.addWidget(self.empty)
        self.cards = QVBoxLayout()
        self.cards.setContentsMargins(0, 0, 0, 0)
        self.cards.setSpacing(6)
        outer.addLayout(self.cards)
        outer.addStretch(1)

    def sync(self, entries):
        wanted = {e['number'] for e in entries}
        for number in list(self._cards):
            if number not in wanted:
                card = self._cards.pop(number)
                self.cards.removeWidget(card)
                card.deleteLater()
        for index, item in enumerate(entries):
            number = item['number']
            card = self._cards.get(number)
            if card is None:
                card = VehicleStickCard(number, item['name'], item['tag'], item['color'])
                self._cards[number] = card
            self.cards.insertWidget(index, card)
            card.update_values(item['state'], item['rx'], item['ry'], item['online'])
        self.empty.setVisible(not entries)


class JoystickDialog(QDialog):
    """Per-butterfly live joystick & physical identification dialog."""

    def __init__(self, service, number, parent=None):
        super().__init__(parent)
        self.service = service
        self.number = number
        self._sequence = []  # list of (deadline_mono, kind, payload)
        self._seq_active = False

        v = self.service.fleet.vehicle(number)
        self.setWindowTitle(f'摇杆试动与实体识别 · {v.name} (T{v.tag})')
        self.setMinimumSize(760, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        body = QHBoxLayout()
        body.setSpacing(18)

        # Left pane: two-way signal bars + quick wiggle/identify buttons
        left = QFrame()
        left.setObjectName('panel')
        lv = QVBoxLayout(left)
        lv.setContentsMargins(18, 16, 18, 16)
        lv.setSpacing(10)

        title_row = QHBoxLayout()
        t_lbl = QLabel('信号条（拖动或 WASD / 方向键）')
        t_lbl.setObjectName('section')
        title_row.addWidget(t_lbl)
        title_row.addStretch()
        lv.addLayout(title_row)

        self.stick = StickBars()
        self.stick.changed.connect(self._on_stick_changed)
        lv.addWidget(self.stick, 1)

        self.stick_readout = QLabel('rx = 2048（中位）   ry = 2048（中位）')
        self.stick_readout.setFixedHeight(32)
        self.stick_readout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stick_readout.setObjectName('status')
        lv.addWidget(self.stick_readout)

        id_grid = QGridLayout()
        id_grid.setSpacing(8)
        self.btn_blink = QPushButton('闪灯识别（无需解锁）')
        self.btn_blink.setObjectName('primary')
        self.btn_blink.clicked.connect(self.identify_blink)
        self.btn_wiggle_lr = QPushButton('左右轻晃识别')
        self.btn_wiggle_lr.clicked.connect(lambda: self.identify_wiggle('lr'))
        self.btn_wiggle_fb = QPushButton('前后/升降轻晃')
        self.btn_wiggle_fb.clicked.connect(lambda: self.identify_wiggle('fb'))
        self.btn_center = QPushButton('立即回中')
        self.btn_center.clicked.connect(self.center_now)
        id_grid.addWidget(self.btn_blink, 0, 0, 1, 2)
        id_grid.addWidget(self.btn_wiggle_lr, 1, 0)
        id_grid.addWidget(self.btn_wiggle_fb, 1, 1)
        id_grid.addWidget(self.btn_center, 2, 0, 1, 2)
        lv.addLayout(id_grid)

        body.addWidget(left, 5)

        # Right pane: Live telemetry, pose, and direct controls
        right = QFrame()
        right.setObjectName('panel')
        rv = QVBoxLayout(right)
        rv.setContentsMargins(18, 16, 18, 16)
        rv.setSpacing(10)

        r_title = QLabel(f'{v.name} · 实时反馈')
        r_title.setObjectName('section')
        rv.addWidget(r_title)

        self.info_label = QLabel('')
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.info_label.setMinimumHeight(156)
        rv.addWidget(self.info_label)

        cmd_grid = QGridLayout()
        cmd_grid.setSpacing(8)
        self.btn_arm = QPushButton('解锁')
        self.btn_arm.clicked.connect(lambda: self._manual('arm'))
        self.btn_light = QPushButton('开关灯')
        self.btn_light.clicked.connect(lambda: self._manual('light'))
        self.btn_takeoff = QPushButton('起飞')
        self.btn_takeoff.clicked.connect(lambda: self._manual('takeoff'))
        self.btn_stunt = QPushButton('特技切换')
        self.btn_stunt.clicked.connect(lambda: self._manual('stunt'))
        self.btn_stop = QPushButton('停止扑翼（紧急上锁）')
        self.btn_stop.setObjectName('danger')
        self.btn_stop.clicked.connect(self._stop_vehicle)
        cmd_grid.addWidget(self.btn_arm, 0, 0)
        cmd_grid.addWidget(self.btn_light, 0, 1)
        cmd_grid.addWidget(self.btn_takeoff, 1, 0)
        cmd_grid.addWidget(self.btn_stunt, 1, 1)
        cmd_grid.addWidget(self.btn_stop, 2, 0, 1, 2)
        rv.addLayout(cmd_grid)

        hint = QLabel('松手或关闭窗口时摇杆自动回中（2048）。未解锁状态下可先点“闪灯识别”一眼认出对应蝴蝶；解锁后可拖动摇杆左右/前后轻晃验证机身与转向方向。')
        hint.setWordWrap(True)
        hint.setObjectName('muted')
        rv.addWidget(hint)
        rv.addStretch()

        close_btn = QPushButton('关闭（自动回中）')
        close_btn.clicked.connect(self.accept)
        rv.addWidget(close_btn)

        body.addWidget(right, 4)
        root.addLayout(body, 1)

        self.notice = QLabel('已打开摇杆识别窗口。当前摇杆在中位（2048, 2048）。')
        self.notice.setObjectName('notice')
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(50)
        self._tick()

    def _set_notice(self, text):
        self.notice.setText(text)

    def _manual(self, cmd):
        try:
            self.service.manual(self.number, cmd)
            self._set_notice(f'已执行 {cmd} 操作。')
        except ValueError as exc:
            self._set_notice(str(exc))
        self._tick()

    def _stop_vehicle(self):
        self._sequence.clear()
        self._seq_active = False
        self.stick.reset_center(emit=False)
        self._manual('stop')

    def center_now(self):
        self._sequence.clear()
        self._seq_active = False
        self.stick.reset_center(emit=False)
        self.service.center_stick(self.number)
        self._set_notice('摇杆已回中（2048, 2048）。')
        self._tick()

    def identify_blink(self):
        now = time.monotonic()
        try:
            self.service.require_gateway()
            if not self.service.fleet.online(self.number, now):
                raise ValueError('该蝴蝶尚未在线，无法闪灯识别')
        except ValueError as exc:
            self._set_notice(str(exc))
            return
        self._sequence = [(now + i * 0.28, 'light', None) for i in range(6)]
        self._seq_active = True
        self._set_notice('正在闪灯识别（闪烁 3 次），请观察现场哪只蝴蝶灯光闪烁。')

    def identify_wiggle(self, axis):
        now = time.monotonic()
        r = self.service.fleet.runtime.get(self.number)
        try:
            self.service.require_gateway()
            if not r or not self.service.fleet.online(self.number, now):
                raise ValueError('该蝴蝶尚未在线，无法轻晃识别')
            if not r.stick.armed:
                raise ValueError('轻晃机身需要先点击“解锁”；若不想解锁请先用“闪灯识别”。')
        except ValueError as exc:
            self._set_notice(str(exc))
            return
        if axis == 'lr':
            steps = [
                (0.00, (1148, 2048)),
                (0.32, (2048, 2048)),
                (0.50, (2948, 2048)),
                (0.82, (2048, 2048)),
                (1.00, (1148, 2048)),
                (1.28, (2048, 2048)),
            ]
            label_text = '左右轻晃识别中（rx: 左 → 中 → 右 → 中）…'
        else:
            steps = [
                (0.00, (2048, 2948)),
                (0.32, (2048, 2048)),
                (0.50, (2048, 1148)),
                (0.82, (2048, 2048)),
            ]
            label_text = '前后/升降轻晃识别中（ry: 升 → 中 → 降 → 中）…'
        self._sequence = [(now + dt, 'stick', val) for dt, val in steps]
        self._seq_active = True
        self._set_notice(label_text)

    def _on_stick_changed(self, rx, ry):
        self._sequence.clear()
        self._seq_active = False
        if rx == STICK_CENTER and ry == STICK_CENTER:
            self.service.center_stick(self.number)
        else:
            try:
                self.service.set_stick(self.number, rx, ry, duration=0.45)
            except ValueError as exc:
                self.stick.reset_center(emit=False)
                self._set_notice(str(exc))
        self._update_readout(rx, ry)

    def _update_readout(self, rx, ry):
        rx_state = '左' if rx < STICK_CENTER - STICK_DEADZONE else '右' if rx > STICK_CENTER + STICK_DEADZONE else '中位'
        ry_state = '升/前' if ry > STICK_CENTER + STICK_DEADZONE else '降/后' if ry < STICK_CENTER - STICK_DEADZONE else '中位'
        self.stick_readout.setText(f'rx = {rx}（{rx_state}）   ry = {ry}（{ry_state}）')

    def _tick(self):
        now = time.monotonic()
        if self.number not in self.service.fleet.runtime:
            self.close()
            return
        v = self.service.fleet.vehicle(self.number)
        r = self.service.fleet.runtime[self.number]
        online = self.service.connected and self.service.fleet.link_ready and self.service.fleet.online(self.number, now)

        # Advance queued blink / wiggle sequence
        if self._seq_active:
            while self._sequence and now >= self._sequence[0][0]:
                _, kind, payload = self._sequence.pop(0)
                if kind == 'light':
                    try:
                        self.service.manual(self.number, 'light')
                    except ValueError as exc:
                        self._sequence.clear()
                        self._set_notice(str(exc))
                        break
                elif kind == 'stick':
                    rx, ry = payload
                    self.stick.set_stick(rx, ry, emit=False)
                    if rx == STICK_CENTER and ry == STICK_CENTER:
                        self.service.center_stick(self.number)
                    else:
                        try:
                            self.service.set_stick(self.number, rx, ry, duration=0.45)
                        except ValueError as exc:
                            self._sequence.clear()
                            self.stick.reset_center(emit=False)
                            self._set_notice(str(exc))
                            break
            if not self._sequence:
                self._seq_active = False
        elif online and r.stick.armed and (self.stick.rx != STICK_CENTER or self.stick.ry != STICK_CENTER):
            # Keep deadman timer refreshed while user holds the joystick off-center.
            try:
                self.service.set_stick(self.number, self.stick.rx, self.stick.ry, duration=0.45)
            except ValueError:
                self.stick.reset_center(emit=False)

        can_drive = online and r.stick.armed
        self.stick.setEnabled(can_drive)
        self.btn_blink.setEnabled(online)
        self.btn_wiggle_lr.setEnabled(can_drive)
        self.btn_wiggle_fb.setEnabled(can_drive)
        self.btn_arm.setEnabled(online)
        self.btn_light.setEnabled(online)
        self.btn_takeoff.setEnabled(can_drive)
        self.btn_stunt.setEnabled(can_drive)
        self.btn_stop.setEnabled(online)
        self.btn_arm.setText('已解锁' if r.stick.armed else '解锁')
        self._update_readout(r.stick.rx, r.stick.ry)

        lines = [
            f'MAC：{v.mac}   标签：T{v.tag}',
            f'链路：{"在线" if online else "离线/未配对"}   信号：{r.rssi} dBm   电量：{f"{r.battery:.2f} V" if r.battery > 0 else "未知"}',
            f'状态：{"已解锁" if r.armed_report else "未解锁"} · {"飞行中" if r.flying else "地面/未飞行"} · 灯光{"开" if r.stick.light else "关"}',
        ]
        if r.pose:
            lines.append(f'空间坐标：X {r.pose.x:.2f}  Y {r.pose.y:.2f}  Z {r.pose.z:.2f} m')
            lines.append(f'融合模式：{r.pose.mode}  RMS {r.pose.rms:.3f} m')
        else:
            lines.append(f'空间坐标：等待定位（{r.reason or "等待测距与气压计"}）')
        if r.roll_deg is not None:
            lines.append(f'实时姿态：R {r.roll_deg:+.1f}°  P {r.pitch_deg:+.1f}°  H {r.heading_deg:.1f}°')
            lines.append(f'飞控气压高：{r.alt_baro_m:.2f} m')
        self.info_label.setText('\n'.join(lines))

    def _cleanup(self):
        self.timer.stop()
        self._sequence.clear()
        self._seq_active = False
        self.stick.reset_center(emit=False)
        self.service.center_stick(self.number)

    def closeEvent(self, event):
        self._cleanup()
        super().closeEvent(event)

    def reject(self):
        self._cleanup()
        super().reject()

    def accept(self):
        self._cleanup()
        super().accept()


class ArenaPreview(QWidget):
    """Live 2D top-down + Z-elevation arena preview with draggable anchors."""

    anchorMoved = Signal(int, float, float)

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.width_m = 10.0
        self.depth_m = 8.0
        self.ceiling_m = 3.0
        self.margin_m = 0.3
        self.arrival_radius = 0.45
        self.min_separation = 0.6
        self.anchors = []  # list of (row_index, aid, x, y, z)
        self._drag_row = None
        self.setMinimumSize(420, 250)
        self.setMouseTracking(True)

    def set_scene(self, width_m, depth_m, ceiling_m, margin_m, arrival_radius, min_separation, anchors):
        self.width_m = max(0.5, float(width_m))
        self.depth_m = max(0.5, float(depth_m))
        self.ceiling_m = max(0.5, float(ceiling_m))
        self.margin_m = max(0.0, float(margin_m))
        self.arrival_radius = max(0.05, float(arrival_radius))
        self.min_separation = max(0.05, float(min_separation))
        self.anchors = list(anchors)
        self.update()

    def _plan_transform(self):
        # Reserve right 118 px for the Z elevation strip, and generous side margins for outward labels.
        plan_w = max(140.0, self.width() - 126.0)
        plan_h = max(120.0, self.height() - 52.0)
        pad_left = 104.0
        pad_right = 96.0
        usable_w = max(60.0, plan_w - pad_left - pad_right)
        usable_h = max(60.0, plan_h - 32.0)
        scale = max(1.0, min(usable_w / self.width_m, usable_h / self.depth_m))
        ox = pad_left + (usable_w - self.width_m * scale) / 2.0
        oy = 20.0 + self.depth_m * scale + (usable_h - self.depth_m * scale) / 2.0
        return scale, ox, oy

    def _to_screen(self, x, y):
        s, ox, oy = self._plan_transform()
        return QPointF(ox + x * s, oy - y * s)

    def _to_world(self, pos):
        s, ox, oy = self._plan_transform()
        return (pos.x() - ox) / s, (oy - pos.y()) / s

    def _hit_anchor(self, pos):
        best = None
        for row_idx, aid, x, y, z in self.anchors:
            pt = self._to_screen(x, y)
            d = math.hypot(pt.x() - pos.x(), pt.y() - pos.y())
            if d < 14.0 and (best is None or d < best[0]):
                best = (d, row_idx)
        return best[1] if best else None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            row = self._hit_anchor(event.position())
            if row is not None:
                self._drag_row = row
                self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag_row is not None:
            wx, wy = self._to_world(event.position())
            wx = round(max(0.0, min(self.width_m, wx)), 1)
            wy = round(max(0.0, min(self.depth_m, wy)), 1)
            self.anchorMoved.emit(self._drag_row, wx, wy)
        else:
            hit = self._hit_anchor(event.position())
            self.setCursor(Qt.CursorShape.OpenHandCursor if hit is not None else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if self._drag_row is not None:
            self._drag_row = None
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _geometry_issues(self):
        issues = []
        ids = [a[1] for a in self.anchors]
        if len(ids) != len(set(ids)):
            issues.append('基站 ID 重复')
        if len(self.anchors) < 3:
            issues.append('至少需 3 个基站')
        oob = [a[1] for a in self.anchors if not (0 <= a[2] <= self.width_m and 0 <= a[3] <= self.depth_m)]
        if oob:
            issues.append(f'基站超出场地: {",".join(f"A{i}" for i in oob)}')
        if len(self.anchors) >= 3:
            pts = [(a[2], a[3]) for a in self.anchors]
            if not any(abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) > 1e-5
                       for a in pts for b in pts for c in pts):
                issues.append('基站在平面上共线，无法解算 XY')
        if min(self.width_m, self.depth_m) <= self.margin_m * 2 or self.ceiling_m <= self.margin_m * 2:
            issues.append('边界留量过大')
        return issues

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#FAFBFE'))

        # Outer border
        p.setPen(QPen(QColor('#E2E7F0'), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 8, 8)

        scale, ox, oy = self._plan_transform()
        lb = self._to_screen(0, 0)
        rt = self._to_screen(self.width_m, self.depth_m)
        room = QRectF(lb.x(), rt.y(), rt.x() - lb.x(), lb.y() - rt.y())

        # Room fill & grid
        p.fillRect(room, QColor('white'))
        step = 1.0 if scale > 22 else 2.0 if scale > 10 else 5.0
        p.setFont(QFont('Microsoft YaHei UI', 8))
        for i in range(int(self.width_m / step) + 1):
            q = self._to_screen(i * step, 0)
            p.setPen(QPen(QColor('#EDF1F7'), 1))
            p.drawLine(QPointF(q.x(), rt.y()), q)
            p.setPen(QColor('#8A96AA'))
            p.drawText(QRectF(q.x() - 18, lb.y() + 6, 36, 15), Qt.AlignmentFlag.AlignCenter, f'{i * step:g}')
        for i in range(int(self.depth_m / step) + 1):
            q = self._to_screen(0, i * step)
            p.setPen(QPen(QColor('#EDF1F7'), 1))
            p.drawLine(q, QPointF(rt.x(), q.y()))
            p.setPen(QColor('#8A96AA'))
            p.drawText(QRectF(lb.x() - 28, q.y() - 7, 20, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f'{i * step:g}')

        p.setPen(QPen(QColor('#B9C5D9'), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(room)

        # Safe inner flight zone (margin)
        if self.margin_m * 2 < min(self.width_m, self.depth_m):
            sa = self._to_screen(self.margin_m, self.margin_m)
            sb = self._to_screen(self.width_m - self.margin_m, self.depth_m - self.margin_m)
            safe_rect = QRectF(sa.x(), sb.y(), sb.x() - sa.x(), sa.y() - sb.y())
            p.fillRect(safe_rect, QColor(40, 92, 230, 12))
            p.setPen(QPen(QColor('#C4A564'), 1.2, Qt.PenStyle.DashLine))
            p.drawRect(safe_rect)

        # Faint existing routes for spatial context
        for v in self.service.mission.vehicles:
            if len(v.route) > 1:
                pts = [self._to_screen(w.x, w.y) for w in v.route]
                if v.loop:
                    pts.append(pts[0])
                c = QColor(v.color)
                c.setAlpha(65)
                p.setPen(QPen(c, 1.3, Qt.PenStyle.DotLine))
                p.drawPolyline(QPolygonF(pts))

        # Scale reference circles (arrival_radius & min_separation) at room center
        ref_pt = self._to_screen(self.width_m * 0.5, self.depth_m * 0.5)
        arr_px = self.arrival_radius * scale
        sep_px = self.min_separation * scale
        if 4 <= arr_px <= min(room.width(), room.height()) * 0.45:
            p.setPen(QPen(QColor('#285CE6'), 1, Qt.PenStyle.DashLine))
            p.setBrush(QColor(40, 92, 230, 18))
            p.drawEllipse(ref_pt, arr_px, arr_px)
        if 4 <= sep_px <= min(room.width(), room.height()) * 0.45:
            p.setPen(QPen(QColor('#007E87'), 1, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ref_pt, sep_px, sep_px)

        # Draggable anchor markers + outward collision-free pill labels
        seen_ids = set()
        placed_labels = []
        fm = p.fontMetrics()
        for row_idx, aid, x, y, z in self.anchors:
            pt = self._to_screen(x, y)
            bad = (aid in seen_ids) or not (0 <= x <= self.width_m and 0 <= y <= self.depth_m)
            seen_ids.add(aid)
            color = QColor('#C93545' if bad else '#21724D')
            bg = QColor('#FFF0F2' if bad else '#EAF7F0')
            p.setPen(QPen(color, 1.8))
            p.setBrush(bg)
            r_box = 6.5 if row_idx == self._drag_row else 5.5
            p.drawRoundedRect(QRectF(pt.x() - r_box, pt.y() - r_box, r_box * 2, r_box * 2), 2.5, 2.5)

            text = f'A{aid} ({x:g},{y:g})'
            tw = fm.horizontalAdvance(text) + 10
            th = 18.0
            left_side = x <= self.width_m * 0.5
            if left_side:
                # Clear the Y-axis tick column when near the left wall.
                gap = 30.0 if abs(pt.x() - lb.x()) < 16.0 else 10.0
                lx = max(6.0, pt.x() - gap - tw)
            else:
                lx = min(self.width() - 108.0 - tw, pt.x() + 10.0)
            ly = max(6.0, min(self.height() - 44.0, pt.y() - th / 2.0))
            rect = QRectF(lx, ly, tw, th)
            for _ in range(8):
                if not any(rect.intersects(other) for other in placed_labels):
                    break
                step_y = -th - 2.0 if y >= self.depth_m * 0.5 else th + 2.0
                cand = rect.translated(0.0, step_y)
                if 4.0 <= cand.top() and cand.bottom() <= self.height() - 26.0:
                    rect = cand
                else:
                    rect = rect.translated(0.0, -step_y)
            placed_labels.append(rect)

            # Subtle leader line when label sits outside Y ticks
            if left_side and pt.x() - rect.right() > 14.0:
                p.setPen(QPen(QColor('#C8D4E6'), 1))
                p.drawLine(QPointF(rect.right(), rect.center().y()), QPointF(pt.x() - r_box, pt.y()))

            p.setPen(QPen(QColor('#DCE5F0' if not bad else '#E7BBC2'), 1))
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawRoundedRect(rect, 4, 4)
            p.setPen(color)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        # Z Elevation strip on the right
        strip_x = self.width() - 96.0
        strip_top = 24.0
        strip_bot = self.height() - 36.0
        strip_h = max(60.0, strip_bot - strip_top)
        strip_rect = QRectF(strip_x, strip_top, 74.0, strip_h)
        p.fillRect(strip_rect, QColor('white'))
        p.setPen(QPen(QColor('#C8D2E2'), 1))
        p.drawRect(strip_rect)

        p.setPen(QColor('#627087'))
        p.drawText(QRectF(strip_x - 8, 4, 90, 16), Qt.AlignmentFlag.AlignCenter, f'高度 Z (0~{self.ceiling_m:g}m)')

        def z_to_y(zv):
            frac = max(0.0, min(1.0, zv / self.ceiling_m))
            return strip_bot - frac * strip_h

        # Safe altitude band
        if self.margin_m * 2 < self.ceiling_m:
            y_hi = z_to_y(self.ceiling_m - self.margin_m)
            y_lo = z_to_y(self.margin_m)
            p.fillRect(QRectF(strip_x + 1, y_hi, 72.0, y_lo - y_hi), QColor(33, 114, 77, 22))
            p.setPen(QPen(QColor('#C4A564'), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(strip_x, y_hi), QPointF(strip_x + 74, y_hi))
            p.drawLine(QPointF(strip_x, y_lo), QPointF(strip_x + 74, y_lo))

        # Group anchors at the same Z height so labels sit at their true elevation without stacking away.
        z_groups = {}
        for _, aid, _, _, z in self.anchors:
            key = round(z, 2)
            z_groups.setdefault(key, []).append(aid)
        used_ys = []
        for z_val, aids in sorted(z_groups.items()):
            zy = z_to_y(z_val)
            p.setPen(QPen(QColor('#21724D'), 1.8))
            p.drawLine(QPointF(strip_x + 4, zy), QPointF(strip_x + 15, zy))
            label_y = zy
            while any(abs(label_y - uy) < 14 for uy in used_ys):
                label_y -= 14
            used_ys.append(label_y)
            aids_sorted = sorted(aids)
            if len(aids_sorted) >= 3 and aids_sorted == list(range(aids_sorted[0], aids_sorted[-1] + 1)):
                tag = f'A{aids_sorted[0]}-{aids_sorted[-1]}'
            elif len(aids_sorted) <= 2:
                tag = ','.join(f'A{a}' for a in aids_sorted)
            else:
                tag = f'{len(aids_sorted)}站'
            p.drawText(QRectF(strip_x + 17, label_y - 8, 56, 16),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f'{tag} {z_val:g}m')

        # Bottom legend / geometry issue bar
        issues = self._geometry_issues()
        status_rect = QRectF(12, self.height() - 24, self.width() - 24, 20)
        if issues:
            p.setPen(QColor('#C93545'))
            p.drawText(status_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       '配置提示：' + '；'.join(issues))
        else:
            p.setPen(QColor('#627087'))
            p.drawText(status_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       f'可拖动绿框调整基站 XY · 虚线框为可飞区 · 蓝圈=到点半径({self.arrival_radius:g}m) · 青圈=机间距({self.min_separation:g}m)')
        p.end()


class CalibrationPreview(QWidget):
    """Visual stick-response bar diagram for turn_sign, turn_gain, and climb_gain."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.turn_sign = -1
        self.turn_gain = 800.0
        self.climb_gain = 1000.0
        self.setMinimumHeight(138)

    def set_params(self, turn_sign, turn_gain, climb_gain):
        self.turn_sign = -1 if int(turn_sign) < 0 else 1
        self.turn_gain = float(turn_gain)
        self.climb_gain = float(climb_gain)
        self.update()

    def _draw_bar(self, p, y, title, value, subtitle):
        w = self.width() - 24
        bar = QRectF(12, y + 20, w, 16)
        p.setFont(QFont('Microsoft YaHei UI', 8.5, QFont.Weight.DemiBold))
        p.setPen(QColor('#182337'))
        p.drawText(QRectF(12, y, w, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)

        p.setFont(QFont('Microsoft YaHei UI', 8))
        p.setPen(QColor('#627087'))
        p.drawText(QRectF(12, y, w, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, subtitle)

        # Track
        p.setPen(QPen(QColor('#D8E0EC'), 1))
        p.setBrush(QColor('#F4F6FA'))
        p.drawRoundedRect(bar, 5, 5)

        # Deadzone band (1848..2248)
        def to_x(v):
            return bar.left() + max(0.0, min(1.0, v / 4095.0)) * bar.width()

        dz_l = to_x(STICK_CENTER - STICK_DEADZONE)
        dz_r = to_x(STICK_CENTER + STICK_DEADZONE)
        p.fillRect(QRectF(dz_l, bar.top() + 1, dz_r - dz_l, bar.height() - 2), QColor('#E4EAF5'))

        # Active deflection bar from center
        cx = to_x(STICK_CENTER)
        vx = to_x(value)
        p.fillRect(QRectF(min(cx, vx), bar.top() + 2, abs(vx - cx), bar.height() - 4), QColor('#285CE6'))

        # Center tick
        p.setPen(QPen(QColor('#7F8FA6'), 1.5))
        p.drawLine(QPointF(cx, bar.top() - 2), QPointF(cx, bar.bottom() + 2))

        # Marker dot
        p.setPen(QPen(QColor('white'), 1.5))
        p.setBrush(QColor('#285CE6'))
        p.drawEllipse(QPointF(vx, bar.center().y()), 6, 6)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#F8FAFE'))
        p.setPen(QPen(QColor('#E2E7F0'), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 7, 7)

        # Sample turn response for a +30 deg (+0.5236 rad) left-of-heading error (CCW positive in math).
        err_30_right = -math.radians(30.0)
        auto_gain = self.turn_gain * AUTO_TURN_GAIN
        rx_out = round(STICK_CENTER + self.turn_sign * max(-AUTO_TURN_LIMIT, min(AUTO_TURN_LIMIT, auto_gain * err_30_right)))
        sat_deg = math.degrees(AUTO_TURN_LIMIT / max(1.0, auto_gain))
        dir_text = 'rx+ 向右转' if self.turn_sign < 0 else 'rx+ 向左转'
        self._draw_bar(
            p, 10,
            f'自动航线：目标在右 30° → rx = {rx_out}（{dir_text}）',
            rx_out,
            f'自动满舵角 ±{sat_deg:.0f}°',
        )

        # Sample altitude response for +0.5 m target higher than current.
        ry_out = round(STICK_CENTER + max(-1400.0, min(1400.0, self.climb_gain * 0.5)))
        sat_z = 1400.0 / max(1.0, self.climb_gain)
        self._draw_bar(
            p, 74,
            f'目标高 +0.5 m → ry = {ry_out}（拉高）',
            ry_out,
            f'满舵高差 ±{sat_z:.2f} m',
        )
        p.end()
