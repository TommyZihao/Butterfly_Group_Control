"""Chinese desktop ground station. No serial port is opened at startup."""
import argparse
import copy
import json
import math
from pathlib import Path
import queue
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from flight import Fleet
from links import SerialLink, HeightLink, Simulator
from map_view import MissionMap
from model import demo_mission, Mission, Vehicle, Waypoint, save_mission, load_mission
from protocol import BROADCAST, Stick

HERE = Path(__file__).resolve().parent
PALETTE = dict(bg='#EDF3F6', paper='#FFFFFF', ink='#173B4B', muted='#536C79',
               accent='#007681', select='#D7EEF0', bad='#AC3239')


class ScrollColumn(ttk.Frame):
    def __init__(self, master, width):
        super().__init__(master)
        self.canvas = tk.Canvas(self, width=width, highlightthickness=0, bg=PALETTE['bg'])
        scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.content = ttk.Frame(self.canvas)
        window = self.canvas.create_window((0, 0), window=self.content, anchor='nw')
        self.content.bind('<Configure>', lambda e: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>', lambda e: self.canvas.itemconfigure(window, width=e.width))
        self.canvas.bind('<MouseWheel>', lambda e: self.canvas.yview_scroll(-int(e.delta/120), 'units'))


class Station:
    def __init__(self, root, mission=None):
        self.root = root
        self.root.title('ButterVox蝶舞集群 · 多蝴蝶航线控制')
        self.root.geometry(f'{min(1480, root.winfo_screenwidth()-80)}x{min(900, root.winfo_screenheight()-100)}')
        self.root.minsize(1140, 740)
        self.mission = mission or demo_mission()
        self.fleet = Fleet(self.mission)
        self.selected = self.mission.vehicles[0].number
        self.serial = self.sim = self.height_link = None
        self.connected = False
        self.pending_start = None
        self.pair_until = self.pair_due = 0
        self.last_hello = -1e9
        self.manual_until = {}
        self.events = queue.Queue(maxsize=3000)
        self.last_tick = time.monotonic()
        self.last_draw = 0
        self.tx_ok = self.tx_fail = self.rx_count = 0
        self.path = None
        self.closed = False
        self._style()
        self._build()
        self.refresh_fleet()
        self.refresh_route()
        self.refresh_ports()
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.bind('<F8>', lambda e: self.stop_all())
        self.root.bind('<Control-s>', lambda e: self.save())
        self.tick()
        self.log('示例航线已载入。选择“仿真”并连接，可先验证规划与跟随。')

    def clock(self):
        return time.monotonic()

    def _style(self):
        self.root.configure(bg=PALETTE['bg'])
        self.root.option_add('*Font', ('Microsoft YaHei UI', 10))
        s = ttk.Style(self.root)
        s.theme_use('clam')
        s.configure('.', font=('Microsoft YaHei UI', 10), foreground=PALETTE['ink'])
        s.configure('TFrame', background=PALETTE['bg'])
        s.configure('Paper.TFrame', background='white')
        s.configure('TLabel', background=PALETTE['bg'], foreground=PALETTE['ink'])
        s.configure('Paper.TLabel', background='white')
        s.configure('Muted.TLabel', background=PALETTE['bg'], foreground=PALETTE['muted'], font=('Microsoft YaHei UI', 9))
        s.configure('Title.TLabel', font=('Microsoft YaHei UI', 19, 'bold'))
        s.configure('TButton', padding=(10, 7), background='white', bordercolor='#B9CDD5')
        s.map('TButton', background=[('active', '#E1EFF1'), ('disabled', '#E9EEF0')], foreground=[('disabled', '#6F8088')])
        s.configure('Primary.TButton', background=PALETTE['accent'], foreground='white', bordercolor=PALETTE['accent'])
        s.map('Primary.TButton', background=[('active', '#00636D'), ('disabled', '#A8BDBF')])
        s.configure('Stop.TButton', background=PALETTE['bad'], foreground='white', bordercolor=PALETTE['bad'])
        s.map('Stop.TButton', background=[('active', '#8B272E')])
        s.configure('TCheckbutton', background=PALETTE['bg'])
        s.configure('Treeview', background='white', fieldbackground='white', rowheight=31,
                    borderwidth=0, font=('Microsoft YaHei UI', 9))
        s.configure('Treeview.Heading', background='#E4EDF1', font=('Microsoft YaHei UI', 9, 'bold'), padding=6)
        s.map('Treeview', background=[('selected', PALETTE['select'])], foreground=[('selected', PALETTE['ink'])])
        s.configure('TLabelframe', background=PALETTE['bg'], bordercolor='#CDDBE0')
        s.configure('TLabelframe.Label', background=PALETTE['bg'], font=('Microsoft YaHei UI', 10, 'bold'))

    def _build(self):
        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill='both', expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)
        title = ttk.Frame(outer)
        title.grid(row=0, column=0, sticky='ew', pady=(0, 12))
        ttk.Label(title, text='ButterVox蝶舞集群', style='Title.TLabel').pack(side='left')
        ttk.Label(title, text='多蝴蝶航线控制', style='Muted.TLabel').pack(side='left', padx=14, pady=(7, 0))
        self.link_var = tk.StringVar(value='未连接 · 无控制输出')
        ttk.Label(title, textvariable=self.link_var).pack(side='right')
        ttk.Button(title, text='停止全部扑翼 · F8', style='Stop.TButton', command=self.stop_all).pack(side='right', padx=18)
        connect = ttk.Frame(outer)
        connect.grid(row=1, column=0, sticky='ew', pady=(0, 12))
        self.mode_var = tk.StringVar(value='仿真')
        self.mode = ttk.Combobox(connect, textvariable=self.mode_var, values=('仿真', '实机串口'), state='readonly', width=11)
        self.mode.pack(side='left', padx=(0, 8))
        self.port_var = tk.StringVar()
        self.port_combo = ttk.Combobox(connect, textvariable=self.port_var, width=13)
        self.port_combo.pack(side='left', padx=(0, 6))
        ttk.Button(connect, text='刷新串口', command=self.refresh_ports).pack(side='left', padx=(0, 8))
        self.baud_var = tk.StringVar(value='921600')
        ttk.Combobox(connect, textvariable=self.baud_var, values=('115200', '460800', '921600'), width=9, state='readonly').pack(side='left')
        self.connect_button = ttk.Button(connect, text='连接', command=self.connect, style='Primary.TButton')
        self.connect_button.pack(side='left', padx=8)
        ttk.Button(connect, text='场地与基站', command=self.scene_dialog).pack(side='left', padx=(12, 6))
        ttk.Button(connect, text='蝴蝶与标签', command=self.vehicles_dialog).pack(side='left')
        ttk.Button(connect, text='打开任务', command=self.open).pack(side='right', padx=(6, 0))
        ttk.Button(connect, text='保存任务', command=self.save).pack(side='right')

        body = ttk.Panedwindow(outer, orient='horizontal')
        body.grid(row=2, column=0, sticky='nsew')
        left_scroll = ScrollColumn(body, 235)
        left = left_scroll.content
        body.add(left_scroll, weight=0)
        center = ttk.Frame(body)
        body.add(center, weight=1)
        right_scroll = ScrollColumn(body, 290)
        right = right_scroll.content
        body.add(right_scroll, weight=0)

        ttk.Label(left, text='机队', font=('Microsoft YaHei UI', 12, 'bold')).pack(anchor='w', pady=(0, 8))
        fleet_table = ttk.Frame(left)
        fleet_table.pack(fill='x')
        self.fleet_tree = ttk.Treeview(fleet_table, columns=('name', 'state'), show='headings', height=5, selectmode='browse')
        self.fleet_tree.heading('name', text='蝴蝶 / 标签')
        self.fleet_tree.heading('state', text='状态')
        self.fleet_tree.column('name', width=130, stretch=True)
        self.fleet_tree.column('state', width=90, stretch=True)
        fleet_scroll = ttk.Scrollbar(fleet_table, orient='vertical', command=self.fleet_tree.yview)
        self.fleet_tree.configure(yscrollcommand=fleet_scroll.set)
        fleet_scroll.pack(side='right', fill='y')
        self.fleet_tree.pack(side='left', fill='both', expand=True)
        self.fleet_tree.bind('<<TreeviewSelect>>', self.select_vehicle)
        self.selected_info = tk.StringVar()
        ttk.Label(left, textvariable=self.selected_info, justify='left', wraplength=235).pack(fill='x', pady=12)
        self.reason_var = tk.StringVar(value='等待定位输入')
        ttk.Label(left, textvariable=self.reason_var, wraplength=235, foreground='#80531D').pack(fill='x', pady=(0, 12))
        ttk.Separator(left).pack(fill='x', pady=8)
        ttk.Label(left, text='机队操作', font=('Microsoft YaHei UI', 11, 'bold')).pack(anchor='w', pady=(4, 8))
        ttk.Button(left, text='执行全部航线', style='Primary.TButton', command=lambda: self.start_routes(self.numbers())).pack(fill='x', pady=3)
        ttk.Button(left, text='退出全部航线', command=lambda: self.pause(self.numbers())).pack(fill='x', pady=3)
        ttk.Button(left, text='停止全部扑翼 · F8', style='Stop.TButton', command=self.stop_all).pack(fill='x', pady=3)
        ttk.Label(left, text='停止会清除解锁位；飞行中会停翅。\n退出航线只回中，请人工接管。', style='Muted.TLabel', wraplength=235).pack(anchor='w', pady=(8, 16))
        ttk.Button(left, text='打开 30 秒配对窗口', command=self.pair).pack(fill='x', pady=3)
        ttk.Button(left, text='气压计接口 / UDP', command=self.height_dialog).pack(fill='x', pady=3)
        self.height_var = tk.StringVar(value='气压计接口未开启')
        ttk.Label(left, textvariable=self.height_var, style='Muted.TLabel', wraplength=235).pack(anchor='w', pady=8)

        mapbar = ttk.Frame(center, padding=(10, 0, 8, 8))
        mapbar.pack(fill='x')
        ttk.Label(mapbar, text='航线地图', font=('Microsoft YaHei UI', 12, 'bold')).pack(side='left')
        self.edit_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(mapbar, text='编辑航点', variable=self.edit_var).pack(side='left', padx=12)
        ttk.Button(mapbar, text='适应场地', command=lambda: self.map.fit()).pack(side='right')
        self.map = MissionMap(center, self)
        self.map.pack(fill='both', expand=True, padx=(10, 0))
        mapfoot = ttk.Frame(center, padding=(10, 8, 0, 2))
        mapfoot.pack(fill='x')
        self.cursor_var = tk.StringVar(value='X —    Y —')
        ttk.Label(mapfoot, textvariable=self.cursor_var, style='Muted.TLabel').pack(side='left')
        ttk.Label(mapfoot, text='点击添加 · 拖动航点 · 右键删除 · 滚轮缩放', style='Muted.TLabel').pack(anchor='e', pady=(20, 0))

        self.route_title = tk.StringVar()
        ttk.Label(right, textvariable=self.route_title, font=('Microsoft YaHei UI', 12, 'bold')).pack(anchor='w', pady=(0, 8))
        routebar = ttk.Frame(right)
        routebar.pack(fill='x', pady=(0, 8))
        ttk.Label(routebar, text='新增高度 m').pack(side='left')
        self.z_var = tk.StringVar(value='1.0')
        ttk.Spinbox(routebar, from_=0.3, to=20, increment=0.1, textvariable=self.z_var, width=6).pack(side='right')
        route_table = ttk.Frame(right)
        route_table.pack(fill='both', expand=True)
        self.route_tree = ttk.Treeview(route_table, columns=('index', 'x', 'y', 'z'), show='headings', height=4, selectmode='browse')
        for key, label, width in (('index', '#', 30), ('x', 'X / m', 65), ('y', 'Y / m', 65), ('z', 'Z / m', 65)):
            self.route_tree.heading(key, text=label)
            self.route_tree.column(key, width=width, anchor='center', stretch=True)
        route_scroll = ttk.Scrollbar(route_table, orient='vertical', command=self.route_tree.yview)
        self.route_tree.configure(yscrollcommand=route_scroll.set)
        route_scroll.pack(side='right', fill='y')
        self.route_tree.pack(side='left', fill='both', expand=True)
        self.route_tree.bind('<Double-1>', lambda e: self.edit_point())
        line = ttk.Frame(right)
        line.pack(fill='x', pady=7)
        ttk.Button(line, text='编辑', width=5, command=self.edit_point).pack(side='left', fill='x', expand=True)
        ttk.Button(line, text='删除', width=5, command=self.delete_point).pack(side='left', fill='x', expand=True, padx=4)
        ttk.Button(line, text='撤销末点', width=8, command=self.undo_point).pack(side='left', fill='x', expand=True)
        self.loop_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(right, text='循环航线', variable=self.loop_var, command=self.set_loop).pack(anchor='w')
        ttk.Button(right, text='执行当前航线', command=lambda: self.start_routes([self.selected]), style='Primary.TButton').pack(fill='x', pady=(8, 3))
        ttk.Button(right, text='退出当前航线', command=lambda: self.pause([self.selected])).pack(fill='x', pady=3)
        ttk.Separator(right).pack(fill='x', pady=12)
        ttk.Label(right, text='当前蝴蝶 · 手动控制', font=('Microsoft YaHei UI', 10, 'bold')).pack(anchor='w', pady=(0, 6))
        manual = ttk.Frame(right)
        manual.pack(fill='x')
        for row, actions in enumerate(((('解锁', 'arm'), ('起飞', 'takeoff'), ('停止扑翼', 'stop')),
                                       (('左转', 'left'), ('直飞', 'straight'), ('右转', 'right')),
                                       (('拉高', 'climb'), ('降低', 'dive'), ('开关灯', 'light')))):
            for col, (label, cmd) in enumerate(actions):
                manual.columnconfigure(col, weight=1)
                ttk.Button(manual, text=label, width=6, command=lambda c=cmd: self.manual(c)).grid(row=row, column=col, sticky='ew', padx=2, pady=2)

        bottom = ttk.Frame(outer)
        bottom.grid(row=3, column=0, sticky='ew', pady=(12, 0))
        self.notice_var = tk.StringVar(value='仿真使用合成传感器数据，不代表实机飞行性能。')
        ttk.Label(bottom, textvariable=self.notice_var, wraplength=1050).pack(side='left')
        self.stats_var = tk.StringVar(value='收包 0   发送 0')
        ttk.Label(bottom, textvariable=self.stats_var, style='Muted.TLabel').pack(side='right')
        self.logbox = tk.Text(outer, height=5, bg='white', fg=PALETTE['muted'], relief='flat',
                              highlightthickness=1, highlightbackground='#CDDBE0', font=('Microsoft YaHei UI', 9), state='disabled')
        self.logbox.grid(row=4, column=0, sticky='ew', pady=(8, 0))

    def numbers(self):
        return [v.number for v in self.mission.vehicles]

    def selected_vehicle(self):
        return next((v for v in self.mission.vehicles if v.number == self.selected), None)

    def editable(self):
        return not any(r.running for r in self.fleet.runtime.values()) and self.pending_start is None

    def log(self, text):
        self.notice_var.set(text)
        self.logbox.configure(state='normal')
        self.logbox.insert('end', time.strftime('%H:%M:%S')+'  '+text+'\n')
        if int(self.logbox.index('end-1c').split('.')[0]) > 400:
            self.logbox.delete('1.0', '101.0')
        self.logbox.see('end')
        self.logbox.configure(state='disabled')

    def refresh_ports(self):
        try:
            from serial.tools.list_ports import comports
            ports = sorted(p.device for p in comports())
        except ImportError:
            ports = []
        self.port_combo['values'] = ports
        if ports and not self.port_var.get():
            self.port_var.set(ports[0])

    def refresh_fleet(self):
        self.fleet_tree.delete(*self.fleet_tree.get_children())
        for v in self.mission.vehicles:
            self.fleet_tree.insert('', 'end', iid=str(v.number), values=(f'{v.name} / T{v.tag}', '待连接'))
        self.fleet_tree.selection_set(str(self.selected))

    def select_vehicle(self, event=None):
        selected = self.fleet_tree.selection()
        if selected:
            self.selected = int(selected[0])
            self.refresh_route()

    def refresh_route(self):
        v = self.selected_vehicle()
        if not v:
            return
        self.route_title.set(f'{v.name} · 航点')
        self.loop_var.set(v.loop)
        self.route_tree.delete(*self.route_tree.get_children())
        for i, p in enumerate(v.route):
            self.route_tree.insert('', 'end', iid=str(i), values=(i+1, f'{p.x:.2f}', f'{p.y:.2f}', f'{p.z:.2f}'))
        self.map.draw()

    def add_point(self, x, y):
        if not self.editable():
            return
        try:
            z = float(self.z_var.get())
            if not self.mission.contains(x, y, z):
                raise ValueError('航点需位于虚线边界内，高度需位于可飞行范围内')
            v = self.selected_vehicle()
            if len(v.route) >= 500:
                raise ValueError('每条航线最多 500 个航点')
            v.route.append(Waypoint(round(x, 2), round(y, 2), z))
            self.refresh_route()
        except ValueError as exc:
            self.log(str(exc))

    def delete_point(self):
        selected = self.route_tree.selection()
        if self.editable() and selected:
            self.selected_vehicle().route.pop(int(selected[0]))
            self.refresh_route()

    def undo_point(self):
        if self.editable() and self.selected_vehicle().route:
            self.selected_vehicle().route.pop()
            self.refresh_route()

    def set_loop(self):
        if self.editable():
            self.selected_vehicle().loop = self.loop_var.get()
        else:
            self.loop_var.set(self.selected_vehicle().loop)
        self.map.draw()

    def edit_point(self):
        selected = self.route_tree.selection()
        if not selected or not self.editable():
            return
        p = self.selected_vehicle().route[int(selected[0])]
        dialog = tk.Toplevel(self.root)
        dialog.title('编辑航点')
        dialog.transient(self.root)
        fields = []
        for i, (label, val) in enumerate((('X / m', p.x), ('Y / m', p.y), ('高度 / m', p.z))):
            ttk.Label(dialog, text=label).grid(row=i, column=0, padx=16, pady=10)
            var = tk.StringVar(value=str(val))
            ttk.Entry(dialog, textvariable=var, width=18).grid(row=i, column=1, padx=16)
            fields.append(var)
        def apply():
            try:
                x, y, z = (float(v.get()) for v in fields)
                if not self.mission.contains(x, y, z):
                    raise ValueError('航点超出可飞行边界')
                p.x, p.y, p.z = x, y, z
                self.refresh_route()
                dialog.destroy()
            except ValueError as exc:
                self.log(str(exc))
        ttk.Button(dialog, text='保存航点', command=apply).grid(row=3, columnspan=2, pady=14)

    def connect(self):
        if self.connected or self.serial:
            if any(r.control_active and r.stick.armed for r in self.fleet.runtime.values()):
                self.log('仍有蝴蝶处于解锁状态，请先接管并停止，再断开连接')
                return
            self.disconnect()
            return
        # The previous serial thread has stopped before a new session starts.
        while not self.events.empty():
            try:
                self.events.get_nowait()
            except queue.Empty:
                break
        self.fleet = Fleet(self.mission, demo=self.mode_var.get() == '仿真')
        self.tx_ok = self.tx_fail = self.rx_count = 0
        self.last_hello = -1e9
        self.mode.configure(state='disabled')
        if self.fleet.demo:
            self.sim = Simulator(self.mission)
            self.connected = True
            self.connect_button.configure(text='断开仿真')
            self.link_var.set('仿真已连接 · 合成测距与高度')
            self.log('仿真已连接。执行航线会先模拟起飞，获得运动方向后开始跟随。')
        else:
            if not self.port_var.get():
                self.mode.configure(state='readonly')
                self.log('请选择串口；仅连接不会解锁或起飞')
                return
            self.serial = SerialLink(self.port_var.get(), int(self.baud_var.get()), self.events)
            self.serial.start()
            self.connect_button.configure(text='取消 / 断开')
            self.link_var.set('正在连接，等待 BF-GW/1 握手')

    def disconnect(self):
        self.fleet.pause(self.numbers(), '连接已断开')
        self.pending_start = None
        self.pair_until = 0
        self.sim = None
        self.connected = False
        self.fleet.link_ready = False
        if self.serial:
            self.serial.closed.set()
            self.serial.join(timeout=0.4)
            self.serial = None
        self.mode.configure(state='readonly')
        self.connect_button.configure(text='连接')
        self.link_var.set('未连接 · 无控制输出')

    def ready_control(self, n):
        if not self.connected or not self.fleet.link_ready:
            self.log('控制未启用：请连接仿真或支持 BF-GW/1 的双向网关')
            return False
        if not self.fleet.online(n, self.clock()):
            self.log('该蝴蝶未在线或未绑定到当前网关；请检查 MAC 与配对')
            return False
        return True

    def manual(self, command):
        n, now = self.selected, self.clock()
        if not self.ready_control(n):
            return
        r = self.fleet.runtime[n]
        r.control_active = True
        self.fleet.pause([n], '已切换到手动控制')
        if command == 'stop':
            self.fleet.stop([n])
        elif command == 'arm':
            r.stick.armed = True
            r.state = '已解锁'
        elif command == 'light':
            r.stick.light = not r.stick.light
        elif not r.stick.armed:
            self.log('请先对当前蝴蝶执行解锁')
            return
        elif command == 'takeoff':
            r.takeoff_until = now+0.3
            r.state = '起飞指令'
        elif command in ('left', 'right'):
            sign = -1 if command == 'left' else 1
            r.stick.rx = 2048+sign*1200
            self.manual_until[n] = now+1.0
        elif command in ('climb', 'dive'):
            r.stick.ry = 3200 if command == 'climb' else 900
            self.manual_until[n] = now+1.0
        self.log(f'{self.selected_vehicle().name}：{command}；这是指令发送状态，不是动作完成确认')

    def start_routes(self, numbers):
        if not self.connected:
            self.log('请先连接仿真或实机网关')
            return
        if self.pair_until > self.clock():
            self.log('配对窗口尚未结束，请稍后执行航线')
            return
        for n in numbers:
            self.manual_until.pop(n, None)
        if self.fleet.demo:
            for n in numbers:
                self.fleet.runtime[n].stick.armed = True
                self.fleet.runtime[n].takeoff_until = self.clock()+0.3
            self.pending_start = (list(numbers), self.clock()+1.2)
            self.log('仿真起飞中，等待 UWB 定位与航迹方向…')
        else:
            self._start(numbers)

    def _start(self, numbers):
        try:
            self.fleet.start(numbers, self.clock())
            self.log('航线开始：'+', '.join(self.fleet.vehicle(n).name for n in numbers))
        except ValueError as exc:
            self.log(str(exc))

    def pause(self, numbers):
        self.pending_start = None
        self.fleet.pause(numbers)
        self.log('已退出航线，摇杆回中；不会自动悬停或降落')

    def stop_all(self):
        self.pending_start = None
        self.pair_until = 0
        self.fleet.stop(self.numbers())
        if self.serial and self.fleet.link_ready:
            # Flush older control snapshots before priority stop frames.
            self.serial.controls({v.mac: Stick().pack() for v in self.mission.vehicles}, self.clock())
            for v in self.mission.vehicles:
                self.serial.one_shot(v.mac, Stick().pack())
        self.log('停止全部扑翼：已清除解锁位。此操作不是自动降落。')

    def pair(self):
        if not self.serial or not self.fleet.link_ready:
            self.log('请先连接双向网关；仿真无需配对')
            return
        if any(r.stick.armed for r in self.fleet.runtime.values()):
            self.log('请先停止全部蝴蝶，再打开配对窗口')
            return
        self.pair_until = self.clock()+30
        self.log('配对窗口 30 秒：给目标蝴蝶上电；随后在“蝴蝶与标签”中登记它的 MAC')

    def scene_dialog(self):
        if self.connected or self.serial:
            self.log('请先断开连接再修改场地和基站')
            return
        dialog = tk.Toplevel(self.root)
        dialog.title('场地与基站 · 单位米')
        dialog.transient(self.root)
        dialog.geometry('580x670')
        pane = ttk.Frame(dialog, padding=20)
        pane.pack(fill='both', expand=True)
        fields = {}
        labels = [('width', '场地 X 长度'), ('depth', '场地 Y 长度'), ('ceiling', '最高高度'),
                  ('margin', '边界留量'), ('arrival_radius', '到点半径'), ('min_separation', '机间距离提醒'),
                  ('range_ttl', '测距有效期 / 秒'), ('height_ttl', '高度有效期 / 秒'), ('max_rms', '最大测距残差')]
        grid = ttk.Frame(pane)
        grid.pack(fill='x')
        for i, (key, label) in enumerate(labels):
            ttk.Label(grid, text=label).grid(row=i//2, column=(i%2)*2, sticky='w', pady=6, padx=(0, 8))
            var = tk.StringVar(value=str(getattr(self.mission, key)))
            fields[key] = var
            ttk.Entry(grid, textvariable=var, width=9).grid(row=i//2, column=(i%2)*2+1, padx=(0, 18))
        ttk.Label(pane, text='基站坐标：每行 ID, X, Y, Z', font=('Microsoft YaHei UI', 10, 'bold')).pack(anchor='w', pady=(18, 8))
        coords = tk.Text(pane, height=7, width=45, font=('Consolas', 11))
        coords.pack(fill='x')
        coords.insert('1.0', '\n'.join(f'{k}, {a[0]:g}, {a[1]:g}, {a[2]:g}' for k, a in self.mission.anchors.items()))
        def corners():
            try:
                width, depth = float(fields['width'].get()), float(fields['depth'].get())
                ids = list(self.mission.anchors)[:4]
                if len(ids) < 4:
                    ids = [0, 1, 2, 3]
                points = [(0.,0.), (width,0.), (width,depth), (0.,depth)]
                coords.delete('1.0', 'end')
                coords.insert('1.0', '\n'.join(f'{aid}, {x:g}, {y:g}, {self.mission.anchors.get(aid,(0,0,1.6))[2]:g}'
                                             for aid,(x,y) in zip(ids,points)))
            except ValueError:
                note.set('请先输入有效的场地长宽')
        ttk.Button(pane, text='按当前长宽填充四角基站', command=corners).pack(anchor='w', pady=8)
        scale_routes = tk.BooleanVar(value=True)
        ttk.Checkbutton(pane, text='按新场地比例缩放现有航线 X/Y（高度保持不变）', variable=scale_routes).pack(anchor='w')
        note = tk.StringVar(value='基站坐标以编辑框为准；改长宽后可用上方按钮重填四角。')
        ttk.Label(pane, textvariable=note, wraplength=510, foreground='#80531D').pack(fill='x', pady=12)
        def apply():
            try:
                m = copy.deepcopy(self.mission)
                for key, var in fields.items():
                    setattr(m, key, float(var.get()))
                anchors = {}
                for line in coords.get('1.0', 'end').splitlines():
                    if not line.strip():
                        continue
                    parts = line.replace('，', ',').split(',')
                    if len(parts) != 4:
                        raise ValueError('每行需为 ID, X, Y, Z')
                    aid = int(parts[0])
                    if aid in anchors:
                        raise ValueError('基站 ID 不可重复')
                    anchors[aid] = tuple(float(x) for x in parts[1:])
                m.anchors = anchors
                if scale_routes.get():
                    for v in m.vehicles:
                        for p in v.route:
                            p.x *= m.width/self.mission.width
                            p.y *= m.depth/self.mission.depth
                m.validate()
                self.replace_mission(m)
                dialog.destroy()
                self.log('场地与基站已更新')
            except ValueError as exc:
                note.set(str(exc))
        ttk.Button(pane, text='应用场地与基站', command=apply, style='Primary.TButton').pack(anchor='e', pady=12)

    def vehicles_dialog(self):
        if self.connected or self.serial:
            self.log('请先断开连接再修改蝴蝶映射与校准')
            return
        dialog = tk.Toplevel(self.root)
        dialog.title('蝴蝶与标签 · 设备映射和实机校准')
        dialog.geometry('980x610')
        pane = ttk.Frame(dialog, padding=18)
        pane.pack(fill='both', expand=True)
        ttk.Label(pane, text='每行：编号, 标签 ID, 蝴蝶 MAC, 名称, 转向符号, 转向增益, 高度增益, 已校准(0/1)').pack(anchor='w')
        text = tk.Text(pane, height=12, wrap='none', font=('Consolas', 11))
        text.pack(fill='both', expand=True, pady=12)
        text.insert('1.0', '\n'.join(f'{v.number}, {v.tag}, {v.mac}, {v.name}, {v.turn_sign}, {v.turn_gain:g}, {v.climb_gain:g}, {int(v.calibrated)}'
                                   for v in self.mission.vehicles))
        ttk.Label(pane, text='示例 MAC 是仿真地址，请替换为真实蝴蝶 MAC。最多 9 只，每只标签 ID 与 MAC 均须唯一。\n'
                             '实机校准需确认 rx 方向、转弯响应及 ry 对相对高度的作用。只有实测后才将“已校准”设为 1。\n'
                             '高度以场地地面为零；气压计需在蝴蝶端先校零。航迹方向来自 UWB 连续位移。', wraplength=910).pack(anchor='w', pady=8)
        note = tk.StringVar()
        ttk.Label(pane, textvariable=note, foreground=PALETTE['bad']).pack(anchor='w')
        def apply():
            try:
                m = copy.deepcopy(self.mission)
                old = {v.number: v for v in m.vehicles}
                vehicles = []
                for line in text.get('1.0', 'end').splitlines():
                    if not line.strip():
                        continue
                    p = [s.strip() for s in line.replace('，', ',').split(',')]
                    if len(p) != 8 or p[7] not in ('0', '1'):
                        raise ValueError('每行需有 8 项，已校准填 0 或 1')
                    number = int(p[0])
                    v = Vehicle(number, int(p[1]), p[2], p[3], turn_sign=int(p[4]), turn_gain=float(p[5]),
                                climb_gain=float(p[6]), calibrated=p[7] == '1')
                    if number in old:
                        v.route, v.loop = old[number].route, old[number].loop
                    vehicles.append(v)
                m.vehicles = vehicles
                self.replace_mission(m.validate())
                dialog.destroy()
                self.log('蝴蝶与标签映射已更新；仅保存配置，不发送控制')
            except ValueError as exc:
                note.set(str(exc))
        ttk.Button(pane, text='保存映射与校准', command=apply, style='Primary.TButton').pack(anchor='e', pady=12)

    def height_dialog(self):
        if self.height_link:
            self.height_link.closed.set()
            self.height_link.join(timeout=0.25)
            self.height_link = None
            self.height_var.set('气压计接口已关闭')
            return
        self.height_link = HeightLink(19103, self.events)
        self.height_link.start()
        self.log('气压计接口接收本机 UDP 19103；报文格式见 README。也可经双向网关回传 JSON。')

    def replace_mission(self, mission):
        self.mission = mission
        self.fleet = Fleet(mission)
        self.selected = mission.vehicles[0].number
        self.refresh_fleet()
        self.refresh_route()
        self.map.fit()

    def save(self):
        path = filedialog.asksaveasfilename(parent=self.root, title='保存航线任务', defaultextension='.json',
                                          initialdir=HERE, filetypes=[('航线任务', '*.json')])
        if path:
            try:
                save_mission(path, self.mission)
                self.path = Path(path)
                self.log('任务已保存：'+str(path))
            except (ValueError, OSError) as exc:
                self.log(f'保存失败：{exc}')

    def open(self):
        if self.connected or self.serial:
            self.log('请先断开连接再打开其他任务')
            return
        path = filedialog.askopenfilename(parent=self.root, title='打开航线任务', initialdir=HERE,
                                         filetypes=[('航线任务', '*.json')])
        if path:
            try:
                self.replace_mission(load_mission(path))
                self.path = Path(path)
                self.log('任务已载入：'+str(path))
            except (ValueError, OSError) as exc:
                self.log(f'载入失败：{exc}')

    def received(self, event, now, wall):
        kind = event['kind']
        if kind == 'hello':
            self.last_hello = now
            self.fleet.gateway_mac = event['mac']
            self.fleet.link_ready = event['channel'] == 1
            self.link_var.set(f'实机 · {self.port_var.get()} · CH {event["channel"]} · {event["mac"]}')
            if not self.fleet.link_ready:
                self.log('网关需使用信道 1，与蝴蝶遥控协议保持一致')
        elif kind == 'radio':
            self.rx_count += 1
            self.fleet.ingest_radio(event['mac'], event['data'], event['rssi'], now, wall)
            if len(event['data']) == 40:
                from protocol import parse_status
                status = parse_status(event['data'])
                known = {v.mac for v in self.mission.vehicles}
                if status and status['mac'] not in known and status['bound_mac'] == self.fleet.gateway_mac:
                    key = status['mac']
                    if not hasattr(self, 'heard'):
                        self.heard = set()
                    if key not in self.heard:
                        self.heard.add(key)
                        self.log(f'发现未登记蝴蝶 {status["name"]} · {key}；断开后在“蝴蝶与标签”登记')
        elif kind == 'range':
            self.rx_count += 1
            self.fleet.ingest_range(event['reading'], now)
        elif kind == 'json':
            self.fleet.ingest_height(event['value'], now, wall)
        elif kind == 'done':
            if event.get('mac'):
                self.fleet.report_delivery(event['mac'], event['text'].endswith(' OK'), now)
            if event['text'].endswith(' OK'):
                self.tx_ok += 1
            else:
                self.tx_fail += 1
        elif kind in ('err', 'bad'):
            if event.get('mac'):
                self.fleet.report_delivery(event['mac'], False, now)
            if 'PC_TIMEOUT' in event['text']:
                self.fleet.pause(self.numbers(), '网关检测到电脑心跳中断，请接管')
                self.fleet.link_ready = False
            self.log(event['text'])

    def tick(self):
        if self.closed:
            return
        now, wall = self.clock(), time.time()
        dt, self.last_tick = now-self.last_tick, now
        for _ in range(500):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event['kind']
            if kind == 'received':
                self.received(event['event'], event['stamp'], event['wall'])
            elif kind == 'connected':
                self.connected = True
                self.log('串口已打开，等待双向网关握手；原单向网关仅可监测测距')
            elif kind in ('error', 'height_error'):
                self.log(event['text'])
                if kind == 'error':
                    self.fleet.link_ready = False
                    self.fleet.pause(self.numbers(), '串口中断，请接管')
                else:
                    self.height_link = None
                    self.height_var.set('高度接口无法打开，请检查端口占用')
            elif kind == 'closed':
                self.connected = False
                self.fleet.link_ready = False
                self.link_var.set('串口已关闭 · 无控制输出')
            elif kind == 'height':
                self.fleet.ingest_height(event['value'], event['stamp'], event['wall'])
            elif kind == 'height_ready':
                self.height_var.set('高度接口：127.0.0.1:19103')
        if self.sim:
            self.sim.tick(self.fleet, dt, now, wall)
        elif self.serial and now-self.last_hello > 2.5:
            self.fleet.link_ready = False
        self.fleet.tick(now)
        if self.pending_start and now >= self.pending_start[1]:
            numbers, _ = self.pending_start
            self.pending_start = None
            self._start(numbers)
        for n in list(self.manual_until):
            if now >= self.manual_until[n]:
                self.fleet.runtime[n].stick.rx = self.fleet.runtime[n].stick.ry = 2048
                del self.manual_until[n]
        if self.serial:
            frames = self.fleet.output_frames()
            self.serial.controls(frames, now)
            if now < self.pair_until and now >= self.pair_due:
                self.pair_due = now+0.06
                self.serial.one_shot(BROADCAST, Stick().pack(pairing=True))
                self.serial.one_shot(BROADCAST, Stick(discovery=True).pack())
        while self.fleet.notices:
            self.log(self.fleet.notices.pop(0))
        if now-self.last_draw >= 0.1:
            self.last_draw = now
            self.update_status(now)
            self.map.draw()
        self.root.after(30, self.tick)

    def update_status(self, now):
        for v in self.mission.vehicles:
            r = self.fleet.runtime[v.number]
            on = self.fleet.online(v.number, now)
            label = r.state if on else '离线'
            self.fleet_tree.item(str(v.number), values=(f'{v.name} / T{v.tag}', label))
        v, r = self.selected_vehicle(), self.fleet.runtime[self.selected]
        pos = f'X {r.pose.x:.2f}  Y {r.pose.y:.2f} m\nZ {r.pose.z:.2f} m   残差 {r.pose.rms:.3f} m' if r.pose else 'X —   Y —   Z —'
        age = f'{now-r.pose.stamp:.1f}s' if r.pose else '—'
        course = f'{math.degrees(r.course)%360:.0f}°' if r.course is not None else '—'
        battery = f'{r.battery:.2f} V' if r.battery else '—'
        self.selected_info.set(f'{v.mac}\n\n{pos}\n定位年龄 {age}  航迹方向 {course}\n电池 {battery}   RSSI {r.rssi if r.beacon_stamp > 0 else "—"}\n'
                               f'航点 {min(r.waypoint+1, len(v.route))}/{len(v.route)}   完成 {r.laps} 圈\n摇杆 RX {r.stick.rx}  RY {r.stick.ry}')
        self.reason_var.set(r.reason or ('仿真传感器正常' if self.sim else '定位数据正常'))
        self.stats_var.set(f'无线收包 {self.rx_count}   发送成功 {self.tx_ok} / 失败 {self.tx_fail}')

    def close(self):
        if any(r.control_active and r.stick.armed for r in self.fleet.runtime.values()) and not self.fleet.demo:
            if not messagebox.askyesno('仍有蝴蝶解锁', '退出会中断控制心跳，由蝴蝶自身处理失联。请确认已人工接管或停止。仍要退出？', parent=self.root):
                return
        self.closed = True
        self.disconnect()
        if self.height_link:
            self.height_link.closed.set()
            self.height_link.join(timeout=0.25)
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description='多蝴蝶航线控制上位机')
    parser.add_argument('--demo', action='store_true', help='启动后自动连接仿真，不打开串口')
    parser.add_argument('--mission', type=Path)
    args = parser.parse_args()
    root = tk.Tk()
    station = Station(root, load_mission(args.mission) if args.mission else None)
    if args.demo:
        root.after(100, station.connect)
    root.mainloop()


if __name__ == '__main__':
    main()
