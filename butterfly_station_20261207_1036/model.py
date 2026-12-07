"""Validated, portable mission configuration. All distances are metres."""
from dataclasses import dataclass, field, asdict
import json
import math
from pathlib import Path
import os
import shutil
import tempfile
import time

from protocol import mac_address, BROADCAST, finite

COLORS = ('#007E87', '#B34E27', '#6751A2', '#3B7C3F', '#B34773', '#72612C', '#276EAB', '#93562F', '#5F6974')

# 操作员默认场地（“场地与校准”新建任务/读取失败重置时使用）。
# 数值来自现场实测截图；改这里即可换掉所有新任务的初始值。
DEFAULT_SCENE = dict(
    width=4.2, depth=7.2, ceiling=6.0, margin=.3,
    arrival_radius=.45, arrival_height=1.0, range_ttl=1.2, height_ttl=1.0,
    max_rms=.4, min_separation=.6, use_height=True, flat_height=1.6,
    turn_lead=0.0, route_mode='path',
)
DEFAULT_ANCHORS = {0: (0., 0., 1.6), 1: (4.2, 0., 1.6), 2: (4.2, 7.2, 1.6), 3: (0., 7.2, 1.6)}


@dataclass
class Waypoint:
    x: float
    y: float
    z: float = 1.0


@dataclass
class Vehicle:
    number: int
    tag: int
    mac: str
    name: str
    route: list = field(default_factory=list)
    loop: bool = False          # 桌面版航线最后一点即降落点；旧任务里的 loop=true 会在加载时归零
    turn_sign: int = -1
    turn_gain: float = 800.0
    climb_gain: float = 1000.0
    calibrated: bool = False
    external_name: str = ''      # motion-capture rigid body name; empty = this butterfly has no external position

    @property
    def color(self):
        return COLORS[(self.number - 1) % len(COLORS)]


@dataclass
class Mission:
    width: float = 10.0
    depth: float = 8.0
    ceiling: float = 3.0
    margin: float = 0.3
    arrival_radius: float = 0.45
    arrival_height: float = 1.0     # m: a mid-route waypoint counts as reached within this height difference
    range_ttl: float = 1.2
    height_ttl: float = 1.0
    max_rms: float = 0.4
    min_separation: float = 0.6
    # Height data switch. On: positions, climb/descent and the automatic landing use the barometer height.
    # Off: horizontal guidance only, the butterfly keeps the height its own controller holds, and it is locked
    # (wings stop) as soon as it reaches the last waypoint.
    use_height: bool = True
    flat_height: float = 1.0      # m: the height a butterfly is assumed to fly at when height is off (slant ranges to horizontal)
    # 航线引导方式：path = 把航点拟合成平滑样条后沿线跟踪（默认）；point = 逐航点追点。
    route_mode: str = 'path'
    # 转向提前：可选的转向滞后补偿，因机而异；按实机实测填写，0 = 不提前。仅追点模式使用。
    turn_lead: float = 0.0       # s
    # External positioning (e.g. Vicon motion capture fed back as XYZ). Defaults keep today's behaviour.
    position_source: str = 'onboard'       # 'onboard' = UWB + barometer, 'external' = XYZ fed back directly
    external_vendor: str = 'Vicon'         # display name of the motion-capture system / company
    external_ttl: float = 0.5              # s: an external sample older than this no longer counts as a position
    external_agree: float = 1.0            # m: takeoff is refused when UWB and the external position are further apart; 0 = off
    external_calib: dict = field(default_factory=dict)  # three-point calibration, {} = not calibrated
    anchors: dict = field(default_factory=lambda: {0: (0., 0., 1.6), 1: (10., 0., 1.6),
                                                  2: (10., 8., 1.6), 3: (0., 8., 1.6)})
    vehicles: list = field(default_factory=list)

    @property
    def external_position(self):
        return self.position_source == 'external'

    @property
    def flat(self):
        """Horizontal-only guidance: the height data is switched off and positions come from the onboard UWB."""
        return not self.use_height and not self.external_position

    @property
    def pose_ttl(self):
        """How long a position counts as fresh for the guidance and separation gates."""
        return self.external_ttl if self.external_position else min(self.range_ttl, self.height_ttl)

    @property
    def pose_table_ttl(self):
        """How long a position is shown as current in the fleet table, route page and distance page."""
        return self.external_ttl if self.external_position else max(self.range_ttl, self.height_ttl)

    def validate(self):
        for k in ('width', 'depth', 'ceiling', 'margin', 'arrival_radius', 'arrival_height', 'range_ttl',
                  'height_ttl', 'max_rms', 'min_separation'):
            if not finite(getattr(self, k)) or getattr(self, k) <= 0:
                raise ValueError(f'{k} 必须是有限正数')
        if type(self.use_height) is not bool:
            raise ValueError('高度开关只能是开或关')
        if not finite(self.flat_height) or not 0 <= self.flat_height <= self.ceiling:
            raise ValueError('平面定位假定高度应在 0 到高度上限之间')
        if not finite(self.turn_lead) or not 0 <= self.turn_lead <= 10:
            raise ValueError('转向提前应在 0 到 10 秒之间')
        if self.route_mode not in ('path', 'point'):
            raise ValueError('航线引导方式只能是沿线或追点')
        if self.position_source not in ('onboard', 'external'):
            raise ValueError('定位来源只能是机载或外部定位')
        if not finite(self.external_ttl) or not .1 <= self.external_ttl <= 5:
            raise ValueError('外部定位有效期应为 0.1..5 秒')
        if not finite(self.external_agree) or not 0 <= self.external_agree <= 10:
            raise ValueError('外部定位起飞前核对上限应为 0..10 米')
        if not isinstance(self.external_vendor, str) or not 1 <= len(self.external_vendor.strip()) <= 40:
            raise ValueError('动捕系统名称长度应为 1..40')
        self.validate_external_calib()
        if min(self.width, self.depth) <= self.margin * 2 or self.ceiling <= self.margin * 2:
            raise ValueError('场地尺寸必须大于两倍边界留量')
        if max(self.width, self.depth) > 200 or self.ceiling > 30:
            raise ValueError('第一版场地长宽上限 200 m，高度上限 30 m')
        if not .1 <= self.range_ttl <= 10 or not .1 <= self.height_ttl <= 5:
            raise ValueError('测距有效期应为 0.1..10 秒，高度有效期应为 0.1..5 秒')
        if not 3 <= len(self.anchors) <= 45:
            raise ValueError('请配置 3..45 个基站')
        for key, xyz in self.anchors.items():
            if type(key) is not int or not 0 <= key <= 44 or len(xyz) != 3 or not all(finite(v) for v in xyz):
                raise ValueError('基站 ID 或坐标无效')
            if not 0 <= xyz[0] <= self.width or not 0 <= xyz[1] <= self.depth:
                raise ValueError('基站平面坐标超出场地')
        points = list(self.anchors.values())
        if not any(abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])) > 1e-5
                   for a in points for b in points for c in points):
            raise ValueError('基站在水平面上共线，无法解算 XY')
        if not 0 <= len(self.vehicles) <= 9:
            raise ValueError('蝴蝶数量应为 0..9')
        for attr in ('number', 'tag', 'mac'):
            vals = [getattr(v, attr).upper() if attr == 'mac' else getattr(v, attr) for v in self.vehicles]
            if len(set(vals)) != len(vals):
                raise ValueError(f'蝴蝶的 {attr} 不可重复')
        names = [v.external_name for v in self.vehicles if isinstance(v.external_name, str) and v.external_name]
        if len(set(names)) != len(names):
            raise ValueError('蝴蝶的动捕刚体名不可重复')
        for v in self.vehicles:
            if type(v.number) is not int or not 1 <= v.number <= 9 or type(v.tag) is not int or not 0 <= v.tag <= 255:
                raise ValueError('编号应为 1..9，标签 ID 应为 0..255')
            v.mac = mac_address(v.mac)
            if v.mac == BROADCAST or int(v.mac[:2], 16) & 1:
                raise ValueError('蝴蝶必须使用单播 MAC')
            if not isinstance(v.name, str) or not 1 <= len(v.name) <= 40:
                raise ValueError('名称长度应为 1..40')
            if not isinstance(v.external_name, str) or len(v.external_name) > 40:
                raise ValueError('动捕刚体名最多 40 字')
            if type(v.loop) is not bool or type(v.calibrated) is not bool or v.turn_sign not in (-1, 1):
                raise ValueError('循环、校准状态或转向符号无效')
            if not finite(v.turn_gain) or not 50 <= v.turn_gain <= 2000 or not finite(v.climb_gain) or not 50 <= v.climb_gain <= 3000:
                raise ValueError('控制增益超出允许范围')
            if len(v.route) > 500:
                raise ValueError('每条航线最多 500 个航点')
            for p in v.route:
                if not all(finite(x) for x in (p.x, p.y, p.z)) or not self.contains(p.x, p.y, p.z):
                    raise ValueError(f'{v.name} 的航点超出可飞行边界')
        return self

    def validate_external_calib(self):
        """Three-point calibration: p00 / px / py raw readings, measured distances dx / dy, optional ground zero."""
        c = self.external_calib
        if not c:
            return
        if not isinstance(c, dict):
            raise ValueError('外部定位标定数据无效')
        for key in ('p00', 'px', 'py'):
            xyz = c.get(key)
            if not isinstance(xyz, (list, tuple)) or len(xyz) != 3 or not all(finite(v) for v in xyz):
                raise ValueError(f'外部定位标定的 {key} 读数无效')
        for key in ('dx', 'dy'):
            if not finite(c.get(key)) or c[key] <= 0:
                raise ValueError('外部定位标定的实测距离无效')
        if not finite(c.get('zero', 0)):
            raise ValueError('外部定位标定的地面零点无效')

    def contains(self, x, y, z):
        m = self.margin
        return m <= x <= self.width-m and m <= y <= self.depth-m and m <= z <= self.ceiling-m

    def to_dict(self):
        return {'version': 1, **asdict(self)}

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or value.get('version') != 1:
            raise ValueError('不支持的任务文件版本')
        try:
            args = {k: v for k, v in value.items() if k != 'version'}
            args['anchors'] = {int(k): tuple(v) for k, v in args['anchors'].items()}
            args['vehicles'] = [Vehicle(**{**v, 'route': [Waypoint(**p) for p in v['route']]}) for v in args['vehicles']]
            return cls(**args).validate()
        except (TypeError, KeyError, AttributeError) as exc:
            raise ValueError(f'任务文件结构不正确：{exc}') from exc


def default_mission():
    """A fresh operator mission pre-filled with the site defaults from the calibration page."""
    return Mission(anchors={k: tuple(v) for k, v in DEFAULT_ANCHORS.items()}, **DEFAULT_SCENE)


def launch_spot(mission, index, count):
    """Floor parking spot used by the simulator: evenly spaced along the front row."""
    return (round(mission.margin+(mission.width-2*mission.margin)*(index+1)/(count+1), 3),
            round(mission.margin+.5, 3))


def demo_mission():
    """Three butterflies parked on the floor, each with a route ending at a landing spot."""
    m = Mission()
    for n in range(1, 4):
        x, _ = launch_spot(m, n-1, 3)
        side = 1 if n % 2 else -1
        m.vehicles.append(Vehicle(n, n, f'02:42:00:00:00:{n:02X}', f'蝴蝶 {n}',
                                  [Waypoint(x, 2.2, 1.2), Waypoint(x+side*.6, 3.8, 1.2),
                                   Waypoint(x-side*.6, 5.2, 1.), Waypoint(x, 6.9, .6)], loop=False))
    return m.validate()


def save_mission(path, mission):
    mission.validate()
    path = Path(path)
    temp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(mission.to_dict(), stream, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(temp, path)
    finally:
        if temp and temp.exists():
            temp.unlink()


def load_mission(path):
    if Path(path).stat().st_size > 2_000_000:
        raise ValueError('任务文件过大')
    return Mission.from_dict(json.loads(Path(path).read_text(encoding='utf-8')))


def load_startup_mission(path):
    """The mission a workbench session starts with: (mission, problem text).

    A saved file that cannot be read must never be lost to the next save: it is copied aside under a dated
    name, the session starts with an empty mission, and the problem text says what happened.
    """
    path = Path(path)
    try:
        return (load_mission(path) if path.exists() else default_mission()), ''
    except (ValueError, OSError) as exc:
        problem = f'任务文件读取失败：{exc}。已以空任务启动'
        try:
            backup = path.with_name(f'{path.stem}.读取失败-{time.strftime("%Y%m%d-%H%M%S")}.json')
            shutil.copy2(path, backup)
            problem += f'，原文件已备份为 {backup.name}'
        except OSError:
            problem += '；原文件未改动，请先另存'
        return default_mission(), problem
