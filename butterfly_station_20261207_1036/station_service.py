"""Workbench session: explicit connection/ownership, inventory, pairing and diagnostics."""
from collections import deque
import copy
import json
import math
import queue
import time

from devices import Inventory, DeviceLink, parse_at, configuration_commands
from flight import Fleet, Runtime
from recorder import SessionRecorder
from links import SerialLink, HeightLink, PositionLink, Simulator
from external import POSITION_PORT
from model import Mission, Vehicle, default_mission, demo_mission, save_mission
from protocol import BROADCAST, STICK_CENTER, STICK_DEADZONE, Stick, mac_address, status_frame, parse_range
from uwb import UwbMonitor


class StationService:
    def __init__(self, mission=None, save_path=None, record_dir=None):
        self.mission = (mission or default_mission()).validate()
        self.save_path = save_path
        # With a record_dir, the event log, every gateway line, what is commanded and the flown mission
        # are appended to files there (one folder per run). Without it nothing is written.
        self.recorder = SessionRecorder(record_dir, notify=self._record_problem) if record_dir else None
        self._recorded = {}         # vehicle number -> (what was last written, wall clock of that line)
        self.mode = '实机'
        self.fleet = Fleet(self.mission)
        self.inventory = Inventory()
        self.uwb = UwbMonitor()
        self.events = queue.Queue(maxsize=6000)
        self.serial = self.device = self.height_link = self.sim = None
        self.position_link = None      # external positions (motion capture) only arrive if the operator opens this input
        self.connected = False
        self.port = ''
        self.gateway_mac = ''
        self.channel = None
        self.last_hello = -1e9
        self.discovery_until = self.pair_until = self.next_discovery = 0
        self.manual_until = {}
        self.logs = deque(maxlen=2500)
        self.wire = deque(maxlen=8000)
        self.log_seq = 0
        self.sent_ok = self.sent_fail = 0
        self.device_port = ''
        self.device_config = {}
        self.device_status = {}
        self.device_id = {}
        self.device_version = ''
        self.device_mac = ''
        self.device_busy = False
        self.device_confirmed = False
        self.device_error = ''
        self.last_device_status = -1e9
        self.device_snapshot_revision = 0
        self.last_tick = time.monotonic()
        self._demo_cycle = -1
        self._real_mission = None
        self.log('工作台已就绪。先连接网关，再开始发现蝴蝶。')

    def _record_problem(self, text):
        self.log(text, 'error', '记录')

    def log(self, text, level='info', source='系统'):
        self.log_seq += 1
        entry = dict(seq=self.log_seq, time=time.time(), level=level, source=source, text=text)
        self.logs.append(entry)
        if self.recorder:
            self.recorder.event(entry)

    def persist(self):
        self.mission.validate()
        if self.save_path and self.mode != '仿真':
            save_mission(self.save_path,self.mission)

    def owned_armed(self):
        return any(r.control_active and r.stick.armed for r in self.fleet.runtime.values())

    def connect(self, port='', baud=921600, demo=False):
        if self.serial or self.connected:
            raise ValueError('请先断开当前连接')
        if self.device and port == self.device_port:
            raise ValueError('此串口正用于 BU01 USB 诊断，请选择网关串口')
        if demo and self.device:
            raise ValueError('请先断开真实 BU01 配置口，再打开仿真。')
        if not demo and not port:
            raise ValueError('请选择 AI BOX1 网关串口。未检测到 USB 网关时请检查 USB 数据线。')
        while not self.events.empty():
            try: self.events.get_nowait()
            except queue.Empty: break
        self.mode = '仿真' if demo else '实机'
        self.inventory = Inventory()
        self.uwb = UwbMonitor()
        self.sent_ok = self.sent_fail = 0
        self.gateway_mac='';self.channel=None;self.last_hello=-1e9
        if demo:
            self._real_mission = self.mission
            self.mission = demo_mission()
            self.fleet = Fleet(self.mission,demo=True)
            self.sim = Simulator(self.mission)
            self.connected = True
            self.gateway_mac = self.fleet.gateway_mac = Simulator.MAC
            self.channel = 1
            self.log('已进入仿真。所有设备和传感器数据均为合成数据。',source='仿真')
        else:
            self.fleet = Fleet(self.mission)
            self.port = port
            self.serial = SerialLink(port,int(baud),self.events)
            self.serial.start()
            self.log(f'正在打开 {port}，等待网关协议握手。',source='网关')

    def disconnect(self, force=False):
        if self.owned_armed() and not force:
            raise ValueError('仍有正在控制的蝴蝶解锁。请先接管并停止，再断开连接。')
        self.discovery_until=self.pair_until=0
        if self.serial:
            self.serial.closed.set();self.serial.join(.5);self.serial=None
        self.sim=None;self.connected=False;self.fleet.link_ready=False
        self.fleet.pause(list(self.fleet.runtime),'网关连接已断开')
        if self._real_mission is not None:
            self.mission=self._real_mission;self._real_mission=None
            self.fleet=Fleet(self.mission)
            self.inventory=Inventory()
            self.uwb=UwbMonitor()
        self.mode='实机'
        self.log('网关连接已断开。',source='网关')

    def require_gateway(self):
        if not self.connected or not self.fleet.link_ready:
            raise ValueError('网关未就绪。先连接支持 BF-GW/1 的 AI BOX1。')

    def discover(self, pairing=False, seconds=30):
        self.require_gateway()
        now=time.monotonic()
        if pairing and any(b.armed and now-b.stamp<=5 for b in self.inventory.butterflies.values()):
            raise ValueError('检测到已解锁的蝴蝶，请先回到地面并停止，再配对。')
        if not self.inventory.discovery_allowed(self.gateway_mac,now):
            raise ValueError('飞行中的旧固件不支持无动作发现，请先停止或升级蝴蝶固件。')
        self.discovery_until=now+seconds
        self.pair_until=now+seconds if pairing else 0
        self.next_discovery=0
        self.log(('配对' if pairing else '发现')+'窗口已开启。请在窗口内给地面上的目标蝴蝶上电或重启；Wi-Fi 热点模式不会自动变成遥控模式。',source='蝴蝶')

    def cancel_discovery(self):
        self.discovery_until=self.pair_until=0
        self.log('发现与配对窗口已结束。',source='蝴蝶')

    def pair_target(self, mac):
        self.require_gateway()
        mac=mac_address(mac)
        if mac==BROADCAST or int(mac[:2],16)&1:
            raise ValueError('单播配对需要蝴蝶的单播 MAC')
        now=time.monotonic()
        bf=self.inventory.butterflies.get(mac)
        if bf and bf.armed and now-bf.stamp<=5:
            raise ValueError('该蝴蝶处于已解锁状态，请先回到地面并停止后再配对。')
        if self.serial:
            if not self.serial.one_shot(mac,Stick().pack(pairing=True)):
                raise ValueError('发送队列已满，请稍后重试')
        elif self.sim and bf:
            self.inventory.radio(mac,status_frame(mac,Simulator.MAC,bf.name or '仿真蝴蝶',armed=False,flying=False),bf.rssi or -48,now)
        self.log(f'已向 {mac} 发送单播配对帧（type=0，不影响附近其他蝴蝶），等待状态信标确认绑定。',source='蝴蝶')

    def register(self, mac, tag, name='', number=None):
        mac=mac_address(mac);tag=int(tag)
        if self.owned_armed() or any(r.running for r in self.fleet.runtime.values()):
            raise ValueError('请先退出航线并停止控制，再修改设备绑定。')
        candidate=copy.deepcopy(self.mission)
        existing=next((v for v in candidate.vehicles if v.mac==mac),None)
        if existing:
            existing.tag=tag
            if name: existing.name=name
            v=existing
        else:
            used={v.number for v in candidate.vehicles}
            number=number or next((n for n in range(1,10) if n not in used),None)
            if number is None: raise ValueError('机队最多登记 9 只蝴蝶')
            v=Vehicle(number,tag,mac,name or f'蝴蝶 {number}')
            candidate.vehicles.append(v)
        candidate.validate()
        self.mission=candidate;self.fleet.mission=candidate
        self.fleet.runtime.setdefault(v.number,Runtime())
        bf=self.inventory.butterflies.get(mac)
        if bf and bf.payload:
            self.fleet.ingest_radio(mac,bf.payload,bf.rssi,bf.status_stamp,time.time())
        if self.sim:
            self.sim.mission=candidate
            if v.number not in self.sim.positions:
                self.sim.park_extra(v.number)
        self.persist()
        self.log(f'{v.name} 已绑定标签 T{tag}，MAC {mac}。登记不会自动解锁。',source='机队')
        return v.number

    def remove(self, number):
        if self.owned_armed(): raise ValueError('请先停止控制后移除设备')
        self.mission.vehicles=[v for v in self.mission.vehicles if v.number!=number]
        self.fleet.runtime.pop(number,None)
        self.persist()
        self.log(f'已从任务移除编号 {number}，未清除蝴蝶内的网关配对。',source='机队')

    def manual(self, number, command):
        self.require_gateway()
        now=time.monotonic()
        if number not in self.fleet.runtime or not self.fleet.online(number,now):
            raise ValueError('该蝴蝶尚未与本网关配对，或状态帧已过期')
        r=self.fleet.runtime[number]
        if command not in ('arm','stop','light','straight') and not r.stick.armed:
            raise ValueError('请先解锁当前蝴蝶')
        r.control_active=True
        self.fleet.pause([number],'已切换手动控制')
        if command=='arm': r.stick.armed=r.unlocked=True;r.state='已解锁'
        elif command=='stop': self.fleet.stop([number])
        elif command=='light':
            r.stick.light=not r.stick.light
            r.light_override_until=now+.6     # 闪灯识别 / 手动灯光保持一小段，随后回到转向指示
        elif command=='stunt': r.stick.stunt=not r.stick.stunt
        elif command=='takeoff': r.takeoff_until=now+.3;r.state='起飞指令';r.trail.clear()
        elif command in ('left','right'):
            r.stick.rx=848 if command=='left' else 3248;self.manual_until[number]=now+1
        elif command in ('climb','dive'):
            r.stick.ry=3200 if command=='climb' else 900;self.manual_until[number]=now+1
        self.log(f'{self.fleet.vehicle(number).name}：已发送 {command} 操作。',source='控制')

    def set_stick(self, number, rx, ry, duration=0.45):
        self.require_gateway()
        now=time.monotonic()
        if number not in self.fleet.runtime or not self.fleet.online(number,now):
            raise ValueError('该蝴蝶尚未与本网关配对，或状态帧已过期')
        r=self.fleet.runtime[number]
        if not r.stick.armed:
            raise ValueError('请先解锁当前蝴蝶，再推动摇杆（未解锁时可使用“闪灯识别”）')
        rx=max(0,min(4095,int(round(rx))));ry=max(0,min(4095,int(round(ry))))
        r.control_active=True
        # 手动摇杆拥有最高优先级：起飞中 / 航线中 / 降落中都立即退出自动阶段，
        # 否则自动流程会持续把摇杆写回指令值，看起来就像手动拖动延迟了数秒。
        if r.running or r.launching or r.landing:
            self.fleet.pause([number],'已切换摇杆手动控制')
        # rx 直通：不做斜坡、缓入缓出或滤波，摇杆位置就是下一帧下发的转向指令。
        r.stick.rx=rx;r.stick.ry=ry
        if rx==2048 and ry==2048:
            self.manual_until.pop(number,None)
        else:
            r.state='摇杆试动'
            self.manual_until[number]=now+max(0.15,float(duration))

    def center_stick(self, number):
        r=self.fleet.runtime.get(number)
        if r:
            r.stick.rx=r.stick.ry=2048
            if r.state=='摇杆试动':
                r.state='已解锁' if r.stick.armed else '待命'
        self.manual_until.pop(number,None)

    def stop_all(self):
        self.cancel_discovery()
        self.fleet.stop(list(self.fleet.runtime))
        if self.serial and self.fleet.link_ready:
            self.serial.controls(self.fleet.output_frames(),time.monotonic())
            for v in self.mission.vehicles:
                self.serial.one_shot(v.mac,Stick().pack())
        self.log('已发送全体停止扑翼指令。停止扑翼不等于降落。','warning','控制')

    def stop_one(self, number):
        self.fleet.stop([number])
        self.log(f'{self.fleet.vehicle(number).name}：已发停止扑翼指令。停止扑翼不等于降落。','warning','控制')

    def arm(self, number, value=True, now=None):
        """Unlock (or lock) exactly one butterfly. Unlocking alone never starts anything."""
        self.require_gateway()
        now = time.monotonic() if now is None else now
        if number not in self.fleet.runtime or not self.fleet.online(number, now):
            raise ValueError('该蝴蝶尚未与本网关配对，或状态帧已过期')
        name = self.fleet.vehicle(number).name
        if self.fleet.in_flight(number):
            raise ValueError(f'{name} 正在飞行中，不能{"解锁" if value else "上锁"}；需要停翅请用“停止扑翼”')
        r = self.fleet.runtime[number]
        if value:
            r.control_active = True
            r.stick.armed = r.unlocked = True
            r.state = '已解锁'
            self.log(f'{name}：已解锁（仅这一只，机翼不动，等待起飞指令）。',source='控制')
        else:
            self.fleet.stop([number])
            self.log(f'{name}：已上锁。',source='控制')

    def launch_targets(self, now=None):
        """The butterflies launch() would send, or the ValueError saying why there are none.

        Asking starts nothing: the operator can be told what is missing before
        confirming a takeoff.
        """
        self.require_gateway()
        now = time.monotonic() if now is None else now
        if now < self.discovery_until:
            raise ValueError('请先结束设备发现窗口，再起飞')
        numbers = [v.number for v in self.mission.vehicles if self.fleet.ready_to_launch(v.number)]
        if not numbers:
            raise ValueError('没有待飞的已解锁蝴蝶。请先逐只点击“解锁”，再起飞。')
        return numbers

    def launch(self, now=None):
        """Takeoff command: only butterflies the operator unlocked one by one, still on the floor.

        Returns the numbers that were launched. Everything is checked first, so either
        the whole unlocked group takes off or none of it does.
        """
        now = time.monotonic() if now is None else now
        numbers = self.launch_targets(now)
        self.fleet.launch(numbers, now)
        if self.recorder:
            self.recorder.mission(self.mission.to_dict())      # the routes as flown, before they are edited again
        names = '、'.join(self.fleet.vehicle(n).name for n in numbers)
        self.log(f'起飞指令已发给 {len(numbers)} 只已解锁蝴蝶：{names}。未解锁的蝴蝶不会起飞。',source='航线')
        return numbers

    def autopilot(self, number, now=None):
        """Start one butterfly's route following.

        On the ground the butterfly must already be unlocked: this sends the takeoff command to that
        one only. Once airborne, the route guidance drives it by continuously triggering the left/right
        stick commands (rx) and the climb/descent stick (ry); nothing is sent before the usual checks.
        """
        self.require_gateway()
        now = time.monotonic() if now is None else now
        if now < self.discovery_until:
            raise ValueError('请先结束设备发现窗口，再启动自动驾驶')
        v = self.fleet.vehicle(number)
        r = self.fleet.runtime[number]
        if not v.route:
            raise ValueError(f'{v.name} 还没有航线：请先在地图上画出航线和降落点')
        if r.running:
            return False
        if r.launching:
            raise ValueError(f'{v.name} 正在起飞，请等待进入航线')
        if r.landing:
            raise ValueError(f'{v.name} 正在降落，不能启动自动驾驶')
        if self.fleet.in_flight(number):
            self.fleet.start([number], now)
            r.land_at_end = True       # the new route flow always ends by landing at the last point
        else:
            if not (r.unlocked and r.stick.armed):
                raise ValueError(f'{v.name} 尚未解锁：请先点击“解锁”，再启动自动驾驶')
            self.fleet.launch([number], now)
        if self.recorder:
            self.recorder.mission(self.mission.to_dict())
        self.log(f'{v.name}：AI 自动驾驶已启动，按航线自动触发左右摇杆修正方向。',source='航线')
        return True

    def set_use_height(self, value):
        """Height data on or off. It applies from the next tick on and is kept with the mission."""
        value = bool(value)
        if value == self.mission.use_height:
            return
        self.mission.use_height = value
        self.mission.validate()
        self.persist()
        if value:
            self.log('已开启高度数据：按航点高度升降，到降落点后自动下降并判断触地。', source='航线')
        else:
            self.log('已关闭高度数据：只按平面位置引导，不发升降舵；到最后一个航点直接上锁停止扑翼（从当时的高度落下）。', 'warning', '航线')

    def set_route_mode(self, value):
        """path = follow a smoothed spline through the waypoints; point = chase waypoints one by one."""
        value = 'path' if value == 'path' else 'point'
        if value == self.mission.route_mode:
            return
        self.mission.route_mode = value
        self.mission.validate()
        self.persist()
        self.fleet.paths.clear()
        for r in self.fleet.runtime.values():
            r.path_index = -1          # re-project onto the new guidance on the next tick
        self.log('航线引导已切换为：' + ('沿线跟踪（航点拟合成平滑样条）' if value == 'path'
                                        else '逐航点追点'), source='航线')

    def pause_routes(self,numbers):
        for n in numbers:self.manual_until.pop(n,None)
        self.fleet.pause(numbers)
        self.log('已退出指定航线，摇杆回中，请人工接管。','warning','航线')

    def usb_connect(self,port):
        if self.sim:raise ValueError('当前为仿真。退出示例后才能连接真实 BU01 配置口。')
        if self.device: raise ValueError('请先断开当前 BU01 配置串口')
        if self.serial and port==self.port: raise ValueError('网关串口不可同时用于 BU01 配置')
        if not port: raise ValueError('请选择已用 USB 接入的 C3 配置串口')
        self.device_port=port;self.device_config={};self.device_status={};self.device_id={}
        self.device_confirmed=False;self.device_error='';self.device_version='';self.device_mac=''
        self.device_snapshot_revision+=1
        self.device=DeviceLink(port,self.events);self.device.start()

    def usb_query(self):
        if self.sim:raise ValueError('仿真模式不向真实 BU01 发送命令')
        if not self.device: raise ValueError('请先连接一个 BU01 C3 的 USB 配置串口')
        if self.device_busy: raise ValueError('当前命令尚未完成，请稍候')
        if not self.device.submit(['AT+VERSION?','AT+CONFIG?','AT+MAC?','AT+STATUS?']):raise ValueError('设备命令队列已满')
        self.device_error='';self.device_busy=True

    def usb_apply(self,target):
        if self.sim:raise ValueError('仿真模式不修改真实设备参数')
        if not self.device or not self.device_confirmed: raise ValueError('请先查询并确认 BU01 固件身份')
        if self.device_busy: raise ValueError('当前命令尚未完成')
        commands=configuration_commands({**self.device_config,**self.device_status},target)
        if not self.device.submit(commands): raise ValueError('设备命令队列已满')
        self.log('正在停止测距、应用参数、初始化并保存；天线与 SPI 校准值保持不变。',source='BU01')

    def usb_run(self,run):
        if self.sim:raise ValueError('仿真模式不修改真实设备运行状态')
        if not self.device or not self.device_confirmed:raise ValueError('请先连接并确认 BU01 配置口')
        if self.device_busy:raise ValueError('当前设备命令尚未完成')
        if any(r.running for r in self.fleet.runtime.values()):raise ValueError('请先退出航线，再启动或停止基站测距')
        self.device.submit((['AT+INIT','AT+RUN=1'] if run else ['AT+RUN=0'])+['AT+STATUS?'])
        self.device_busy=True

    def usb_disconnect(self):
        if self.device:
            self.device.closed.set();self.device.join(.5);self.device=None
        self.device_confirmed=False;self.device_busy=False
        self.device_snapshot_revision+=1

    def height_start(self):
        if self.height_link: return
        self.height_link=HeightLink(19103,self.events);self.height_link.start()

    def position_start(self,port=POSITION_PORT):
        if self.position_link: return
        self.position_link=PositionLink(port,self.events);self.position_link.start()

    def receive(self,event,now,wall):
        entry=dict(time=wall,**{k:(v.hex() if isinstance(v,bytes) else v) for k,v in event.items()})
        self.wire.append(entry)
        if self.recorder and event['kind']!='ack':     # ACK only echoes the request number; DONE carries the outcome
            self.recorder.wire(entry)
        kind=event['kind']
        if kind=='hello':
            first=not self.fleet.link_ready
            self.gateway_mac=self.fleet.gateway_mac=event['mac'];self.channel=event['channel'];self.last_hello=now
            self.fleet.link_ready=self.channel==1
            if first: self.log(f'网关握手成功，{self.gateway_mac}，信道 {self.channel}。',source='网关')
        elif kind=='radio':
            observed=self.inventory.radio(event['mac'],event['data'],event['rssi'],now)
            if observed not in ('butterfly','telemetry','raw_imu'):
                self.uwb.receive(event['data'],'网关转发',event['mac'],now,wall,event['rssi'])
            elif observed=='telemetry':
                bf=self.inventory.butterflies.get(event['mac'])
                if bf and bf.telemetry and bf.telemetry['uwb_valid']:
                    for aid,dist_m in bf.telemetry['ranges_m'].items():
                        text=f'+RANGE:TAG={bf.telemetry["uwb_tag"]},ANCHOR={aid},M={dist_m:.3f},CYCLE={bf.telemetry["uwb_seq"]}'
                        self.uwb.receive(text,'网关转发',event['mac'],now,wall,event['rssi'])
            self.fleet.ingest_radio(event['mac'],event['data'],event['rssi'],now,wall)
            if observed=='butterfly' and self.inventory.butterflies[event['mac']].status_packets==1:
                bf=self.inventory.butterflies[event['mac']]
                self.log(f'发现 {bf.name or "蝴蝶"}：{bf.mac}，{bf.pairing(self.gateway_mac)}。',source='发现')
            elif observed in ('telemetry','raw_imu') and self.inventory.butterflies[event['mac']].packets==1:
                bf=self.inventory.butterflies[event['mac']]
                self.log(f'收到蝴蝶遥测流：{bf.mac}（等待 40 B 状态信标确认名称与绑定）。',source='发现')
        elif kind=='range':
            text=f'+RANGE:TAG={event["reading"][0]},ANCHOR={event["reading"][1]},M={event["reading"][2]:.3f},CYCLE={event["reading"][3]}'
            self.uwb.receive(event.get('text',text),'网关转发',self.port,now,wall)
            self.inventory.range(event['reading'],now)
            self.fleet.ingest_range(event['reading'],now)
        elif kind=='json': self.fleet.ingest_height(event['value'],now,wall)
        elif kind=='stat': self.inventory.stats(event['text'])
        elif kind=='done':
            success=event['text'].endswith(' OK')
            if success: self.sent_ok+=1
            else: self.sent_fail+=1
            if event.get('mac'): self.fleet.report_delivery(event['mac'],success,now)
        elif kind in ('bad','err'):
            if event.get('mac'): self.fleet.report_delivery(event['mac'],False,now)
            if 'PC_TIMEOUT' in event['text']:
                self.fleet.pause(list(self.fleet.runtime),'网关心跳超时，请接管')
            self.log(event['text'],'warning','网关')
        elif kind=='log':
            if event['text'].startswith('+RANGE:'):self.uwb.receive(event['text'],'网关转发',self.port,now,wall)
            self.log(event['text'],source='串口')

    def tick(self,now=None,wall=None):
        now=time.monotonic() if now is None else now
        wall=time.time() if wall is None else wall
        dt=now-self.last_tick;self.last_tick=now
        newest=now
        for _ in range(700):
            try: e=self.events.get_nowait()
            except queue.Empty: break
            newest=max(newest,e.get('stamp',now))
            kind=e['kind']
            if kind=='received': self.receive(e['event'],e['stamp'],e['wall'])
            elif kind=='connected': self.connected=True;self.log('串口已打开，等待 BF-GW/1 握手。',source='网关')
            elif kind=='closed': self.connected=False;self.fleet.link_ready=False
            elif kind=='error': self.fleet.link_ready=False;self.log(e['text'],'error','网关')
            elif kind=='height': self.fleet.ingest_height(e['value'],e['stamp'],e['wall'])
            elif kind=='height_error': self.height_link=None;self.log(e['text'],'error','高度')
            elif kind=='height_ready': self.log('气压计接口已监听 127.0.0.1:19103。',source='高度')
            elif kind=='position': self.fleet.ingest_position(e['value'],e['stamp'],e['wall'])
            elif kind=='position_error': self.position_link=None;self.log(e['text'],'error','外部定位')
            elif kind=='position_ready': self.log(f'外部定位接口已监听 127.0.0.1:{e["port"]}。',source='外部定位')
            elif kind=='device_busy': self.device_busy=e['busy']
            elif kind=='device_error': self.device_error=e['text'];self.log(e['text'],'error','BU01')
            elif kind=='device_connected': self.log(f'已打开 {e["port"]}，正在只读查询设备身份。',source='BU01')
            elif kind=='device_closed': self.device_confirmed=False;self.device_busy=False
            elif kind=='device_tx': self.log(e['text'],source='USB 发送')
            elif kind=='device_line':
                self.uwb.receive(e['text'],'USB 直连',e['port'],e['stamp'],e.get('wall',wall))
                reading=parse_range(e['text'])
                if reading:
                    self.inventory.range(reading,e['stamp'],e['port'])
                    self.fleet.ingest_range(reading,e['stamp'])
                else:self.log(e['text'],source='USB 接收')
                parsed=parse_at(e['text'])
                if parsed:
                    key,value=parsed
                    if key=='config': self.device_config=value;self.device_snapshot_revision+=1
                    elif key=='status': self.device_status=value;self.last_device_status=e['stamp']
                    elif key=='id': self.device_id=value
                    elif key=='version':
                        self.device_version=value['text']
                        self.device_confirmed='BU01-' in value['text'] and 'OFFICIAL-PORT' in value['text']
                    elif key=='mac': self.device_mac=value['mac']
        # 串口线程读到一行时给它盖时间戳，可能比这一拍开头取的 now 晚零点几毫秒，而这一拍照样处理了它。
        # 机队按“不早于刚收到的最新数据”的时刻评估；否则这一拍会把刚到的数据当成过期，飞行中就是退出航线。
        now=newest
        if self.sim:
            self.sim.tick(self.fleet,dt,now,wall)
            for mac,payload,rssi in self.sim.emitted_frames:
                self.inventory.radio(mac,payload,rssi,now)
            if self.sim.cycle!=self._demo_cycle:
                self._demo_cycle=self.sim.cycle
                for v in self.mission.vehicles:
                    r=self.fleet.runtime[v.number]
                    for aid,(distance,stamp,cycle) in r.ranges.items():
                        self.inventory.range((v.tag,aid,distance,cycle),stamp,v.mac)
                        self.uwb.receive(f'+RANGE:TAG={v.tag},ANCHOR={aid},M={distance:.3f},CYCLE={cycle}',
                                         '仿真',v.mac,stamp,wall)
        elif self.serial and now-self.last_hello>2.5: self.fleet.link_ready=False
        self.fleet.tick(now)
        for n in list(self.manual_until):
            if now>=self.manual_until[n]:
                r=self.fleet.runtime.get(n)
                if r: r.stick.rx=r.stick.ry=2048
                self.manual_until.pop(n)
        # 转向指示灯：默认灭；手动摇杆或 AI 航线只要把 rx 推离中位超过死区，灯就亮；
        # 回中后灯自动灭。这里统一在最终输出前计算，因此手动和自动两条路径都适用。
        for v in self.mission.vehicles:
            r=self.fleet.runtime.get(v.number)
            if r and now>=r.light_override_until:
                r.stick.light=abs(r.stick.rx-STICK_CENTER)>STICK_DEADZONE
        self._record_control(now,wall)
        if self.serial:
            self.serial.controls(self.fleet.output_frames(),now)
            if now<self.discovery_until and now>=self.next_discovery and self.inventory.discovery_allowed(self.gateway_mac,now):
                self.next_discovery=now+.08
                if now<self.pair_until: self.serial.one_shot(BROADCAST,Stick().pack(pairing=True))
                self.serial.one_shot(BROADCAST,Stick(discovery=True).pack())
        if self.discovery_until and now>=self.discovery_until:
            self.discovery_until=self.pair_until=0
            self.log('发现窗口结束。'+('发现的设备已显示在列表。' if self.inventory.butterflies else '未收到蝴蝶状态帧；请确认网关已连接，并在窗口内重启蝴蝶。'),source='发现')
        while self.fleet.notices: self.log(self.fleet.notices.pop(0),'warning','航线')

    def _record_control(self,now,wall):
        """One line per controlled butterfly: the sticks about to be sent and what the guidance knows now.

        Every tick while airborne or inside an automatic phase; on the ground only when something changed
        or half a second passed.
        """
        rec=self.recorder
        if not rec:return
        for v in self.mission.vehicles:
            r=self.fleet.runtime.get(v.number)
            if not r or not r.control_active:continue
            key=(r.stick.rx,r.stick.ry,r.stick.armed,r.stick.takeoff,r.stick.light,r.stick.stunt,
                 r.state,r.reason,r.unlocked,r.bound,r.flying)
            last=self._recorded.get(v.number)
            if not self.fleet.in_flight(v.number) and last and last[0]==key and wall-last[1]<.5:continue
            pose=r.pose
            rec.wire(dict(time=wall,kind='ctl',number=v.number,name=v.name,state=r.state,reason=r.reason,
                          launching=r.launching,running=r.running,landing=r.landing,flying=r.flying,
                          waypoint=r.waypoint,rx=r.stick.rx,ry=r.stick.ry,armed=r.stick.armed,
                          takeoff=r.stick.takeoff,unlocked=r.unlocked,bound=r.bound,
                          course=None if r.course is None else round(math.degrees(r.course),1),
                          pose=None if pose is None else [round(pose.x,3),round(pose.y,3),round(pose.z,3)],
                          rms=None if pose is None else round(pose.rms,3),alt=r.baro_filtered_m,
                          ranges={k:round(d[0],3) for k,d in r.ranges.items()},
                          delivery_fails=r.delivery_fails,
                          delivery_age=None if now-r.delivery_stamp>1e8 else round(now-r.delivery_stamp,3)))
            self._recorded[v.number]=(key,wall)

    def close(self):
        self.disconnect(force=True);self.usb_disconnect()
        if self.recorder:
            self.recorder.close()
        if self.height_link:
            self.height_link.closed.set();self.height_link.join(.25)
        if self.position_link:
            self.position_link.closed.set();self.position_link.join(.25);self.position_link=None
