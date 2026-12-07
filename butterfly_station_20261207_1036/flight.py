"""Position estimation and waypoint guidance, separated from UI and serial I/O.

XY is UWB-derived using fresh barometric Z. Heading is direction of travel,
not body yaw. This is an experimental outer loop, not an onboard flight controller.
"""
from __future__ import annotations  # PEP 604 dataclass annotations on Python 3.9
from dataclasses import dataclass, field
import bisect
import math
import time

from fusion import ButterflyFusion
from model import Mission
from protocol import Stick, finite, parse_butterfly_frame, parse_range, rotate_sensor_to_body
from external import JUMP_SPEED, SAME_TICK_SLOP, accept_position, field_position

LAUNCH_TIMEOUT = 20.     # s：起飞指令后等待“升空 + 可靠航迹方向”的上限
LAND_TIMEOUT = 30.       # s：降落阶段总时长上限，超过即交给人工
LANDED_HEIGHT = 0.15     # m：高出起飞点地面不超过此值，判定已触地
LAND_STALL_HEIGHT = 0.3  # m：只有贴地时才允许用“不再下降”判定触地
LAND_MIN_DESCENT = 300   # 降落时的最小下降舵量，保证越过飞控 200 的死区
# 本轮现场临时定位参考面：UWB 解算不再等待/读取气压计高度，统一按 1.6 m 平面求 XY。
UWB_REFERENCE_HEIGHT = 1.6
# 自动航线转向：在单机标定的 turn_gain 之上再放大，并把 rx 偏移推到接近满舵。
# 手动摇杆不经过这两个常量；校准页的“自动航线”预览使用同一组数值。
AUTO_TURN_GAIN = 2.5     # 倍率：800 -> 2000，1350 -> 3375（随后被限幅）
AUTO_TURN_LIMIT = 2047   # counts：直接顶到满杆（rx=1 或 4095）
TAKEOFF_TURN_PRIME = .2  # s：起飞前先打一次满舵转向，随后再发起飞位、恢复中位
# 沿线跟踪（纯追踪）：航点先按 Catmull-Rom 样条拟合成平滑路径，再按前视距离取目标点。
PATH_SPACING = .10       # m：拟合路径的采样间距
PATH_LOOKAHEAD = .55     # m：基础前视距离
PATH_LOOKAHEAD_TIME = .65  # s：每 1 m/s 速度再往前多看的时间（速度越快、看得越远）
PATH_LOOKAHEAD_MIN = .35   # m：前视距离下限
PATH_LOOKAHEAD_MAX = 1.80  # m：前视距离上限
PATH_PREDICT = .30       # s：位置/航向滞后的预测补偿时间
PATH_PREDICT_MAX = .80   # m：预测点相对真实位置的最大前移量
PATH_FINAL_DISTANCE = 1.0  # m：到最后航点的剩余路径短于此值时切回追点，保证末端收敛
PATH_SPEED_MAX = 5.0     # m/s：超过此速度视为定位跳变，不用于预测


def wrap_angle(angle):
    return (angle + math.pi) % (2*math.pi) - math.pi


def auto_turn_rx(v, error):
    """Automatic-route steering command, stronger than the per-butterfly manual calibration."""
    offset = v.turn_gain * error * AUTO_TURN_GAIN
    offset = max(-AUTO_TURN_LIMIT, min(AUTO_TURN_LIMIT, offset))
    return round(2048 + v.turn_sign*offset)


def full_turn_rx(v, left):
    """Full-stick rx in the requested physical direction for this airframe's turn_sign."""
    if v.turn_sign < 0:
        return 1 if left else 4095
    return 4095 if left else 1


@dataclass
class RoutePath:
    """A route sampled along a Catmull-Rom spline through every waypoint."""
    points: list                    # [(x, y, z)] sampled every PATH_SPACING metres
    cumulative: list                # arc length at each sample, starting at 0
    waypoints: list                 # route waypoint each sample is heading for (UI progress)
    waypoint_indices: list          # sample indices that sit exactly on a route waypoint
    closed: bool
    total: float


def _catmull_rom(p0, p1, p2, p3, t):
    t2, t3 = t*t, t*t*t
    return (0.5*((2*p1[0])+(-p0[0]+p2[0])*t+(2*p0[0]-5*p1[0]+4*p2[0]-p3[0])*t2+(-p0[0]+3*p1[0]-3*p2[0]+p3[0])*t3),
            0.5*((2*p1[1])+(-p0[1]+p2[1])*t+(2*p0[1]-5*p1[1]+4*p2[1]-p3[1])*t2+(-p0[1]+3*p1[1]-3*p2[1]+p3[1])*t3))


def build_route_path(route, loop=False, bounds=None):
    """Fit a smooth curve through the waypoints and sample it by arc length.

    Catmull-Rom passes through every waypoint and is C1 continuous, so consecutive
    legs join without the sharp corner that point chasing has to discover late.
    A one-point route returns a single sample; the caller keeps point chasing for
    loops with fewer than three points. ``bounds`` = (min_x, min_y, max_x, max_y)
    optionally clamps the fitted curve inside the flyable area.
    """
    if not route:
        return RoutePath([], [0.], [], [], False, 0.)
    if len(route) == 1:
        p = route[0]
        return RoutePath([(p.x, p.y, p.z)], [0.], [0], [0], False, 0.)
    pts = [(w.x, w.y) for w in route]
    zs = [w.z for w in route]
    n = len(pts)
    closed = bool(loop) and n >= 3
    if closed:
        segments = n
        ctrl = lambda i: pts[i % n]
    else:
        segments = n-1
        ctrl = lambda i: pts[max(0, min(n-1, i))]
    samples, sample_wp = [], []
    samples.append((pts[0][0], pts[0][1], zs[0]))
    sample_wp.append(0)
    waypoint_indices = [0]
    for i in range(segments):
        j = (i+1) % n if closed else i+1
        p0, p1, p2, p3 = ctrl(i-1), pts[i], pts[j], ctrl(i+2)
        chord = math.hypot(p2[0]-p1[0], p2[1]-p1[1])
        steps = max(2, int(math.ceil(chord/PATH_SPACING)))
        for k in range(1, steps+1):
            t = k/steps
            x, y = _catmull_rom(p0, p1, p2, p3, t)
            z = zs[i] + (zs[j]-zs[i])*t
            if bounds:
                x = max(bounds[0], min(bounds[2], x))
                y = max(bounds[1], min(bounds[3], y))
            samples.append((x, y, z))
            sample_wp.append(j)
        waypoint_indices.append(len(samples)-1)
    cumulative = [0.]
    for a, b in zip(samples, samples[1:]):
        cumulative.append(cumulative[-1]+math.hypot(b[0]-a[0], b[1]-a[1]))
    return RoutePath(samples, cumulative, sample_wp, waypoint_indices, closed, cumulative[-1])


def solve_xy(anchors, distances, z, max_rms):
    """Known-height slant-range least squares, then nonlinear refinement."""
    if len(distances) < 3:
        raise ValueError('等待至少 3 个基站的新鲜测距')
    items = [(anchors[k], d) for k, d in distances.items() if k in anchors]
    if len(items) < 3:
        raise ValueError('可用基站不足 3 个')
    a0, r0 = items[0]
    rows, rhs = [], []
    for a, r in items[1:]:
        rows.append((2*(a[0]-a0[0]), 2*(a[1]-a0[1])))
        rhs.append(r0*r0-r*r+sum(t*t for t in a)-sum(t*t for t in a0)-2*(a[2]-a0[2])*z)

    def solve(rows, rhs):
        aa = sum(a*a for a, b in rows)
        ab = sum(a*b for a, b in rows)
        bb = sum(b*b for a, b in rows)
        ar = sum(a*r for (a, b), r in zip(rows, rhs))
        br = sum(b*r for (a, b), r in zip(rows, rhs))
        det = aa*bb-ab*ab
        if det <= max(aa*bb, 1)*1e-10:
            raise ValueError('可用基站几何条件不足，无法定位')
        return (ar*bb-br*ab)/det, (br*aa-ar*ab)/det

    x, y = solve(rows, rhs)
    for _ in range(15):
        jac, residuals = [], []
        for a, r in items:
            actual = max(1e-8, math.dist((x, y, z), a))
            jac.append(((x-a[0])/actual, (y-a[1])/actual))
            residuals.append(r-actual)
        dx, dy = solve(jac, residuals)
        if max(abs(dx), abs(dy)) > 10:
            raise ValueError('定位迭代不稳定')
        x, y = x+dx, y+dy
        if math.hypot(dx, dy) < 1e-6:
            break
    rms = math.sqrt(sum((math.dist((x, y, z), a)-r)**2 for a, r in items)/len(items))
    if not all(math.isfinite(v) for v in (x, y, rms)) or rms > max_rms:
        raise ValueError(f'测距残差超限：{rms:.2f} m')
    return x, y, rms


@dataclass
class Pose:
    x: float
    y: float
    z: float
    stamp: float
    rms: float = 0
    vx: float = 0.0
    vy: float = 0.0
    vz: float = 0.0
    mode: str = '静态解算'


@dataclass
class Runtime:
    ranges: dict = field(default_factory=dict)
    height: tuple | None = None
    height_source_stamp: float = -1e9
    height_source: str = ''
    pose: Pose | None = None
    course: float | None = None
    course_stamp: float = -1e9
    course_reference: Pose | None = None
    signature: object = None
    fusion: ButterflyFusion = field(default_factory=ButterflyFusion)
    beacon_stamp: float = -1e9
    telemetry_stamp: float = -1e9
    roll_deg: float | None = None
    pitch_deg: float | None = None
    heading_deg: float | None = None
    alt_baro_m: float | None = None
    baro_filtered_m: float | None = None
    uwb_valid: bool = False
    uwb_anchor_count: int = 0
    uwb_tag_report: int | None = None
    uwb_seq: int | None = None
    raw_imu_stamp: float = -1e9
    raw_imu: dict | None = None
    raw_imu_seq: int | None = None
    raw_imu_packets: int = 0
    raw_imu_dropped: int = 0
    has_mag: bool | None = None
    has_baro: bool | None = None
    alt_rel_m: float | None = None
    alt_abs_m: float | None = None
    imu_temp_c: float | None = None
    mount_deg: float | None = None
    battery: float = 0
    bound: bool = False
    flying: bool = False
    armed_report: bool = False
    rssi: int = 0
    delivery_stamp: float = -1e9
    delivery_fails: int = 0
    stick: Stick = field(default_factory=Stick)
    light_override_until: float = -1e9   # 闪灯识别等手动操作的短时覆盖；到期后恢复转向指示灯
    prime_until: float = 0.0             # 起飞前满舵预转的结束时刻
    prime_rx: int = 2048                 # 预转方向对应的满舵 rx
    control_active: bool = False
    state: str = '待连接'
    reason: str = '等待测距与气压计高度'
    running: bool = False
    waypoint: int = 0
    laps: int = 0
    takeoff_until: float = 0
    trail: list = field(default_factory=list)
    # 逐只解锁：只由操作员的“解锁”操作置位，状态帧里报告的解锁位不会把它置位。
    unlocked: bool = False
    # 起飞阶段：已发一键起飞，等飞控升空并飞出可靠航迹方向后自动进入航线。
    launching: bool = False
    launch_until: float = 0
    # 降落阶段：到达航线最后一个点后原地下降，贴地即停止扑翼。
    landing: bool = False
    land_since: float = 0
    land_mark: tuple = (0, 0.)
    land_at_end: bool = False
    ground_z: float = 0.
    # 外部定位（动捕 XYZ）：最近一次通过报文校验的样本、已评估过的样本时间、被剔除的跳变帧数。
    external: dict | None = None
    external_ok: dict | None = None  # the last sample the jump gate accepted: the one the position is based on
    external_wall: float = -1e9      # packet timestamp of the last sample taken for this rigid body (stops replays)
    external_used_stamp: float = -1e9
    external_dropped: int = 0
    speed: float = 0.0           # m/s：由前后两次定位估计的水平速度（转向提前用）
    path_index: int = 0          # 沿线跟踪：最近一次投影到的路径采样序号


class Fleet:
    def __init__(self, mission: Mission, demo=False):
        self.mission = mission.validate()
        self.demo = demo
        self.gateway_mac = ''
        self.link_ready = demo
        self.runtime = {v.number: Runtime() for v in mission.vehicles}
        self.notices = []
        self.external_seen = {}     # rigid body name -> (raw reading, monotonic seconds), for the calibration read buttons
        self.external_axis = None   # axis convention as the capture system declares it ('Z-up' / 'Y-up'), shown in the UI
        self.paths = {}             # vehicle number -> (route signature, RoutePath); rebuilt when the route changes

    def vehicle(self, number):
        return next(v for v in self.mission.vehicles if v.number == number)

    def note(self, text):
        self.notices.append(text)
        self.notices = self.notices[-100:]

    def ingest_radio(self, mac, data, rssi, now, wall):
        frame = parse_butterfly_frame(data)
        if frame:
            kind = frame['kind']
            if kind == 'status':
                # Never identify a butterfly by the untrusted payload MAC alone.
                for v in self.mission.vehicles:
                    if v.mac != mac or frame['mac'] != mac:
                        continue
                    r = self.runtime[v.number]
                    r.bound = bool(self.gateway_mac and frame['bound_mac'] == self.gateway_mac)
                    if not r.bound:
                        continue
                    r.beacon_stamp = now
                    if frame['battery_known'] or r.battery == 0:
                        r.battery = frame['battery']
                    r.flying, r.armed_report, r.rssi = frame['flying'], frame['armed'], rssi
                    if not r.control_active:
                        # Observing a flying butterfly must never send a fresh disarm by accident.
                        r.stick.armed = frame['armed']
                    if r.state == '待连接':
                        r.state = '待接管' if frame['armed'] else '待命'
                return
            if kind == 'telemetry':
                for v in self.mission.vehicles:
                    if v.mac != mac or frame['mac'] != mac:
                        continue
                    r = self.runtime[v.number]
                    prev_stamp = r.telemetry_stamp
                    r.telemetry_stamp = now
                    r.roll_deg = frame['roll_deg']
                    r.pitch_deg = frame['pitch_deg']
                    r.heading_deg = frame['heading_deg']
                    r.alt_baro_m = frame['alt_m']
                    r.uwb_valid = frame['uwb_valid']
                    r.uwb_anchor_count = frame['uwb_anchor_count']
                    r.rssi = rssi
                    if frame['battery_known']:
                        r.battery = frame['battery']
                    if r.bound:
                        r.flying, r.armed_report = frame['flying'], frame['armed']
                        if not r.control_active:
                            r.stick.armed = frame['armed']
                    if frame['uwb_valid']:
                        r.uwb_tag_report = frame['uwb_tag']
                        if frame['uwb_seq'] != r.uwb_seq:
                            if frame['uwb_tag'] == v.tag:
                                for aid, dist_m in frame['ranges_m'].items():
                                    self.ingest_range((v.tag, aid, dist_m, frame['uwb_seq']), now)
                            r.uwb_seq = frame['uwb_seq']
                    baro_disabled = (r.has_baro is False and 0 <= now - r.raw_imu_stamp <= 2.0)
                    external_fresh = (r.height_source == 'barometer' and r.height is not None
                                      and 0 <= now - r.height[1] <= self.mission.height_ttl)
                    if not baro_disabled and -0.3 <= frame['alt_m'] <= self.mission.ceiling:
                        if not external_fresh:
                            z_fused, _ = r.fusion.update_baro(frame['alt_m'], now, r_std=0.25, ceiling=self.mission.ceiling)
                            r.baro_filtered_m = z_fused
                            r.height = (z_fused, now, wall)
                            r.height_source = 'telemetry'
                        else:
                            r.baro_filtered_m = frame['alt_m']
                return
            if kind == 'raw_imu':
                for v in self.mission.vehicles:
                    if v.mac != mac or frame['mac'] != mac:
                        continue
                    r = self.runtime[v.number]
                    r.raw_imu_stamp = now
                    r.raw_imu = frame
                    r.raw_imu_packets += 1
                    seq = frame['seq']
                    if r.raw_imu_seq is not None and seq != r.raw_imu_seq:
                        gap = (seq - r.raw_imu_seq - 1) & 0xFF
                        if gap < 128:
                            r.raw_imu_dropped += gap
                    r.raw_imu_seq = seq
                    r.has_mag = frame['mag_valid']
                    r.has_baro = frame['baro_valid']
                    r.mount_deg = frame['mount_deg']
                    r.rssi = rssi
                    if frame['imu_valid']:
                        r.imu_temp_c = frame['temp_c']
                        acc_body = rotate_sensor_to_body(frame['acc_g'], frame['mount_deg'])
                        gyro_body = rotate_sensor_to_body(frame['gyro_dps'], frame['mount_deg'])
                        att_fresh = 0 <= now - r.telemetry_stamp <= 0.5
                        r.fusion.predict_imu(
                            now, acc_body, gyro_body,
                            r.roll_deg if att_fresh else None,
                            r.pitch_deg if att_fresh else None,
                        )
                        if r.course is not None and r.fusion.course is not None:
                            r.course = r.fusion.course
                    if frame['baro_valid']:
                        r.alt_rel_m = frame['alt_rel_m']
                        r.alt_abs_m = frame['alt_abs_m']
                    else:
                        r.alt_rel_m = None
                        r.alt_abs_m = None
                        if r.height_source == 'telemetry':
                            r.fusion.reset_z()
                            r.height = None
                            r.baro_filtered_m = None
                            r.reason = '飞控气压计不可用'
                return
        try:
            text = data.decode('utf-8').strip()
        except UnicodeDecodeError:
            return
        reading = parse_range(text)
        if reading:
            self.ingest_range(reading, now)
        elif text.startswith('{'):
            import json
            try:
                value = json.loads(text)
                if isinstance(value, dict) and any(v.mac == mac and v.tag == value.get('tag') for v in self.mission.vehicles):
                    self.ingest_height(value, now, wall)
            except ValueError:
                pass

    def ingest_range(self, reading, now):
        tag, anchor, distance, cycle = reading
        if anchor not in self.mission.anchors:
            return
        m = self.mission
        for v in self.mission.vehicles:
            if v.tag == tag:
                r = self.runtime[v.number]
                old = r.ranges.get(anchor)
                # Both tag and anchor may forward the same result: duplicates do not refresh age.
                if old and old[0] == distance and old[2] == cycle:
                    return
                r.ranges[anchor] = (distance, now, cycle)
                if r.fusion.xy_ready:
                    r.fusion.update_uwb_range(m.anchors[anchor], distance, UWB_REFERENCE_HEIGHT, now)

    def ingest_height(self, value, now, wall):
        if not isinstance(value, dict) or value.get('type') != 'height':
            return False
        if value.get('source') != 'barometer' or value.get('frame') != 'room' or value.get('unit') != 'm':
            return False
        if value.get('demo', False) is not self.demo:
            return False
        tag, z, stamp = value.get('tag'), value.get('z_m'), value.get('timestamp')
        if type(tag) is not int or not finite(stamp):
            return False
        age = wall-stamp
        if not 0 <= age <= self.mission.height_ttl:
            return False
        for v in self.mission.vehicles:
            if v.tag == tag:
                r = self.runtime[v.number]
                if stamp <= r.height_source_stamp:
                    return False
                if value.get('valid') is False:
                    r.fusion.reset_z()
                    r.height_source_stamp, r.height, r.height_source = stamp, None, ''
                    r.reason = '气压计报告高度无效'
                    return True
                if value.get('valid') is not True or not finite(z) or not 0 <= z <= self.mission.ceiling:
                    return False
                z_fused, _ = r.fusion.update_baro(z, now - age, r_std=0.05, ceiling=self.mission.ceiling)
                r.height_source_stamp = stamp
                r.height = (z_fused, now - age, stamp)
                r.height_source = 'barometer'
                return True
        return False

    def ingest_position(self, value, now, wall):
        """One external position packet. Recorded in every positioning mode (the calibration needs it too);
        True when it named one of our butterflies. Rejected packets change nothing."""
        try:
            name, raw, stamp, valid, frame, info = accept_position(value, self.mission, wall, self.demo)
        except ValueError:
            return False
        if info.get('axis'):
            self.external_axis = info['axis']
        if raw is not None:
            self.external_seen = {k: v for k, v in self.external_seen.items() if now-v[1] <= 5.0}
            self.external_seen[name] = (raw, now)
            while len(self.external_seen) > 100:
                self.external_seen.pop(next(iter(self.external_seen)))
        for v in self.mission.vehicles:
            if v.external_name == name:
                r = self.runtime[v.number]
                if stamp <= r.external_wall:      # older than, or a replay of, the last packet for this rigid body
                    return False
                r.external_wall = stamp
                sample = dict(name=name, raw=raw, stamp=now, wall=stamp, frame=frame, field=None, reason='', info=info)
                if not valid:
                    sample['reason'] = '动捕报告位置无效'
                else:
                    try:
                        sample['field'] = field_position(self.mission, frame, raw)
                    except ValueError as exc:
                        sample['reason'] = str(exc)
                r.external = sample
                return True
        return False

    def external_pose_fresh(self, number, now):
        """True while a butterfly has a usable external position: named, its latest sample valid and fresh,
        and the last accepted sample not yet expired (a discarded frame does not make the position unusable)."""
        v, r, m = self.vehicle(number), self.runtime[number], self.mission
        latest, accepted = r.external, r.external_ok
        return bool(v.external_name and latest and latest['field'] is not None
                    and -SAME_TICK_SLOP <= now-latest['stamp'] <= m.external_ttl
                    and accepted and -SAME_TICK_SLOP <= now-accepted['stamp'] <= m.external_ttl)

    def external_status(self, now):
        """One phrase for the top bar about the butterflies that have a rigid-body name."""
        named = [v for v in self.mission.vehicles if v.external_name]
        if not named:
            return '未填刚体名'
        return '数据正常' if all(self.external_pose_fresh(v.number, now) for v in named) else '等待数据'

    def _course_from(self, r, pose, now, source='测距'):
        """Course is the direction of travel: it updates once the position has moved 0.15 m since the last update.

        A displacement faster than 5 m/s between two fixes is a jump, not motion.
        """
        ref = r.course_reference
        if ref and pose.stamp > ref.stamp:
            dt = pose.stamp-ref.stamp
            displacement = math.hypot(pose.x-ref.x, pose.y-ref.y)
            if dt >= 0.08 and displacement/dt > 5:
                r.course_reference = None
                r.fusion.reset_xy()
                raise ValueError(f'定位跳变超过 5 m/s，请检查{source}')
            if displacement > max(0.15, pose.rms*3) and dt >= 0.08 and displacement/dt <= 5:
                measured = math.atan2(pose.y-ref.y, pose.x-ref.x)
                r.course = r.fusion.update_course(measured, now, weight=0.6)
                r.course_stamp = now
                r.course_reference = pose
            elif dt > 2:
                r.course_reference = pose
        elif ref is None:
            r.course_reference = pose
        if r.course is not None and r.fusion.course is not None:
            r.course = r.fusion.course

    def _locate_external(self, number, now):
        """External mode: the position is the last accepted motion-capture sample, nothing else.

        A sample that would mean moving faster than JUMP_SPEED from the last accepted position is discarded and
        counted, so a single bad frame never moves a flying butterfly; the fix expires with the last accepted one.
        """
        r, m, v = self.runtime[number], self.mission, self.vehicle(number)
        if not v.external_name:
            r.reason = '未填写动捕刚体名'
            return False
        s = r.external
        if not s or not -SAME_TICK_SLOP <= now-s['stamp'] <= m.external_ttl:
            r.reason = '等待外部定位数据' if not s else '外部定位数据过期'
            return False
        if s['field'] is None:
            r.reason = s['reason'] or '外部定位无效'
            return False
        if s['stamp'] != r.external_used_stamp:
            r.external_used_stamp = s['stamp']
            prev = r.pose
            dt = s['stamp']-prev.stamp if prev else None
            if prev and (dt <= 0 or math.dist(s['field'], (prev.x, prev.y, prev.z))/dt > JUMP_SPEED):
                r.external_dropped += 1
            else:
                if prev and dt > m.external_ttl:
                    r.course_reference = None      # back after a gap: the course restarts from this position
                x, y, z = s['field']
                vx = vy = vz = 0.0
                if prev and 0 < dt <= .5:
                    vx, vy, vz = (x-prev.x)/dt, (y-prev.y)/dt, (z-prev.z)/dt
                pose = Pose(x, y, max(0.0, z), s['stamp'], 0, vx, vy, vz, f'{m.external_vendor} 外部定位')
                self._course_from(r, pose, now, '外部定位')
                r.pose = pose
                r.external_ok = s
                if not r.trail or math.hypot(x-r.trail[-1][0], y-r.trail[-1][1]) > 0.04:
                    r.trail.append((x, y))
                    r.trail = r.trail[-600:]
        if not r.pose or not -SAME_TICK_SLOP <= now-r.pose.stamp <= m.external_ttl:
            r.reason = '外部定位数据过期'
            return False
        r.reason = ''
        return True

    def external_disagreement(self, number, now):
        """Preflight cross-check: one UWB fix against the external position.

        None when UWB cannot say anything, the cross-check is off, or the two agree.
        """
        r, m = self.runtime[number], self.mission
        fresh = {k: v for k, v in r.ranges.items() if 0 <= now-v[1] <= m.range_ttl}
        if m.external_agree <= 0 or not r.pose or len(fresh) < 3 or not r.height or not 0 <= now-r.height[1] <= m.height_ttl:
            return None
        try:
            x, y, _ = solve_xy(m.anchors, {k: v[0] for k, v in fresh.items()}, r.height[0], m.max_rms)
        except ValueError:
            return None
        gap = math.hypot(x-r.pose.x, y-r.pose.y)
        if gap <= m.external_agree:
            return None
        return f'{self.vehicle(number).name}：外部定位与机载 UWB 位置相差 {gap:.2f} m，请确认刚体对应与坐标标定'

    def locate(self, number, now):
        if self.mission.position_source == 'external':
            return self._locate_external(number, now)
        r, m = self.runtime[number], self.mission
        fresh = {k: v for k, v in r.ranges.items() if 0 <= now-v[1] <= m.range_ttl}
        if not fresh:
            r.reason = '等待至少 3 个基站的新鲜测距（当前 0 个）'
            return False
        # 本轮现场临时规则：定位不读取气压计高度，统一用 1.6 m 参考平面解算 XY；
        # 气压计只在新鲜时用于给 pose.z 保留真实高度（供降落等飞行逻辑），不参与拒绝判定。
        z = UWB_REFERENCE_HEIGHT
        pose_z = (r.height[0] if (not m.flat and r.height and 0 <= now-r.height[1] <= m.height_ttl)
                  else m.flat_height if m.flat else z)
        vz = 0.0
        signature = (round(z, 3), round(pose_z, 3), tuple(sorted(fresh.items())), r.fusion.xy_stamp)
        if signature == r.signature and r.pose:
            return 0 <= now-r.pose.stamp <= m.range_ttl
        try:
            need_init = (not r.fusion.xy_ready
                         or (now - r.fusion.full_fix_stamp) > m.range_ttl * 1.5
                         or r.fusion.consecutive_rejects >= 4)
            if need_init:
                x, y, rms = solve_xy(m.anchors, {k: v[0] for k, v in fresh.items()}, z, m.max_rms)
                if not (0 <= x <= m.width and 0 <= y <= m.depth):
                    raise ValueError('定位超出场地范围')
                r.fusion.init_xy(x, y, now, pos_std=max(0.15, rms))
                r.fusion.full_fix_stamp = max(v[1] for v in fresh.values())
                vx, vy = 0.0, 0.0
                stamp = max(v[1] for v in fresh.values())
                mode = 'UWB 1.6m 参考面（不使用高度）'
            else:
                r.fusion.predict_xy(now)
                x, y, vx, vy = r.fusion.x, r.fusion.y, r.fusion.vx, r.fusion.vy
                residuals = [(k, abs(math.dist((x, y, z), m.anchors[k]) - v[0])) for k, v in fresh.items()]
                if len(fresh) >= 3:
                    # Reject single-anchor multipath spikes when at least 2 other anchors agree with EKF.
                    inliers = [res for _, res in residuals if res <= max(0.85, m.max_rms * 2.5)]
                    if len(inliers) < 2:
                        inliers = [res for _, res in residuals]
                    rms = math.sqrt(sum(res * res for res in inliers) / len(inliers))
                    if not math.isfinite(rms) or rms > m.max_rms:
                        # Re-anchor EKF via nonlinear least squares if the state diverged.
                        x, y, rms = solve_xy(m.anchors, {k: v[0] for k, v in fresh.items()}, z, m.max_rms)
                        r.fusion.init_xy(x, y, now, pos_std=max(0.15, rms))
                        vx, vy = 0.0, 0.0
                    r.fusion.full_fix_stamp = max(v[1] for v in fresh.values())
                    mode = 'UWB 1.6m 参考面 EKF（不使用高度）'
                else:
                    rms = math.sqrt(sum(res * res for _, res in residuals) / len(residuals))
                    if not math.isfinite(rms) or rms > m.max_rms * 1.5:
                        raise ValueError(f'部分基站测距残差超限：{rms:.2f} m')
                    mode = f'EKF 维持 ({len(fresh)}基站)'
                stamp = max(v[1] for v in fresh.values())
                if not all(math.isfinite(val) for val in (x, y, z, rms)):
                    raise ValueError('融合定位数值异常')
                if not (0 <= x <= m.width and 0 <= y <= m.depth):
                    raise ValueError('定位超出场地范围')

            pose = Pose(x, y, pose_z, stamp, rms, vx, vy, vz, mode)
            self._course_from(r, pose, now)
            previous = r.pose
            if previous and 0.02 <= stamp-previous.stamp <= 1.:
                moved = math.hypot(x-previous.x, y-previous.y)/(stamp-previous.stamp)
                if moved <= 5:                            # a jump between two fixes is not speed
                    r.speed = moved if r.speed <= 0 else r.speed+.3*(moved-r.speed)
            r.pose = pose
            r.signature = signature
            r.reason = ''
            if not r.trail or math.hypot(x-r.trail[-1][0], y-r.trail[-1][1]) > 0.04:
                r.trail.append((x, y))
                r.trail = r.trail[-600:]
            return True
        except ValueError as exc:
            r.reason = str(exc)
            return False

    def online(self, number, now):
        r = self.runtime[number]
        return r.bound and 0 <= now-r.beacon_stamp <= 5

    def output_frames(self):
        if not self.link_ready:
            return {}
        return {v.mac: self.runtime[v.number].stick.pack() for v in self.mission.vehicles
                if self.runtime[v.number].bound and self.runtime[v.number].control_active}

    def in_flight(self, number):
        """Airborne, or inside one of the automatic phases."""
        r = self.runtime[number]
        return r.flying or r.launching or r.running or r.landing

    def ready_to_launch(self, number):
        """Unlocked by the operator, still on the floor, and not already flying."""
        r = self.runtime[number]
        return r.unlocked and r.stick.armed and not self.in_flight(number)

    def inside_xy(self, x, y):
        m = self.mission
        return m.margin <= x <= m.width-m.margin and m.margin <= y <= m.depth-m.margin

    def preflight(self, numbers, now):
        """Every reason these butterflies cannot be launched right now; [] when all may go.

        Nothing is armed, sent or started here, so the operator can be told what
        is missing before confirming a takeoff. launch() raises these same words.
        """
        self.mission.validate()
        failures = []
        for n in numbers:
            v, r = self.vehicle(n), self.runtime[n]
            if self.in_flight(n):
                failures.append(f'{v.name}：已在飞行中')
            elif not r.stick.armed or not r.unlocked:
                failures.append(f'{v.name}：尚未解锁，不会起飞')
            elif not v.route:
                failures.append(f'{v.name}：还没有航线，至少画一个降落点')
            elif not self.link_ready:
                failures.append('网关尚未完成 BF-GW/1 握手')
            elif not self.online(n, now):
                failures.append(f'{v.name}：未收到绑定到本网关的状态帧')
            elif not self.demo and not v.calibrated:
                failures.append(f'{v.name}：需完成实机转向与爬升校准')
            elif not self.locate(n, now):
                failures.append(f'{v.name}：{r.reason}')
            elif not self.inside_xy(r.pose.x, r.pose.y):
                failures.append(f'{v.name}：起飞位置超出可飞行边界')
            elif self.mission.external_position and (gap := self.external_disagreement(n, now)):
                failures.append(gap)
            elif not self.demo and (not r.armed_report or now-r.delivery_stamp > 1.0):
                failures.append(f'{v.name}：等待解锁状态与近期无线发送成功回执')
        return list(dict.fromkeys(failures))

    def _takeoff_prime_rx(self, v, r, now):
        """Full-stick direction for the pre-takeoff pulse: towards the first waypoint when known, else right."""
        right = full_turn_rx(v, False)
        if not v.route or r.pose is None:
            return right
        target = v.route[0]
        if math.hypot(target.x-r.pose.x, target.y-r.pose.y) < .05:
            return right
        if r.course is None or now-r.course_stamp > 2:
            return right
        error = wrap_angle(math.atan2(target.y-r.pose.y, target.x-r.pose.x)-r.course)
        if abs(error) < math.radians(2):
            return right
        return full_turn_rx(v, error > 0)

    def launch(self, numbers, now):
        """One-key takeoff for butterflies the operator unlocked, one by one.

        A butterfly that was never unlocked is refused here and never reaches
        the takeoff bit. Everything is checked before anything takes off.
        """
        failures = self.preflight(numbers, now)
        if failures:
            raise ValueError('\n'.join(failures))
        for n in numbers:
            v, r = self.vehicle(n), self.runtime[n]
            r.control_active = True
            r.trail.clear()
            # 降落判定以起飞时所在的地面高度为基准，不依赖气压计零点是否校准。
            r.ground_z = r.pose.z
            # 起飞前先朝第一个航点需要的方向打 0.2 秒满舵，再发起飞位并恢复控制。
            r.prime_until = now+TAKEOFF_TURN_PRIME
            r.prime_rx = self._takeoff_prime_rx(v, r, now)
            r.stick.rx, r.stick.ry = r.prime_rx, 2048
            r.takeoff_until = now+.3
            r.launching, r.launch_until = True, now+LAUNCH_TIMEOUT
            r.running, r.landing, r.waypoint, r.laps, r.land_at_end = False, False, 0, 0, True
            r.path_index = 0
            r.state = '起飞中'

    def _landed(self, number, text=''):
        """Touchdown confirmed (or, with height switched off, the last point reached): clear the arm bit,
        which stops the wings."""
        r = self.runtime[number]
        r.launching = r.running = r.landing = False
        r.stick = Stick(light=r.stick.light)
        r.unlocked = False
        r.control_active = True
        r.state = '已降落'
        self.note(text or f'{self.vehicle(number).name}：已在降落点触地，停止扑翼。')

    def report_delivery(self, mac, success, now):
        for v in self.mission.vehicles:
            if v.mac == mac:
                r = self.runtime[v.number]
                if success:
                    r.delivery_stamp, r.delivery_fails = now, 0
                else:
                    r.delivery_fails += 1

    def start(self, numbers, now):
        self.mission.validate()
        failures = []
        for n in numbers:
            v, r = self.vehicle(n), self.runtime[n]
            if len(v.route) < 2:
                failures.append(f'{v.name}：请至少设置 2 个航点')
            elif not self.link_ready:
                failures.append('网关尚未完成 BF-GW/1 握手')
            elif not self.online(n, now):
                failures.append(f'{v.name}：未收到绑定到本网关的状态帧')
            elif not self.demo and not v.calibrated:
                failures.append(f'{v.name}：需完成实机转向与爬升校准')
            elif not self.locate(n, now):
                failures.append(f'{v.name}：{r.reason}')
            elif r.course is None or now-r.course_stamp > 2:
                failures.append(f'{v.name}：等待移动产生可靠航迹方向')
            elif not r.stick.armed or (not self.demo and not r.flying):
                failures.append(f'{v.name}：请先解锁起飞，确认飞行状态')
            elif not self.demo and (not r.armed_report or now-r.delivery_stamp > 1.0):
                failures.append(f'{v.name}：等待解锁状态与近期无线发送成功回执')
            elif not (self.inside_xy(r.pose.x, r.pose.y) if self.mission.flat
                      else self.mission.contains(r.pose.x, r.pose.y, r.pose.z)):
                failures.append(f'{v.name}：当前位置超出可飞行边界')
        if failures:
            raise ValueError('\n'.join(dict.fromkeys(failures)))
        for n in numbers:
            r = self.runtime[n]
            r.control_active = True
            r.trail.clear()
            r.running, r.waypoint, r.laps, r.state = True, 0, 0, '航线执行'
            r.path_index = 0
            # 旧入口（人工起飞后再执行航线）：循环航线不降落，其余终点转为降落。
            r.land_at_end = not self.vehicle(n).loop

    def pause(self, numbers, reason='已退出航线，摇杆回中；飞行中请人工接管'):
        for n in numbers:
            r = self.runtime[n]
            was_running = r.running or r.launching or r.landing
            r.running = r.launching = r.landing = False
            r.stick.rx = r.stick.ry = 2048
            r.state = '人工接管' if r.stick.armed else '待命'
            r.reason = reason
            if was_running:
                self.note(f'{self.vehicle(n).name}：{reason}')

    def stop(self, numbers):
        self.pause(numbers, '已发停止指令：停止扑翼，不等于降落')
        for n in numbers:
            r = self.runtime[n]
            r.stick = Stick()
            r.control_active = True
            r.takeoff_until = 0
            r.unlocked = False
            r.state = '已停止'

    def _launching(self, v, r, p, now):
        """One-key takeoff sent: hold the sticks centred until the track is trustworthy."""
        n = v.number
        if not self.inside_xy(p.x, p.y):
            self.pause([n], '已到达场地边界，请接管')
        elif now > r.launch_until:
            self.pause([n], f'起飞后 {LAUNCH_TIMEOUT:g} 秒内未升空或未取得可靠航迹方向；仍在地面可重新起飞')
            if not r.flying:
                r.state = '已解锁'
        else:
            r.stick.rx = r.stick.ry = 2048
            if r.flying and r.course is not None and now-r.course_stamp <= 2:
                r.launching, r.running, r.state = False, True, '航线执行'
                self.note(f'{v.name}：已升空，沿航线飞往降落点。')

    def _landing(self, v, r, p, now):
        """Over the last waypoint: hold above it and descend until the floor is reached."""
        n, m = v.number, self.mission
        if not self.inside_xy(p.x, p.y):
            self.pause([n], '已到达场地边界，请接管')
            return
        target = v.route[-1]
        distance = math.hypot(target.x-p.x, target.y-p.y)
        if distance > m.arrival_radius and r.course is not None and now-r.course_stamp <= 2:
            # Still drifting away from the landing spot: steer back while there is a usable track.
            error = wrap_angle(math.atan2(target.y-p.y, target.x-p.x)-r.course)
            r.stick.rx = round(2048 + v.turn_sign*max(-1500, min(1500, v.turn_gain*error)))
        else:
            r.stick.rx = 2048  # right above the spot: come straight down, no turning
        height = p.z-r.ground_z
        r.stick.ry = round(2048-max(LAND_MIN_DESCENT, min(1400, v.climb_gain*max(0., height))))
        if now-r.land_mark[0] >= 1.0:
            # Dive commanded for a full second without losing height, and already this
            # low: that is the floor even if the barometer zero is a few cm off.
            if height <= LAND_STALL_HEIGHT and r.land_mark[1]-p.z < 0.05:
                self._landed(n)
                return
            r.land_mark = (now, p.z)
        if height <= LANDED_HEIGHT:
            self._landed(n)
        elif now-r.land_since > LAND_TIMEOUT:
            self.pause([n], f'降落超过 {LAND_TIMEOUT:g} 秒仍未触地，请人工接管')

    def route_path(self, v):
        """Fitted, cached path for this butterfly's route; rebuilt when the route or mode changes."""
        key = (self.mission.route_mode,
               tuple((round(w.x, 6), round(w.y, 6), round(w.z, 6)) for w in v.route),
               bool(v.loop))
        entry = self.paths.get(v.number)
        if entry is None or entry[0] != key:
            m = self.mission
            bounds = (m.margin, m.margin, m.width-m.margin, m.depth-m.margin)
            entry = (key, build_route_path(v.route, v.loop, bounds))
            self.paths[v.number] = entry
        return entry[1]

    @staticmethod
    def _travel_velocity(r, p):
        """Best horizontal velocity for the prediction: EKF/external velocity, else course x speed."""
        vx, vy = p.vx, p.vy
        speed = math.hypot(vx, vy)
        if not (.05 <= speed <= PATH_SPEED_MAX) and r.speed > .05 and r.course is not None:
            vx, vy, speed = math.cos(r.course)*r.speed, math.sin(r.course)*r.speed, r.speed
        if not math.isfinite(speed) or speed > PATH_SPEED_MAX:
            return 0., 0., 0.
        return vx, vy, speed

    def _advance_path(self, r, path, p):
        """Project the predicted position onto the path and advance the progress index.

        The prediction (position lag) plus the lookahead distance is what makes the turn
        start before the corner: the target point is already on the next leg.
        """
        vx, vy, speed = self._travel_velocity(r, p)
        px, py = p.x+vx*PATH_PREDICT, p.y+vy*PATH_PREDICT
        dx, dy = px-p.x, py-p.y
        shift = math.hypot(dx, dy)
        if shift > PATH_PREDICT_MAX:
            px, py = p.x+dx/shift*PATH_PREDICT_MAX, p.y+dy/shift*PATH_PREDICT_MAX
        last = len(path.points)-1
        old = r.path_index
        if old < 0:
            candidates = list(range(0, last+1))       # just switched mode mid-route: project globally
        elif path.closed:
            span = last                       # the closing sample duplicates the first one
            candidates = [((old+k) % span) for k in range(-15, 81)]
        else:
            candidates = list(range(max(0, old-15), min(last, old+80)+1))
        best = min(candidates, key=lambda i: (path.points[i][0]-px)**2+(path.points[i][1]-py)**2)
        if path.closed and old >= span*.7 and best <= span*.3:
            r.laps += 1
        # Sitting on a route waypoint means it has been reached: move progress one sample on,
        # so the shown leg and the final landing check agree with the old point-chasing semantics.
        if (best in path.waypoint_indices
                and math.hypot(p.x-path.points[best][0], p.y-path.points[best][1]) <= self.mission.arrival_radius):
            if path.closed:
                best = (best+1) % span
            elif best < last:
                best += 1
        r.path_index = best
        return best, speed

    @staticmethod
    def _path_target(path, s):
        """Point at arc length s; wraps for a closed loop, clamps at the end of an open route."""
        if path.total <= 0:
            return path.points[-1]
        s = s % path.total if path.closed else max(0., min(path.total, s))
        i = max(0, min(len(path.points)-2, bisect.bisect_right(path.cumulative, s)-1))
        span = path.cumulative[i+1]-path.cumulative[i]
        t = 0. if span <= 0 else (s-path.cumulative[i])/span
        a, b = path.points[i], path.points[i+1]
        return (a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t, a[2]+(b[2]-a[2])*t)

    def _path_guidance(self, v, r, p, now):
        """Pure pursuit along the fitted spline; the last metre falls back to chasing the real point."""
        n, m = v.number, self.mission
        path = self.route_path(v)
        if not path.points:
            self.pause([n], '没有可跟踪的航线，请接管')
            return
        index, speed = self._advance_path(r, path, p)
        r.waypoint = path.waypoints[index]
        target = v.route[-1]
        remaining = path.total-path.cumulative[index]
        final = (not path.closed) and (len(v.route) == 1 or remaining <= PATH_FINAL_DISTANCE
                                       or index >= len(path.points)-1)
        if final:
            # 只剩最后一点：不再看路径，直接追真实落点，保证末端收敛。
            near = math.hypot(target.x-p.x, target.y-p.y) <= m.arrival_radius
            if near:
                if m.flat:
                    self._landed(n, f'{v.name}：已到达降落点，直接上锁停止扑翼（未使用高度，从当前高度落下）。')
                else:
                    r.running, r.landing, r.land_since, r.land_mark = False, True, now, (now, p.z)
                    r.state = '降落中'
                    self.note(f'{v.name}：到达降落点，开始下降。')
                return
            desired = math.atan2(target.y-p.y, target.x-p.x)
            aim_z = target.z
        else:
            look = max(PATH_LOOKAHEAD_MIN, min(PATH_LOOKAHEAD_MAX,
                                              PATH_LOOKAHEAD+speed*PATH_LOOKAHEAD_TIME))
            qx, qy, aim_z = self._path_target(path, path.cumulative[index]+look)
            desired = math.atan2(qy-p.y, qx-p.x)
        r.stick.rx = auto_turn_rx(v, wrap_angle(desired-r.course))
        if m.flat:
            r.stick.ry = 2048
        else:
            dz = aim_z-p.z
            r.stick.ry = round(2048+(0 if abs(dz) < .1 else max(-1400, min(1400, v.climb_gain*dz))))

    def _guidance(self, v, r, p, now):
        n, m = v.number, self.mission
        inside = self.inside_xy(p.x, p.y) if m.flat else m.contains(p.x, p.y, p.z)
        if not inside:
            self.pause([n], '已到达场地边界，请接管')
            return
        if m.route_mode == 'path' and (not v.loop or len(v.route) >= 3):
            self._path_guidance(v, r, p, now)
            return
        target = v.route[r.waypoint]
        last = r.land_at_end and r.waypoint == len(v.route)-1
        near = math.hypot(target.x-p.x, target.y-p.y) <= m.arrival_radius
        if last and near:
            if m.flat:
                # Height is off: nothing here can tell the floor from the air, so the wings stop over the point.
                self._landed(n, f'{v.name}：已到达降落点，直接上锁停止扑翼（未使用高度，从当前高度落下）。')
            else:
                r.running, r.landing, r.land_since, r.land_mark = False, True, now, (now, p.z)
                r.state = '降落中'
                self.note(f'{v.name}：到达降落点，开始下降。')
            return
        # 转向滞后补偿（可选）：turn_lead 是操作者按实机实测填的补偿时间，不是固定常数。按当前速度
        # 往前看 turn_lead 秒，那个“提前点”到了或过了这个航点，就当作已到达，提前切到下一个航点并
        # 从提前点开始对准它。最后一个航点不提前：降落（或上锁）只认真实位置。
        lead = not last and m.turn_lead > 0 and r.speed > .3
        qx, qy = p.x, p.y
        if lead:
            qx, qy = p.x+math.cos(r.course)*r.speed*m.turn_lead, p.y+math.sin(r.course)*r.speed*m.turn_lead
            dx, dy = target.x-qx, target.y-qy
            if math.hypot(dx, dy) <= m.arrival_radius or dx*math.cos(r.course)+dy*math.sin(r.course) < 0:
                near = True
        if near and (m.flat or lead or abs(target.z-p.z) <= m.arrival_height):
            r.waypoint += 1
            if r.waypoint >= len(v.route):
                if v.loop and not r.land_at_end:
                    r.waypoint = 0
                    r.laps += 1
                else:
                    r.waypoint = len(v.route)-1
            target = v.route[r.waypoint]
            if r.land_at_end and r.waypoint == len(v.route)-1:
                lead, qx, qy = False, p.x, p.y      # the final approach is steered from where the butterfly really is
        desired = math.atan2(target.y-qy, target.x-qx)
        error = wrap_angle(desired-r.course)
        r.stick.rx = auto_turn_rx(v, error)
        if m.flat:
            r.stick.ry = 2048       # 高度关闭：不发升降舵，蝴蝶保持自己飞控的高度
        else:
            dz = target.z-p.z
            r.stick.ry = round(2048 + (0 if abs(dz) < 0.1 else max(-1400, min(1400, v.climb_gain*dz))))

    def tick(self, now):
        m = self.mission
        for v in m.vehicles:
            n, r = v.number, self.runtime[v.number]
            r.stick.takeoff = now < r.takeoff_until
            valid = self.locate(n, now)
            if not (r.launching or r.running or r.landing):
                continue
            # Gates shared by every automatic phase: link, delivery receipts, then position.  Any bad tick
            # exits at once; there is no three-second "ride it out" guard that centres the sticks.
            if not self.link_ready or not self.online(n, now):
                self.pause([n], '控制链路或状态回传中断，请接管')
                continue
            if not self.demo and (r.delivery_fails >= 5 or now-r.delivery_stamp > 1.0):
                self.pause([n], '无线下行连续失败或发送回执过期，请接管')
                continue
            if not valid:
                self.pause([n], r.reason or '定位数据过期，请接管')
                continue
            if r.running and (r.course is None or now-r.course_stamp > 2):
                self.pause([n], '航迹方向过期，请接管')
                continue
            if r.launching:
                self._launching(v, r, r.pose, now)
            elif r.landing:
                self._landing(v, r, r.pose, now)
            else:
                self._guidance(v, r, r.pose, now)
            if now < r.prime_until and (r.launching or r.running):
                # 起飞后的前 0.2 秒强制满舵，覆盖同一拍里 _launching/_guidance 的中位或小舵量。
                # 只改 rx，不动 ry：该爬升/定高就继续。
                r.stick.rx = r.prime_rx
        # Separation monitoring exits guidance; this is not predictive collision avoidance.
        active = [(v.number, self.runtime[v.number]) for v in m.vehicles]
        for i, (na, a) in enumerate(active):
            for nb, b in active[i+1:]:
                if not (a.running or b.running) or not a.pose or not b.pose:
                    continue
                if now-a.pose.stamp > m.pose_ttl or now-b.pose.stamp > m.pose_ttl:
                    continue
                if math.dist((a.pose.x, a.pose.y, a.pose.z), (b.pose.x, b.pose.y, b.pose.z)) < m.min_separation:
                    self.pause([na, nb], '机间距离低于设定值，请人工避让')
