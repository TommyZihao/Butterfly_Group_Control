"""Observable device inventory and USB diagnostics, independent of the GUI.

Radio silence is NOT a full hardware diagnosis. Unknown and foreign-bound
butterflies remain visible; only confirmed owned devices can be controlled.
"""
from __future__ import annotations  # PEP 604 dataclass annotations on Python 3.9
from collections import deque
from dataclasses import dataclass, field
import queue
import threading
import time
import re

from protocol import parse_butterfly_frame, parse_range, mac_address


@dataclass
class Butterfly:
    mac: str
    name: str = ''
    bound_mac: str = ''
    caps: int = 0
    battery: float = 0
    armed: bool = False
    flying: bool = False
    stamp: float = -1e9
    rssi: int = 0
    packets: int = 0
    payload: bytes = b''
    status_stamp: float = -1e9
    status_packets: int = 0
    telemetry_stamp: float = -1e9
    telemetry_packets: int = 0
    telemetry: dict | None = None
    uwb_tag: int | None = None
    last_uwb_seq: int | None = None
    raw_imu_stamp: float = -1e9
    raw_imu_packets: int = 0
    raw_imu_dropped: int = 0
    raw_imu_last_seq: int | None = None
    raw_imu: dict | None = None
    has_mag: bool | None = None
    has_baro: bool | None = None
    status_times: deque = field(default_factory=lambda: deque(maxlen=16))
    telemetry_times: deque = field(default_factory=lambda: deque(maxlen=40))
    raw_imu_times: deque = field(default_factory=lambda: deque(maxlen=80))

    def pairing(self, gateway):
        if self.status_packets == 0:
            return '待状态信标'
        if self.bound_mac == gateway and gateway:
            return '已配对本网关'
        if self.bound_mac in ('', '00:00:00:00:00:00', 'FF:FF:FF:FF:FF:FF'):
            return '未配对'
        return '绑定其他遥控器'

    def rate_hz(self, stream, now, window=3.0):
        times, stale = {
            'status': (self.status_times, 5.0),
            'telemetry': (self.telemetry_times, 1.5),
            'raw_imu': (self.raw_imu_times, 2.0),
        }[stream]
        if not times or now - times[-1] > stale:
            return 0.0
        recent = [t for t in times if 0 <= now - t <= max(window, stale)]
        if len(recent) < 2:
            return 0.0
        span = recent[-1] - recent[0]
        return (len(recent) - 1) / span if span > 1e-3 else 0.0

    def raw_imu_loss_rate(self):
        total = self.raw_imu_packets + self.raw_imu_dropped
        return (self.raw_imu_dropped / total) if total > 0 else 0.0


@dataclass
class AnchorEvidence:
    anchor: int
    stamp: float = -1e9
    packets: int = 0
    tags: set = field(default_factory=set)
    ranges: dict = field(default_factory=dict)
    intervals: deque = field(default_factory=lambda: deque(maxlen=20))

    def health(self, now, ttl):
        if self.packets == 0:
            return '尚无测距证据'
        return '测距正在更新' if 0 <= now-self.stamp <= ttl else '测距已过期'


class Inventory:
    def __init__(self):
        self.butterflies = {}
        self.anchors = {}
        self.tags = {}
        self.unknown = {}
        self.radio_count = 0
        self.gateway_stats = {}

    def _ensure_butterfly(self, mac):
        if len(self.butterflies) >= 128 and mac not in self.butterflies:
            oldest = min(self.butterflies, key=lambda k: self.butterflies[k].stamp)
            del self.butterflies[oldest]
        return self.butterflies.setdefault(mac, Butterfly(mac))

    def radio(self, mac, data, rssi, now):
        self.radio_count += 1
        frame = parse_butterfly_frame(data)
        if frame and frame['mac'] == mac:
            bf = self._ensure_butterfly(mac)
            bf.stamp, bf.rssi = now, rssi
            bf.packets += 1
            kind = frame['kind']
            if kind == 'status':
                for key in ('name', 'bound_mac', 'caps', 'armed', 'flying'):
                    setattr(bf, key, frame[key])
                if frame['battery_known'] or bf.battery == 0:
                    bf.battery = frame['battery']
                bf.status_stamp = now
                bf.status_packets += 1
                bf.status_times.append(now)
                bf.payload = data
                return 'butterfly'
            if kind == 'telemetry':
                bf.telemetry = frame
                bf.telemetry_stamp = now
                bf.telemetry_packets += 1
                bf.telemetry_times.append(now)
                bf.armed, bf.flying = frame['armed'], frame['flying']
                if frame['battery_known']:
                    bf.battery = frame['battery']
                if frame['uwb_valid']:
                    bf.uwb_tag = frame['uwb_tag']
                    if frame['uwb_seq'] != bf.last_uwb_seq:
                        for aid, dist_m in frame['ranges_m'].items():
                            self.range((frame['uwb_tag'], aid, dist_m, frame['uwb_seq']), now, mac)
                        bf.last_uwb_seq = frame['uwb_seq']
                return 'telemetry'
            if kind == 'raw_imu':
                bf.raw_imu = frame
                bf.raw_imu_stamp = now
                bf.raw_imu_packets += 1
                bf.raw_imu_times.append(now)
                bf.armed, bf.flying = frame['armed'], frame['flying']
                bf.has_mag, bf.has_baro = frame['mag_valid'], frame['baro_valid']
                seq = frame['seq']
                if bf.raw_imu_last_seq is not None and seq != bf.raw_imu_last_seq:
                    gap = (seq - bf.raw_imu_last_seq - 1) & 0xFF
                    if gap < 128:
                        bf.raw_imu_dropped += gap
                bf.raw_imu_last_seq = seq
                return 'raw_imu'
        try:
            reading = parse_range(data.decode('ascii').strip())
        except UnicodeDecodeError:
            reading = None
        if reading:
            self.range(reading, now, mac)
            return 'range'
        self.unknown[mac] = dict(stamp=now, rssi=rssi, length=len(data))
        if len(self.unknown) > 128:
            del self.unknown[min(self.unknown, key=lambda k: self.unknown[k]['stamp'])]
        return 'unknown'

    def range(self, reading, now, mac=''):
        tag, aid, distance, cycle = reading
        a = self.anchors.setdefault(aid, AnchorEvidence(aid))
        old = a.ranges.get(tag)
        if old and old[:2] == (distance, cycle):
            return False
        if a.packets and 0.001 <= now-a.stamp <= 10:
            a.intervals.append(now-a.stamp)
        a.stamp = now
        a.packets += 1
        a.tags.add(tag)
        a.ranges[tag] = (distance, cycle, now)
        t = self.tags.setdefault(tag, dict(stamp=now, anchors=set(), packets=0, source=mac))
        t['stamp'], t['source'] = now, mac or t['source']
        t['anchors'].add(aid)
        t['packets'] += 1
        return True

    def stats(self, line):
        # Firmware's final RX=IO8 is a UART pin, not the numeric RX counter.
        for key, value in re.findall(r'(\w+)=([^ ,]+)', line):
            if value.isdecimal():
                self.gateway_stats[key] = int(value)

    def discovery_allowed(self, gateway, now):
        for bf in self.butterflies.values():
            if bf.status_packets > 0 and now-bf.status_stamp <= 5 and bf.bound_mac == gateway and bf.armed and not bf.caps & 1:
                return False
        return True


def parse_at(line):
    if line.startswith(('+CONFIG:', '+STATUS:')):
        prefix, body = line.split(':',1)
        fields = {}
        for item in body.split(','):
            if '=' in item:
                key, value = item.split('=',1)
                fields[key] = value
        return prefix[1:].lower(), fields
    if line.startswith('+ID:'):
        parts = line[4:].split(',')
        return 'id', dict(chip=parts[0],ok=len(parts)>1 and parts[1]=='SPI_OK')
    if line.startswith('+VERSION:'):
        return 'version', {'text':line[9:]}
    if line.startswith('+MAC:'):
        try:
            return 'mac', {'mac':mac_address(line[5:])}
        except ValueError:
            return None
    return None


def configuration_commands(current, target):
    """Apply only surfaced fields, preserving antenna/SPI calibration parameters."""
    role = target['ROLE']
    addr, anchors = int(target['ADDR']), int(target['ANCHORS'])
    channel, period = int(target['CH']), int(target['PERIOD_MS'])
    power = int(target.get('TXPWR',15))
    if role not in ('ANCHOR','TAG') or not 0 <= addr <= 255 or not 1 <= anchors <= 45:
        raise ValueError('角色、地址或基站数量无效')
    if role=='ANCHOR' and addr>=anchors:
        raise ValueError('基站地址必须小于基站数量')
    min_period = 50 if 'SWARM' in current else 100
    if not 1<=channel<=13 or not min_period<=period<=60000 or not 2<=power<=20:
        raise ValueError('信道、周期或功率超出范围')
    peer = mac_address(target['PEER'])
    for key in ('ESPNOW','AUTORUN'):
        if target[key] not in (0,1):
            raise ValueError('开关值无效')
    commands = ['AT+RUN=0','AT+ROLE=TAG',f'AT+ANCHORS={anchors}',f'AT+ADDR={addr}']
    if role=='ANCHOR':
        commands.append('AT+ROLE=ANCHOR')
    if 'SWARM' in current:
        swarm, tags = int(target.get('SWARM',current['SWARM'])), int(target.get('TAGS',current.get('TAGS',6)))
        if swarm not in (0,1) or not 1<=tags<=12 or (swarm and (anchors>4 or (role=='TAG' and not 1<=addr<=tags))):
            raise ValueError('多标签模式需最多 4 基站，标签地址在 1..TAGS 范围内')
        # Disable SWARM first if expanding beyond the four-anchor protocol.
        if anchors>4:
            commands.insert(1,'AT+SWARM=0')
        commands.extend([f'AT+SWARM={swarm}',f'AT+TAGS={tags}'])
    commands.extend([f'AT+PERIOD={period}',f'AT+CH={channel}',f'AT+PEER={peer}',
                     f'AT+ESPNOW={target["ESPNOW"]}',f'AT+AUTORUN={target["AUTORUN"]}'])
    if 'TXPWR' in current:
        commands.append(f'AT+TXPWR={power}')
    commands.extend(['AT+INIT','AT+SAVE'])
    if target['AUTORUN'] or current.get('RUN')=='1':
        commands.append('AT+RUN=1')
    commands.extend(['AT+CONFIG?','AT+STATUS?'])
    return commands


class DeviceLink(threading.Thread):
    """A selected USB BU01 port. Transactions wait for OK and abort on any error."""
    def __init__(self, port, events, factory=None):
        super().__init__(daemon=True,name='BU01 USB diagnostics')
        self.port,self.events,self.factory = port,events,factory
        self.closed = threading.Event()
        self.transactions = queue.Queue(maxsize=8)

    def emit(self,kind,**data):
        try:
            self.events.put_nowait(dict(kind=kind,port=self.port,stamp=time.monotonic(),**data))
        except queue.Full:
            pass

    def submit(self, commands):
        try:
            self.transactions.put_nowait(list(commands))
            return True
        except queue.Full:
            return False

    def _use_dtr(self):
        # ESP32-C3 native USB-Serial/JTAG (VID 0x303A) needs DTR=True for HWCDC output,
        # whereas USB-UART bridges (e.g. CH343 on ESP32-S3) must keep DTR=False/RTS=False.
        if self.factory is not None:
            return False
        try:
            from serial.tools import list_ports
            for info in list_ports.comports():
                if info.device.upper() == self.port.upper():
                    return info.vid == 0x303A
        except Exception:
            pass
        return False

    def run(self):
        conn=None
        try:
            use_dtr = self._use_dtr()
            if self.factory is None:
                import serial
                self.factory=serial.Serial
            conn=self.factory(port=None,baudrate=115200,timeout=.02,write_timeout=.3)
            conn.dtr=use_dtr;conn.rts=False;conn.port=self.port;conn.open()
            self.emit('device_connected')
            buffer=bytearray(); commands=[]; waiting=False; deadline=0.
            self.submit(['AT+VERSION?','AT+CONFIG?','AT+MAC?','AT+STATUS?'])
            while not self.closed.is_set():
                if not commands and not waiting:
                    try:
                        commands=self.transactions.get_nowait()
                        self.emit('device_busy',busy=True)
                    except queue.Empty:
                        pass
                if commands and not waiting:
                    command=commands.pop(0)
                    conn.write((command+'\r\n').encode('ascii'))
                    self.emit('device_tx',text=command)
                    waiting=True;deadline=time.monotonic()+3.
                chunk=conn.read(min(conn.in_waiting or 1,4096))
                for byte in chunk:
                    if byte==10:
                        line=buffer.decode('ascii','replace').strip();buffer.clear()
                        if line:
                            self.emit('device_line',text=line)
                        if waiting and (line=='OK' or line.startswith('ERROR:')):
                            waiting=False
                            if line.startswith('ERROR:'):
                                commands=[];self.emit('device_error',text='设备拒绝命令：'+line)
                            if not commands:
                                self.emit('device_busy',busy=False)
                    elif len(buffer)<4096:
                        buffer.append(byte)
                if waiting and time.monotonic()>deadline:
                    waiting=False;commands=[]
                    self.emit('device_error',text='BU01 未响应 AT 指令。检查是否为 C3 配置串口，或是否被其他程序占用。')
                    self.emit('device_busy',busy=False)
                self.closed.wait(.005)
        except Exception as exc:
            self.emit('device_error',text=str(exc))
        finally:
            if conn:
                conn.close()
            self.emit('device_closed')
