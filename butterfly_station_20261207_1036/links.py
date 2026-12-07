"""Nonblocking serial/UDP links and deterministic synthetic UWB/barometer data."""
import json
import math
import queue
import random
import socket
import threading
import time

from model import launch_spot
from protocol import (LineDecoder, STICK_DEADZONE, Stick, UWB_RANGE_INVALID, command_line,
                      raw_imu_frame, status_frame, telemetry_frame)


class SerialLink(threading.Thread):
    def __init__(self, port, baud, events, serial_factory=None):
        super().__init__(daemon=True, name='Butterfly gateway serial')
        self.port, self.baud, self.events = port, baud, events
        self.factory = serial_factory
        self.closed = threading.Event()
        self.priority = queue.Queue(maxsize=32)
        self.lock = threading.Lock()
        self.latest = {}
        self.latest_stamp = 0
        self.frames_sent = 0

    def emit(self, kind, **values):
        event = dict(kind=kind, stamp=time.monotonic(), wall=time.time(), **values)
        try:
            self.events.put_nowait(event)
        except queue.Full:
            try:
                self.events.get_nowait()
            except queue.Empty:
                pass
            try:
                self.events.put_nowait(event)
            except queue.Full:
                pass

    def controls(self, frames, now):
        with self.lock:
            self.latest = dict(frames)
            self.latest_stamp = now

    def one_shot(self, mac, data):
        try:
            self.priority.put_nowait((mac, data))
            return True
        except queue.Full:
            return False

    def run(self):
        conn = None
        try:
            if self.factory is None:
                import serial
                self.factory = serial.Serial
            conn = self.factory(port=None, baudrate=self.baud, timeout=0, write_timeout=0.12,
                                xonxoff=False, rtscts=False, dsrdtr=False)
            conn.dtr, conn.rts = False, False
            conn.port = self.port
            conn.open()
            self.emit('connected', port=self.port)
            decoder = LineDecoder()
            rr, request, next_tx, next_ping, next_status = 0, 0, 0., 0., 0.
            pending = {}
            while not self.closed.is_set():
                now = time.monotonic()
                if now >= next_ping:
                    conn.write(b'HELLO\nPING\n')
                    next_ping = now+0.25
                if now >= next_status:
                    conn.write(b'STATUS\n')
                    next_status = now+1.0
                waiting = conn.in_waiting
                if waiting:
                    for event in decoder.feed(conn.read(min(waiting, 16384))):
                        if event['kind'] in ('done', 'err'):
                            try:
                                req = int(event['text'].split()[1])
                                destination = pending.pop(req, None)
                                if destination:
                                    event['mac'] = destination[0]
                            except (ValueError, IndexError):
                                pass
                        self.emit('received', event=event)
                frame = None
                try:
                    frame = self.priority.get_nowait()
                except queue.Empty:
                    pass
                if frame is None and now >= next_tx:
                    with self.lock:
                        items = list(self.latest.items()) if now-self.latest_stamp <= 0.3 else []
                    if items:
                        frame = items[rr % len(items)]
                        rr += 1
                        interval = 0.02 if len(items) <= 3 else max(0.006, 0.060/len(items))
                        next_tx = now+interval
                if frame:
                    request = (request+1) & 0xFFFFFFFF
                    conn.write(command_line(*frame, request))
                    pending[request] = (frame[0], now)
                    pending = {key: value for key, value in pending.items() if now-value[1] < 2.0}
                    self.frames_sent += 1
                self.closed.wait(0.002)
        except Exception as exc:
            if not self.closed.is_set():
                self.emit('error', text=f'串口已中断：{exc}')
        finally:
            if conn:
                conn.close()
            self.emit('closed')


class HeightLink(threading.Thread):
    def __init__(self, port, events):
        super().__init__(daemon=True, name='Barometer height interface')
        self.port, self.events = port, events
        self.closed = threading.Event()

    def run(self):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(('127.0.0.1', self.port))
                sock.settimeout(0.1)
                self.events.put_nowait(dict(kind='height_ready', port=self.port))
                while not self.closed.is_set():
                    try:
                        data, _ = sock.recvfrom(8192)
                    except socket.timeout:
                        continue
                    try:
                        value = json.loads(data)
                        self.events.put_nowait(dict(kind='height', value=value,
                                                    stamp=time.monotonic(), wall=time.time()))
                    except (ValueError, UnicodeDecodeError, queue.Full):
                        pass
        except (OSError, queue.Full) as exc:
            try:
                self.events.put_nowait(dict(kind='height_error', text=str(exc)))
            except queue.Full:
                pass


class PositionLink(threading.Thread):
    """Local UDP JSON input for external positions: one packet per rigid body, sent by vicon_bridge.py.

    Independent of the gateway and of HeightLink, bound to 127.0.0.1 only. `port` is the port actually bound;
    the ready event carries it, so tests can ask for an ephemeral port with 0.
    """

    def __init__(self, port, events):
        super().__init__(daemon=True, name='External position interface')
        self.port, self.events = port, events
        self.closed = threading.Event()

    def run(self):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(('127.0.0.1', self.port))
                self.port = sock.getsockname()[1]
                sock.settimeout(0.1)
                self.events.put_nowait(dict(kind='position_ready', port=self.port))
                while not self.closed.is_set():
                    try:
                        data, _ = sock.recvfrom(8192)
                    except socket.timeout:
                        continue
                    # One bad datagram (not JSON, not a dict, deeper nesting than the decoder can take) is
                    # dropped; it must never end the thread, or the port stays dead until the workbench restarts.
                    try:
                        value = json.loads(data)
                        if isinstance(value, dict):
                            self.events.put_nowait(dict(kind='position', value=value,
                                                        stamp=time.monotonic(), wall=time.time()))
                    except Exception:
                        pass
        except (OSError, queue.Full) as exc:
            try:
                self.events.put_nowait(dict(kind='position_error', text=str(exc)))
            except queue.Full:
                pass


class Simulator:
    """Synthetic sensor inputs run through the same estimator as real sensors.

    Simulated dynamics are illustrative; they are NOT butterfly calibration.
    """
    MAC = '02:42:FF:00:00:01'
    GROUND = 0.      # m: floor level, the room frame's Z=0
    CLIMB_RATE = .5  # m/s: modelled one-key takeoff, like the flight controller's own climb
    FALL_RATE = 1.5  # m/s: wings stopped in the air

    def __init__(self, mission):
        self.mission = mission
        self.rng = random.Random(41)
        self.positions = {}
        self.controls = {}
        self.cycle = 0
        self.sensor_due = 0
        self.raw_due = 0
        self.beacon_due = 0
        self.raw_seq = {}
        self.arm_alt = {}
        self.taken_off = {}  # number -> altitude the modelled one-key takeoff climbs to
        self.climbing = set()  # numbers still inside that takeoff climb (sticks ignored)
        self.extra = 0         # butterflies registered after the demo started
        self.emitted_frames = []
        for index, v in enumerate(mission.vehicles):
            self.place(v.number, index, len(mission.vehicles))

    def place(self, number, index, count):
        """Park one butterfly on the floor in the front row, facing into the field."""
        x, y = launch_spot(self.mission, index, count)
        self.positions[number] = [x, y, self.GROUND, math.pi/2, 0.]
        self.raw_seq[number] = 0

    def park_extra(self, number):
        """A butterfly registered during a demo joins from a free spot behind the front row."""
        m = self.mission; k = self.extra; self.extra += 1
        self.positions[number] = [m.margin+(m.width-2*m.margin)*((k%3)+1)/4, m.margin+1.5+(k//3)*1.,
                                  self.GROUND, math.pi/2, 0.]
        self.raw_seq[number] = 0

    def flying(self, number):
        p = self.positions[number]
        return number in self.taken_off and (p[2] > self.GROUND+.05 or p[4] > 0.15)

    def tick(self, fleet, dt, now, wall):
        fleet.gateway_mac, fleet.link_ready = self.MAC, True
        dt = min(dt, 0.1)
        self.emitted_frames = []
        for v in self.mission.vehicles:
            n = v.number
            r = fleet.runtime[n]
            p = self.positions[n]
            if r.stick.armed and n not in self.arm_alt:
                self.arm_alt[n] = p[2]
            elif not r.stick.armed:
                self.arm_alt.pop(n, None)
                self.taken_off.pop(n, None)
                self.climbing.discard(n)
            if r.stick.armed and r.stick.takeoff and n not in self.taken_off:
                # Rising edge of the one-key takeoff bit; unlocked butterflies never get here.
                self.taken_off[n] = min(v.route[0].z if v.route else 1., 1.2)
                self.climbing.add(n)
            flown = n in self.taken_off
            climbing = n in self.climbing
            if climbing and p[2] >= self.taken_off[n]-.02:
                self.climbing.discard(n)  # climb over: from here the sticks rule
                climbing = False
            descending = r.stick.ry < 2048-STICK_DEADZONE
            if climbing:
                p[2] += self.CLIMB_RATE*dt
            elif not flown:
                p[2] = max(self.GROUND, p[2]-self.FALL_RATE*dt)
            else:
                p[2] += (r.stick.ry-2048)/1000*0.7*dt
            p[2] = max(self.GROUND, min(self.mission.ceiling-0.1, p[2]))
            # Wings are stopped on the floor, and a descent close to it (the landing) slows down.
            clearance = min(1., max(0., (p[2]-self.GROUND)/.4))
            landing = descending and p[2] < self.GROUND+.6
            desired_speed = (.85 if flown else 0.)*(.35 if landing else 1.)*clearance
            p[4] += (desired_speed-p[4])*min(1., dt*4)
            p[3] += -(r.stick.rx-2048)/800*1.6*dt
            p[0] += math.cos(p[3])*p[4]*dt
            p[1] += math.sin(p[3])*p[4]*dt
        if now >= self.sensor_due:
            self.sensor_due = now+0.1
            self.cycle += 1
            for v in self.mission.vehicles:
                r = fleet.runtime[v.number]
                p = self.positions[v.number]
                rssi = -45-v.number*3
                fleet.ingest_height(dict(type='height', tag=v.tag, z_m=p[2], timestamp=wall,
                                         valid=True, source='barometer', frame='room', unit='m', demo=True), now, wall)
                range_cm = [UWB_RANGE_INVALID] * 4
                dists = {}
                for aid, xyz in self.mission.anchors.items():
                    distance = max(0.01, math.dist(p[:3], xyz)+self.rng.gauss(0, 0.008))
                    dists[aid] = distance
                    if 0 <= aid < 4:
                        range_cm[aid] = min(65534, round(distance * 100))
                roll = -(r.stick.rx - 2048) / 2048.0 * 15.0
                pitch = (r.stick.ry - 2048) / 2048.0 * 12.0
                heading = math.degrees(p[3]) % 360.0
                tframe = telemetry_frame(
                    v.mac, roll_deg=roll, pitch_deg=pitch, heading_deg=heading,
                    alt_m=p[2], range_cm=tuple(range_cm), uwb_seq=self.cycle & 0xFF,
                    uwb_tag=v.tag, battery=820, armed=r.stick.armed, flying=self.flying(v.number),
                )
                fleet.ingest_radio(v.mac, tframe, rssi, now, wall)
                for aid, distance in dists.items():
                    fleet.ingest_range((v.tag, aid, distance, self.cycle), now)
                self.emitted_frames.append((v.mac, tframe, rssi))
        if now >= self.raw_due:
            self.raw_due = now+0.05
            for v in self.mission.vehicles:
                r = fleet.runtime[v.number]
                p = self.positions[v.number]
                rssi = -45-v.number*3
                seq = self.raw_seq.get(v.number, 0)
                self.raw_seq[v.number] = (seq + 1) & 0xFF
                yaw_rate = -(r.stick.rx - 2048) / 800.0 * math.degrees(1.6)
                alt_rel = p[2] - self.arm_alt.get(v.number, p[2])
                rframe = raw_imu_frame(
                    v.mac, seq=seq,
                    gyro_dps=(0.0, 0.0, yaw_rate),
                    mag_uT=(25.0 * math.cos(p[3]), 25.0 * math.sin(p[3]), -40.0),
                    acc_mg=(0, 0, 1000),
                    alt_rel_m=alt_rel, alt_abs_m=45.0 + p[2],
                    temp_c=31.5, mount_deg=180.0,
                    armed=r.stick.armed, flying=self.flying(v.number),
                    mag_valid=True, baro_valid=True, imu_valid=True,
                )
                fleet.ingest_radio(v.mac, rframe, rssi, now, wall)
                self.emitted_frames.append((v.mac, rframe, rssi))
        if now >= self.beacon_due:
            self.beacon_due = now+1.0
            for v in self.mission.vehicles:
                r = fleet.runtime[v.number]
                rssi = -45-v.number*3
                data = status_frame(v.mac, self.MAC, v.name, armed=r.stick.armed,
                                    flying=self.flying(v.number))
                fleet.ingest_radio(v.mac, data, rssi, now, wall)
                self.emitted_frames.append((v.mac, data, rssi))
