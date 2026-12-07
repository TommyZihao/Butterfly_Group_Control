"""Native UWB data inspector. Pausing display never pauses reception or flight."""
import csv
import json
import time
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QComboBox, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QPlainTextEdit, QSplitter, QFileDialog, QMessageBox)


class UwbView(QWidget):
    def __init__(self, service):
        super().__init__()
        self.service = service
        self.snapshot = []
        self.signature = None
        layout = QVBoxLayout(self);layout.setContentsMargins(18,18,18,18);layout.setSpacing(12)
        filters = QHBoxLayout()
        self.tag = QLineEdit();self.tag.setPlaceholderText('全部标签');self.tag.setValidator(QIntValidator(0,255,self));self.tag.setMaximumWidth(110)
        self.anchor = QLineEdit();self.anchor.setPlaceholderText('全部基站');self.anchor.setValidator(QIntValidator(0,44,self));self.anchor.setMaximumWidth(110)
        self.source = QComboBox();self.source.addItems(['全部来源','网关转发','USB 直连','仿真'])
        for title, widget in (('标签 ID',self.tag),('基站 ID',self.anchor),('来源',self.source)):
            filters.addWidget(QLabel(title));filters.addWidget(widget)
        filters.addStretch();layout.addLayout(filters)
        controls=QHBoxLayout();self.pause=QPushButton('暂停显示');self.pause.setCheckable(True)
        self.pause.toggled.connect(self.pause_changed);controls.addWidget(self.pause)
        export_csv=QPushButton('导出测距 CSV');export_csv.clicked.connect(self.export_csv);controls.addWidget(export_csv)
        export_raw=QPushButton('导出原始数据');export_raw.clicked.connect(self.export_raw);controls.addWidget(export_raw)
        controls.addStretch();layout.addLayout(controls)
        self.summary=QLabel();self.summary.setObjectName('muted');self.summary.setWordWrap(True);layout.addWidget(self.summary)
        split=QSplitter(Qt.Orientation.Vertical)
        self.distances=QTableWidget(0,7);self.distances.setHorizontalHeaderLabels(['标签','基站','斜距 / m','周期','数据年龄','状态','来源'])
        self.distances.verticalHeader().hide();self.distances.verticalHeader().setDefaultSectionSize(40)
        self.distances.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.distances.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.distances.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.distances.setAlternatingRowColors(True);self.distances.setShowGrid(False);self.distances.setMinimumHeight(150)
        split.addWidget(self.distances)
        raw_box=QWidget();raw_layout=QVBoxLayout(raw_box);raw_layout.setContentsMargins(0,8,0,0)
        raw_layout.addWidget(QLabel('接收原始输出 · 保留最近 1000 条（含未识别载荷）'))
        self.raw=QPlainTextEdit();self.raw.setReadOnly(True);self.raw.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap);self.raw.setMinimumHeight(110)
        raw_layout.addWidget(self.raw);split.addWidget(raw_box);split.setStretchFactor(0,3);split.setStretchFactor(1,2);layout.addWidget(split,1)
        note=QLabel('M 为标签到基站的 UWB 斜距，不是坐标。RSSI 为 ESP-NOW 信号强度；重复报文不刷新测距年龄。筛选 ID 时，未识别载荷不进入结果。')
        note.setWordWrap(True);note.setObjectName('muted');layout.addWidget(note)

    def pause_changed(self, paused):
        self.pause.setText('继续显示' if paused else '暂停显示')
        self.signature=None
        if paused:self.summary.setText(self.summary.text()+' · 已暂停显示，后台接收继续')
        else:self.refresh(time.monotonic())

    def refresh(self, now):
        monitor=self.service.uwb
        # Switching real/demo sessions always discards the previous displayed snapshot.
        if getattr(self,'monitor',None) is not monitor:
            self.monitor=monitor;self.pause.setChecked(False);self.signature=None
        if self.pause.isChecked():return
        def selected_id(widget):
            try:return int(widget.text()) if widget.text() else None
            except ValueError:return -1
        tag=selected_id(self.tag)
        anchor=selected_id(self.anchor)
        source=self.source.currentText()
        self.snapshot=monitor.filtered(tag,anchor,source)
        latest=monitor.filtered(tag,anchor,source,latest=True)
        self.distances.setRowCount(len(latest))
        for i,r in enumerate(latest):
            age=max(0,now-r['stamp'])
            values=[f'T{r["tag"]}',f'A{r["anchor"]}',f'{r["metres"]:.3f}',r['cycle'],f'{age:.1f} s',
                    '新鲜' if age<=self.service.mission.range_ttl else '已过期',r['source']]
            for j,value in enumerate(values):
                item=self.distances.item(i,j)
                if item is None:item=QTableWidgetItem();self.distances.setItem(i,j,item)
                item.setText(str(value));item.setToolTip(f'接收端来源：{r["address"] or "未提供"}\n'+r['text'])
        samples=sum(r['metres'] is not None for r in self.snapshot)
        self.summary.setText(f'{self.service.mode}数据 · 当前筛选 {len(latest)} 组测距，缓存 {samples} 条测距 / {len(self.snapshot)} 条输出。'
                             if latest else f'{self.service.mode}数据 · 当前筛选尚无有效 UWB 测距。请查看下方原始输出；无线收包计数也包含其他数据。')
        signature=(id(monitor),monitor.sequence,tag,anchor,source)
        if signature!=self.signature:
            self.signature=signature
            scrollbar=self.raw.verticalScrollBar();bottom=scrollbar.value()>=scrollbar.maximum()-2;position=scrollbar.value()
            lines=[]
            for r in self.snapshot:
                stamp=time.strftime('%H:%M:%S',time.localtime(r['time']))+f'.{int(r["time"]*1000)%1000:03d}'
                signal=f' RSSI={r["rssi"]} dBm' if r['rssi'] is not None else ''
                body=r['text'] if '\ufffd' not in r['text'] and all(c.isprintable() or c in '\r\n\t' for c in r['text']) else 'HEX '+r['hex']
                lines.append(f'[{stamp}] {r["source"]} {r["address"]}{signal} [{r["kind"]}]\n{body}')
            self.raw.setPlainText('\n'.join(lines))
            scrollbar.setValue(scrollbar.maximum() if bottom else position)

    def export_csv(self):
        path,_=QFileDialog.getSaveFileName(self,'导出当前筛选的测距缓存','uwb_ranges.csv','CSV (*.csv)')
        if path:
            try:
                with Path(path).open('w',encoding='utf-8-sig',newline='') as f:
                    fields=['time','source','address','tag','anchor','metres','cycle','rssi','kind','text']
                    writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');writer.writeheader()
                    writer.writerows(r for r in self.snapshot if r['metres'] is not None)
            except OSError as exc:QMessageBox.warning(self,'导出失败',str(exc))

    def export_raw(self):
        path,_=QFileDialog.getSaveFileName(self,'导出当前筛选的原始输出','uwb_received.jsonl','JSON Lines (*.jsonl)')
        if path:
            try:Path(path).write_text('\n'.join(json.dumps(r,ensure_ascii=False) for r in self.snapshot),encoding='utf-8')
            except OSError as exc:QMessageBox.warning(self,'导出失败',str(exc))
