"""Dedicated Tag <-> Anchor distance monitoring page (matrix, details, and visual range links)."""
import csv
import math
from pathlib import Path
import time

from flight import UWB_REFERENCE_HEIGHT
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QMessageBox, QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)


def diagnose_tag(service, tag, fresh_count, now):
    """Explain, for one tag, whether a position can exist and which gate stops it."""
    m = service.mission
    v = next((x for x in m.vehicles if x.tag == tag), None)
    r = service.fleet.runtime.get(v.number) if v else None
    if v is None:
        return dict(verdict='未参与', reason='该标签未绑定蝴蝶，测距不进入定位解算',
                    height='—', telemetry='—', fresh=fresh_count, pose_ok=False,
                    vehicle=None, runtime=None)
    if r is None:
        return dict(verdict='无点', reason='没有该蝴蝶的运行状态', height='—',
                    telemetry='—', fresh=fresh_count, pose_ok=False, vehicle=v, runtime=None)
    pose_ttl = m.range_ttl
    pose_ok = bool(r.pose and 0 <= now - r.pose.stamp <= pose_ttl)
    blockers = []
    height = '—'
    if m.position_source != 'external':
        height = f'参考 {UWB_REFERENCE_HEIGHT:.2f} m'
        if r.height:
            age = max(0.0, now - r.height[1])
            height += f'（气压计 {r.height[0]:.2f}/{age:.0f}s，不参与）'
    if m.position_source != 'external':
        if fresh_count == 0:
            blockers.append('无新鲜测距（0 个基站）')
        elif fresh_count < 3:
            blockers.append(f'可用基站不足（{fresh_count} 个，需 3 个）')
    if r.pose and not pose_ok:
        blockers.append(f'上一个坐标已过期（{now - r.pose.stamp:.1f}s）')
    if not pose_ok and r.reason and r.reason not in blockers:
        blockers.append(r.reason)
    if pose_ok:
        verdict = '已解算'
        reason = f'{r.pose.mode} · RMS {r.pose.rms:.2f} m'
    else:
        verdict = '无点'
        if not blockers:
            blockers.append('等待下一次解算')
        reason = '；'.join(dict.fromkeys(blockers))
    telemetry = f'{r.uwb_anchor_count}' if r.uwb_valid else '无遥测'
    return dict(verdict=verdict, reason=reason, height=height, telemetry=telemetry,
                fresh=fresh_count, pose_ok=pose_ok, vehicle=v, runtime=r)


class RangeLinkDiagram(QWidget):
    """2D metric view showing anchor-to-tag slant-range links, circles, and per-anchor distance bars."""

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.selected_tag = None
        self.readings = {}  # anchor_id -> dict(metres, stamp, cycle, source, fresh)
        self.setMinimumSize(360, 320)

    def set_state(self, tag, readings):
        self.selected_tag = tag
        self.readings = dict(readings)
        self.update()

    def _vehicle_for_tag(self, tag):
        if tag is None:
            return None
        return next((v for v in self.service.mission.vehicles if v.tag == tag), None)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#FAFBFE'))
        p.setPen(QPen(QColor('#E2E7F0'), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 8, 8)

        m = self.service.mission
        tag = self.selected_tag
        v = self._vehicle_for_tag(tag)
        r = self.service.fleet.runtime.get(v.number) if v else None
        now = time.monotonic()
        fresh_count = sum(1 for rec in self.readings.values() if rec['fresh'])
        diag = diagnose_tag(self.service, tag, fresh_count, now) if tag is not None else None
        pose_ok = bool(diag and diag['pose_ok'])

        # Top header strip
        p.setFont(QFont('Microsoft YaHei UI', 9.5, QFont.Weight.DemiBold))
        p.setPen(QColor('#182337'))
        if tag is None:
            header = '空间测距示意 · 暂无活跃标签'
        else:
            name = f'T{tag} · {v.name}' if v else f'T{tag} · 未绑定标签'
            if pose_ok:
                header = f'{name}   坐标 ({r.pose.x:.2f}, {r.pose.y:.2f}, {r.pose.z:.2f}) m'
            else:
                header = f'{name}   仅测距（无点：{diag["reason"]}）'
        header = p.fontMetrics().elidedText(header, Qt.TextElideMode.ElideRight, self.width() - 28)
        p.drawText(QRectF(14, 10, self.width() - 28, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, header)

        # Reserve bottom area for clean per-anchor horizontal distance bars
        bar_count = max(1, min(6, len(set(m.anchors) | set(self.readings))))
        bars_h = 24 + bar_count * 24
        map_top = 38.0
        map_bottom = max(map_top + 120.0, self.height() - bars_h - 10.0)
        map_w = max(120.0, self.width() - 122.0)
        map_h = max(100.0, map_bottom - map_top - 30.0)
        scale = max(1.0, min(map_w / max(0.5, m.width), map_h / max(0.5, m.depth)))
        ox = 66.0 + (map_w - m.width * scale) / 2.0
        oy = map_top + 12.0 + m.depth * scale + (map_h - m.depth * scale) / 2.0

        def to_screen(x, y):
            return QPointF(ox + x * scale, oy - y * scale)

        lb = to_screen(0, 0)
        rt = to_screen(m.width, m.depth)
        room = QRectF(lb.x(), rt.y(), rt.x() - lb.x(), lb.y() - rt.y())
        p.fillRect(room, QColor('white'))

        step = 1.0 if scale > 24 else 2.0 if scale > 10 else 5.0
        p.setFont(QFont('Microsoft YaHei UI', 8))
        for i in range(int(m.width / step) + 1):
            q = to_screen(i * step, 0)
            p.setPen(QPen(QColor('#EEF1F7'), 1))
            p.drawLine(QPointF(q.x(), rt.y()), q)
            p.setPen(QColor('#8A96AA'))
            p.drawText(QRectF(q.x() - 16, lb.y() + 3, 32, 14), Qt.AlignmentFlag.AlignCenter, f'{i * step:g}')
        for i in range(int(m.depth / step) + 1):
            q = to_screen(0, i * step)
            p.setPen(QPen(QColor('#EEF1F7'), 1))
            p.drawLine(q, QPointF(rt.x(), q.y()))
            p.setPen(QColor('#8A96AA'))
            p.drawText(QRectF(lb.x() - 28, q.y() - 7, 22, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f'{i * step:g}')

        p.setPen(QPen(QColor('#B9C5D9'), 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(room)

        # Tag screen position (real fused pose if fresh, else None)
        tag_pt = None
        tag_z = None
        if r and r.pose and pose_ok:
            tag_pt = to_screen(r.pose.x, r.pose.y)
            tag_z = r.pose.z
        elif r:
            tag_z = UWB_REFERENCE_HEIGHT

        # Clip circles softly to the map panel region so large ranges stay tidy
        p.save()
        p.setClipRect(QRectF(6, map_top, self.width() - 12, map_bottom - map_top))
        for aid, xyz in sorted(m.anchors.items()):
            rec = self.readings.get(aid)
            if not rec:
                continue
            apt = to_screen(xyz[0], xyz[1])
            d = rec['metres']
            # Project slant range to horizontal radius when tag Z is known
            if tag_z is not None:
                dz = tag_z - xyz[2]
                r_xy = math.sqrt(max(0.0, d * d - dz * dz))
            else:
                r_xy = d
            rad_px = r_xy * scale
            color = QColor('#285CE6' if rec['fresh'] else '#A8B3C5')
            c_ring = QColor(color)
            c_ring.setAlpha(70 if rec['fresh'] else 40)
            p.setPen(QPen(c_ring, 1.2, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if 3.0 <= rad_px <= 1500.0:
                p.drawEllipse(apt, rad_px, rad_px)
            if tag_pt is not None:
                c_line = QColor('#21724D' if rec['fresh'] else '#9AA5B5')
                p.setPen(QPen(c_line, 1.6 if rec['fresh'] else 1.0, Qt.PenStyle.SolidLine if rec['fresh'] else Qt.PenStyle.DotLine))
                p.drawLine(apt, tag_pt)
                mid = QPointF((apt.x() + tag_pt.x()) * 0.5, (apt.y() + tag_pt.y()) * 0.5)
                lbl = f'{d:.2f}m'
                tw = p.fontMetrics().horizontalAdvance(lbl) + 8
                pill = QRectF(mid.x() - tw / 2.0, mid.y() - 8, tw, 16)
                p.setPen(QPen(QColor('#DCE5F0'), 1))
                p.setBrush(QColor(255, 255, 255, 235))
                p.drawRoundedRect(pill, 4, 4)
                p.setPen(c_line)
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, lbl)
        p.restore()

        # Draw anchors
        for aid, xyz in sorted(m.anchors.items()):
            apt = to_screen(xyz[0], xyz[1])
            rec = self.readings.get(aid)
            fresh = bool(rec and rec['fresh'])
            color = QColor('#21724D' if fresh else '#8491A6')
            p.setPen(QPen(color, 1.8))
            p.setBrush(QColor('#EAF7F0' if fresh else 'white'))
            p.drawRoundedRect(QRectF(apt.x() - 5.5, apt.y() - 5.5, 11, 11), 2.5, 2.5)
            right = xyz[0] > m.width * 0.5
            if right:
                tx = apt.x() + 9
            else:
                tx = apt.x() - (54 if abs(apt.x() - lb.x()) < 14 else 38)
            p.setPen(color)
            p.drawText(QRectF(tx, apt.y() - 8, 30, 16),
                       Qt.AlignmentFlag.AlignLeft if right else Qt.AlignmentFlag.AlignRight, f'A{aid}')

        # Draw tag dot
        if tag_pt is not None:
            tag_color = QColor(v.color if v else '#285CE6')
            p.setPen(QPen(QColor('white'), 2))
            p.setBrush(tag_color)
            p.drawEllipse(tag_pt, 7, 7)

        # Say out loud why there is no dot, instead of leaving an empty room with circles.
        if tag is not None and not pose_ok:
            why = diag['reason'] if diag else '等待解算'
            msg = p.fontMetrics().elidedText(f'无定位点：{why}', Qt.TextElideMode.ElideRight,
                                             max(120, int(room.width() - 40)))
            pill_w = min(room.width() - 20, p.fontMetrics().horizontalAdvance(msg) + 20)
            pill = QRectF(room.left() + 10, room.top() + 8, pill_w, 22)
            p.setPen(QPen(QColor('#E7B6BD'), 1))
            p.setBrush(QColor(255, 250, 251, 240))
            p.drawRoundedRect(pill, 5, 5)
            p.setPen(QColor('#A92F40'))
            p.drawText(pill.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, msg)

        # Bottom per-anchor distance bar gauges (works even with 1..2 anchors before 3D fix!)
        y_base = map_bottom + 8.0
        p.setFont(QFont('Microsoft YaHei UI', 8.5, QFont.Weight.DemiBold))
        p.setPen(QColor('#53627A'))
        p.drawText(QRectF(14, y_base, self.width() - 28, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f'当前标签各基站实时斜距（T{tag}）' if tag is not None else '各基站实时斜距')

        all_aids = sorted(set(m.anchors) | set(self.readings))[:6]
        max_dist = max([math.hypot(m.width, m.depth), *(rec['metres'] for rec in self.readings.values()), 1.0])
        p.setFont(QFont('Microsoft YaHei UI', 8.5))
        for idx, aid in enumerate(all_aids):
            ry = y_base + 22.0 + idx * 24.0
            rec = self.readings.get(aid)
            p.setPen(QColor('#182337'))
            p.drawText(QRectF(14, ry, 34, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f'A{aid}')
            bar_x = 52.0
            bar_w = max(80.0, self.width() - 176.0)
            bar_rect = QRectF(bar_x, ry + 3, bar_w, 12)
            p.setPen(QPen(QColor('#E2E8F2'), 1))
            p.setBrush(QColor('#F2F5FA'))
            p.drawRoundedRect(bar_rect, 4, 4)
            if rec:
                frac = max(0.02, min(1.0, rec['metres'] / max_dist))
                fill_color = QColor('#285CE6' if rec['fresh'] else '#A8B3C5')
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill_color)
                p.drawRoundedRect(QRectF(bar_x + 1, ry + 4, (bar_w - 2) * frac, 10), 3, 3)
                status = f'{rec["metres"]:.3f} m' if rec['fresh'] else f'{rec["metres"]:.3f} m 过期'
                p.setPen(QColor('#21724D' if rec['fresh'] else '#A92F40'))
            else:
                status = '无测距数据'
                p.setPen(QColor('#8A96AA'))
            p.drawText(QRectF(bar_x + bar_w + 10, ry, 106, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, status)
        p.end()


class DistanceView(QWidget):
    """Top-level Tag <-> Anchor distance monitoring page."""

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self._selected_tag = None
        self._cached_rows = []
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        # Toolbar card
        bar_frame = QFrame()
        bar_frame.setObjectName('panel')
        bar_layout = QHBoxLayout(bar_frame)
        bar_layout.setContentsMargins(18, 12, 18, 12)
        bar_layout.setSpacing(12)

        bar_layout.addWidget(QLabel('标签筛选'))
        self.tag_combo = QComboBox()
        self.tag_combo.setMinimumWidth(155)
        self.tag_combo.currentIndexChanged.connect(self._on_tag_combo)
        bar_layout.addWidget(self.tag_combo)

        bar_layout.addWidget(QLabel('来源'))
        self.source_combo = QComboBox()
        self.source_combo.addItems(['全部来源', '网关转发', 'USB 直连', '仿真'])
        self.source_combo.currentIndexChanged.connect(lambda _: self.refresh(time.monotonic()))
        bar_layout.addWidget(self.source_combo)

        self.pause_btn = QPushButton('暂停刷新')
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._on_pause)
        bar_layout.addWidget(self.pause_btn)

        export_btn = QPushButton('导出距离 CSV')
        export_btn.clicked.connect(self.export_csv)
        bar_layout.addWidget(export_btn)

        bar_layout.addStretch()
        self.summary_label = QLabel('等待 UWB 测距数据…')
        self.summary_label.setObjectName('status')
        bar_layout.addWidget(self.summary_label)
        root.addWidget(bar_frame)

        # Main split: Left (Matrix + Detail table), Right (Visual range link map + gauges)
        split = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(14)

        # Matrix panel
        m_panel = QFrame()
        m_panel.setObjectName('panel')
        mv = QVBoxLayout(m_panel)
        mv.setContentsMargins(18, 16, 18, 16)
        mv.setSpacing(10)
        m_title = QLabel('标签 × 基站 实时斜距矩阵（单位：m）')
        m_title.setObjectName('section')
        mv.addWidget(m_title)
        self.matrix_table = QTableWidget(0, 6)
        self.matrix_table.verticalHeader().hide()
        self.matrix_table.verticalHeader().setDefaultSectionSize(32)
        self.matrix_table.setShowGrid(False)
        self.matrix_table.setAlternatingRowColors(True)
        self.matrix_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.matrix_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.matrix_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.matrix_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.matrix_table.itemSelectionChanged.connect(self._on_matrix_select)
        self.matrix_table.setMinimumHeight(170)
        mv.addWidget(self.matrix_table, 1)
        self.matrix_empty = QLabel('尚无标签测距数据。连接网关并开启 UWB 基站/标签（信道 1），或打开示例仿真即可查看。')
        self.matrix_empty.setObjectName('muted')
        self.matrix_empty.setWordWrap(True)
        mv.addWidget(self.matrix_empty)
        lv.addWidget(m_panel, 1)

        # Position diagnosis panel: why a tag has circles but no dot.
        p_panel = QFrame()
        p_panel.setObjectName('panel')
        p_panel.setMinimumHeight(180)
        pv = QVBoxLayout(p_panel)
        pv.setContentsMargins(18, 12, 18, 12)
        pv.setSpacing(6)
        p_title = QLabel('定位解算状态 · 为什么没有点')
        p_title.setObjectName('section')
        pv.addWidget(p_title)
        self.position_table = QTableWidget(0, 7)
        self.position_table.setHorizontalHeaderLabels(
            ['标签 / 蝴蝶', '遥测锚点', '新鲜基站', '有效距离', '解算', '高度', '判据 / 原因'])
        self.position_table.verticalHeader().hide()
        self.position_table.verticalHeader().setDefaultSectionSize(26)
        self.position_table.setShowGrid(False)
        self.position_table.setAlternatingRowColors(True)
        self.position_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.position_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.position_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.position_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.position_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.position_table.setMinimumHeight(110)
        self.position_table.setMaximumHeight(240)
        pv.addWidget(self.position_table)
        lv.addWidget(p_panel)

        # Detail panel
        d_panel = QFrame()
        d_panel.setObjectName('panel')
        dv = QVBoxLayout(d_panel)
        dv.setContentsMargins(18, 16, 18, 16)
        dv.setSpacing(10)
        d_title = QLabel('标签到各基站测距明细')
        d_title.setObjectName('section')
        dv.addWidget(d_title)
        self.detail_table = QTableWidget(0, 7)
        self.detail_table.setHorizontalHeaderLabels(['标签', '基站', '斜距 / m', '周期', '数据年龄', '状态', '来源'])
        self.detail_table.verticalHeader().hide()
        self.detail_table.verticalHeader().setDefaultSectionSize(38)
        self.detail_table.setShowGrid(False)
        self.detail_table.setAlternatingRowColors(True)
        self.detail_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.detail_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.detail_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.detail_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.detail_table.setMinimumHeight(160)
        dv.addWidget(self.detail_table, 1)
        lv.addWidget(d_panel, 1)

        split.addWidget(left)

        # Right panel: Visual diagram
        r_panel = QFrame()
        r_panel.setObjectName('panel')
        rv = QVBoxLayout(r_panel)
        rv.setContentsMargins(18, 16, 18, 16)
        rv.setSpacing(10)
        r_title = QLabel('空间测距连线与斜距指示')
        r_title.setObjectName('section')
        rv.addWidget(r_title)
        self.diagram = RangeLinkDiagram(self.service)
        rv.addWidget(self.diagram, 1)
        hint = QLabel('选中左侧任意标签行可切换查看该标签到各基站的连线与距离圆；绿色为有效期内新鲜测距，灰色/红色为已过期。')
        hint.setObjectName('muted')
        hint.setWordWrap(True)
        rv.addWidget(hint)
        split.addWidget(r_panel)

        split.setStretchFactor(0, 11)
        split.setStretchFactor(1, 9)
        root.addWidget(split, 1)

    def _on_pause(self, paused):
        self.pause_btn.setText('继续刷新' if paused else '暂停刷新')
        if not paused:
            self.refresh(time.monotonic())

    def _on_tag_combo(self):
        data = self.tag_combo.currentData()
        if data is not None:
            self._selected_tag = data
        self.refresh(time.monotonic())

    def _on_matrix_select(self):
        row = self.matrix_table.currentRow()
        if row >= 0:
            item = self.matrix_table.item(row, 0)
            if item is not None:
                self._selected_tag = item.data(Qt.ItemDataRole.UserRole)
                self._update_diagram_and_details(time.monotonic())

    def _collect_latest(self, now):
        """Merge latest readings per (tag, anchor) across selected source (preferring freshest)."""
        source_filter = self.source_combo.currentText()
        ttl = self.service.mission.range_ttl
        latest_by_pair = {}  # (tag, anchor) -> record dict
        for r in self.service.uwb.latest.values():
            if source_filter != '全部来源' and r['source'] != source_filter:
                continue
            if r['tag'] is None or r['anchor'] is None or r['metres'] is None:
                continue
            key = (r['tag'], r['anchor'])
            old = latest_by_pair.get(key)
            if old is None or r['stamp'] > old['stamp']:
                age = max(0.0, now - r['stamp'])
                latest_by_pair[key] = dict(
                    tag=r['tag'],
                    anchor=r['anchor'],
                    metres=r['metres'],
                    cycle=r['cycle'],
                    stamp=r['stamp'],
                    time=r['time'],
                    age=age,
                    fresh=age <= ttl,
                    source=r['source'],
                )
        # Also include inventory ranges if any arrived outside UwbMonitor (e.g. unit-injected)
        if source_filter == '全部来源':
            for aid, ev in self.service.inventory.anchors.items():
                for tag, (dist, cycle, stamp) in ev.ranges.items():
                    key = (tag, aid)
                    old = latest_by_pair.get(key)
                    if old is None or stamp > old['stamp']:
                        age = max(0.0, now - stamp)
                        latest_by_pair[key] = dict(
                            tag=tag, anchor=aid, metres=dist, cycle=cycle,
                            stamp=stamp, time=time.time(), age=age,
                            fresh=age <= ttl, source='无线测距',
                        )
        return latest_by_pair

    def refresh(self, now=None):
        if self.pause_btn.isChecked():
            return
        now = time.monotonic() if now is None else now
        self._latest = self._collect_latest(now)
        m = self.service.mission

        all_tags = sorted({v.tag for v in m.vehicles} | {t for t, _ in self._latest})
        all_anchors = sorted(set(m.anchors) | {a for _, a in self._latest})
        tag_names = {v.tag: v.name for v in m.vehicles}

        # Sync tag filter combo cleanly
        combo_items = [(None, '全部标签')] + [
            (t, f'T{t} · {tag_names[t]}' if t in tag_names else f'T{t} · 未绑定') for t in all_tags
        ]
        current_items = [(self.tag_combo.itemData(i), self.tag_combo.itemText(i)) for i in range(self.tag_combo.count())]
        if current_items != combo_items:
            cur = self.tag_combo.currentData()
            self.tag_combo.blockSignals(True)
            self.tag_combo.clear()
            for data, text in combo_items:
                self.tag_combo.addItem(text, data)
            idx = self.tag_combo.findData(cur)
            self.tag_combo.setCurrentIndex(max(0, idx))
            self.tag_combo.blockSignals(False)

        filter_tag = self.tag_combo.currentData()
        visible_tags = [t for t in all_tags if filter_tag is None or t == filter_tag]
        fresh_count_by_tag = {
            t: sum(1 for a in all_anchors if (t, a) in self._latest and self._latest[(t, a)]['fresh'])
            for t in all_tags
        }
        diagnoses = {t: diagnose_tag(self.service, t, fresh_count_by_tag[t], now) for t in all_tags}

        # Populate Tag x Anchor matrix
        headers = ['标签 / 蝴蝶', '新鲜基站'] + [f'A{a} / m' for a in all_anchors]
        self.matrix_table.setUpdatesEnabled(False)
        self.matrix_table.blockSignals(True)
        if self.matrix_table.columnCount() != len(headers):
            self.matrix_table.setColumnCount(len(headers))
        self.matrix_table.setHorizontalHeaderLabels(headers)
        self.matrix_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.matrix_table.setRowCount(len(visible_tags))

        fresh_total = 0
        active_tags = 0
        for i, tag in enumerate(visible_tags):
            fresh_count = fresh_count_by_tag[tag]
            if fresh_count > 0:
                active_tags += 1
            fresh_total += fresh_count
            label_text = f'T{tag} · {tag_names[tag]}' if tag in tag_names else f'T{tag} · 未绑定'
            row_vals = [(label_text, '#182337', '')]
            cov_color = '#21724D' if fresh_count >= 3 else '#B36B00' if fresh_count > 0 else '#8A96AA'
            row_vals.append((f'{fresh_count}/{len(all_anchors)}', cov_color, ''))
            for aid in all_anchors:
                rec = self._latest.get((tag, aid))
                if rec:
                    txt = f'{rec["metres"]:.3f}' if rec['fresh'] else f'{rec["metres"]:.3f} 过期'
                    col = '#21724D' if rec['fresh'] else '#A92F40'
                    tip = f'标签 T{tag} → 基站 A{aid}\n斜距：{rec["metres"]:.3f} m\n周期：{rec["cycle"]}\n年龄：{rec["age"]:.1f} s\n来源：{rec["source"]}'
                else:
                    txt, col, tip = '—', '#8A96AA', f'尚无 T{tag} 到 A{aid} 的测距'
                row_vals.append((txt, col, tip))
            for j, (txt, col, tip) in enumerate(row_vals):
                item = self.matrix_table.item(i, j)
                if item is None:
                    item = QTableWidgetItem()
                    self.matrix_table.setItem(i, j, item)
                if item.text() != txt:
                    item.setText(txt)
                item.setForeground(QColor(col))
                item.setData(Qt.ItemDataRole.UserRole, tag)
                if tip:
                    item.setToolTip(tip)
                if j >= 1:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if tag == self._selected_tag:
                self.matrix_table.selectRow(i)
        self.matrix_table.blockSignals(False)
        self.matrix_table.setUpdatesEnabled(True)
        self.matrix_empty.setVisible(len(visible_tags) == 0)

        # Per-tag position verdicts: anchor count, valid distances, solve result and rejection gate.
        self.position_table.setUpdatesEnabled(False)
        self.position_table.setRowCount(len(visible_tags))
        self.position_table.setFixedHeight(min(230, 50 + 26 * max(1, len(visible_tags))))
        for i, tag in enumerate(visible_tags):
            d = diagnoses[tag]
            v, r = d['vehicle'], d['runtime']
            label_text = f'T{tag} · {tag_names[tag]}' if tag in tag_names else f'T{tag} · 未绑定'
            fresh = d['fresh']
            cov_color = '#21724D' if fresh >= 3 else '#B36B00' if fresh > 0 else '#8A96AA'
            verdict_color = ('#21724D' if d['pose_ok'] else
                             '#A92F40' if v is not None else '#8A96AA')
            reason_color = '#21724D' if d['pose_ok'] else ('#B36B00' if v is None else '#A92F40')
            tip = (f'遥测锚点数：{r.uwb_anchor_count}（uwb_valid={r.uwb_valid}）\n' if r else '')
            tip += f'有效期内测距：{fresh} 条'
            if r is not None:
                tip += f'\n已收到距离：{len(r.ranges)} 个基站'
            vals = [
                (label_text, '#182337', ''),
                (d['telemetry'], '#627087', tip),
                (f'{fresh}/{len(all_anchors)}', cov_color, tip),
                (str(fresh), cov_color, tip),
                (d['verdict'], verdict_color, ''),
                (d['height'], '#627087', ''),
                (d['reason'], reason_color, d['reason']),
            ]
            for j, (txt, col, cell_tip) in enumerate(vals):
                item = self.position_table.item(i, j)
                if item is None:
                    item = QTableWidgetItem()
                    self.position_table.setItem(i, j, item)
                if item.text() != txt:
                    item.setText(txt)
                item.setForeground(QColor(col))
                item.setData(Qt.ItemDataRole.UserRole, tag)
                item.setToolTip(cell_tip)
                if j >= 1:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.position_table.setUpdatesEnabled(True)

        if self._selected_tag not in visible_tags:
            self._selected_tag = visible_tags[0] if visible_tags else None
            if self._selected_tag is not None:
                self.matrix_table.blockSignals(True)
                self.matrix_table.selectRow(0)
                self.matrix_table.blockSignals(False)

        located = sum(1 for t in visible_tags if diagnoses[t]['pose_ok'])
        self.summary_label.setText(
            f'{self.service.mode} · 标签 {active_tags}/{len(all_tags)} · 基站 {len(all_anchors)} · '
            f'新鲜测距 {fresh_total} 组 · 已定位 {located}/{len(visible_tags)}'
        )
        self._update_diagram_and_details(now)

    def _update_diagram_and_details(self, now):
        latest = getattr(self, '_latest', {})
        filter_tag = self.tag_combo.currentData()
        detail_rows = [
            rec for (t, a), rec in sorted(latest.items())
            if filter_tag is None or t == filter_tag
        ]
        self._cached_rows = detail_rows

        self.detail_table.setUpdatesEnabled(False)
        self.detail_table.setRowCount(len(detail_rows))
        for i, rec in enumerate(detail_rows):
            vals = [
                f'T{rec["tag"]}',
                f'A{rec["anchor"]}',
                f'{rec["metres"]:.3f}',
                str(rec['cycle']),
                f'{rec["age"]:.1f} s',
                '新鲜' if rec['fresh'] else '已过期',
                rec['source'],
            ]
            for j, val in enumerate(vals):
                item = self.detail_table.item(i, j)
                if item is None:
                    item = QTableWidgetItem()
                    self.detail_table.setItem(i, j, item)
                if item.text() != val:
                    item.setText(val)
                if j == 5:
                    item.setForeground(QColor('#21724D' if rec['fresh'] else '#A92F40'))
                elif j == 2:
                    item.setForeground(QColor('#182337' if rec['fresh'] else '#8A96AA'))
                else:
                    item.setForeground(QColor('#627087'))
        self.detail_table.setUpdatesEnabled(True)

        # Feed visual diagram for currently selected tag
        target_tag = filter_tag if filter_tag is not None else self._selected_tag
        tag_readings = {
            a: rec for (t, a), rec in latest.items() if t == target_tag
        } if target_tag is not None else {}
        self.diagram.set_state(target_tag, tag_readings)

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, '导出标签-基站距离', 'tag_anchor_distances.csv', 'CSV (*.csv)')
        if not path:
            return
        try:
            with Path(path).open('w', encoding='utf-8-sig', newline='') as f:
                fields = ['tag', 'anchor', 'metres', 'cycle', 'age', 'fresh', 'source']
                writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
                writer.writeheader()
                writer.writerows(self._cached_rows)
        except OSError as exc:
            QMessageBox.warning(self, '导出失败', str(exc))
