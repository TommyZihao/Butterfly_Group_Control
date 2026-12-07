"""External positioning: three-point calibration to the field frame and checks for UDP position packets.

The bridge (vicon_bridge.py) sends the raw coordinates of one rigid body per packet. The workbench only trusts a
packet when it is fresh, carries a known frame and unit, and matches the simulation flag; the coordinates become
field metres through a three-point calibration measured on site.
"""
import math

from protocol import finite

POSITION_PORT = 19104      # local UDP port the workbench listens on for external positions
JUMP_SPEED = 5.0           # m/s: an external sample implying more speed than this is discarded as a glitch
SAME_TICK_SLOP = 0.05      # s: a packet may be stamped this much after the "now" a tick took just before draining the queue
FIELD_MARGIN = 0.3         # m beyond the field rectangle that is still accepted
Z_BELOW, Z_ABOVE = 0.2, 0.3
MAX_ANGLE_ERROR_DEG = 5.0
MAX_SCALE_ERROR = 0.05
MM_PER_M = 1000.0          # expected raw units per field metre for the 'vicon' frame
FRAMES = {'vicon': 'mm', 'room': 'm'}


def _vec3(value, name):
    if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(finite(v) for v in value):
        raise ValueError(f'{name} 读数无效')
    return [float(v) for v in value]


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def fit_calibration(calib):
    """Axes of the field frame expressed in raw units: +X towards the (dx, 0) corner, +Y towards the (0, dy) corner.

    Raises ValueError, with the reason to show the operator, when the three corner readings are unusable.
    """
    p00, px, py = (_vec3(calib.get(k), k) for k in ('p00', 'px', 'py'))
    dx, dy = calib.get('dx'), calib.get('dy')
    if not finite(dx) or not finite(dy) or dx <= 0 or dy <= 0:
        raise ValueError('实测距离必须是正数')
    ex = [(px[i]-p00[i])/dx for i in range(3)]
    ey = [(py[i]-p00[i])/dy for i in range(3)]
    sx, ly = math.hypot(*ex), math.hypot(*ey)
    if sx < 1e-9 or ly < 1e-9:
        raise ValueError('三个读数太近，请重新读取')
    xh = [e/sx for e in ex]
    eyp = [ey[i]-_dot(ey, xh)*xh[i] for i in range(3)]      # field +Y made perpendicular to field +X
    sy = math.hypot(*eyp)
    if sy < 1e-9:
        raise ValueError('三个读数在一条直线上，请重新读取')
    yh = [e/sy for e in eyp]
    zh = [xh[1]*yh[2]-xh[2]*yh[1], xh[2]*yh[0]-xh[0]*yh[2], xh[0]*yh[1]-xh[1]*yh[0]]
    cosine = max(-1., min(1., _dot(ex, ey)/(sx*ly)))
    angle_error = abs(90.-math.degrees(math.acos(cosine)))
    scale_error = max(abs(sx-MM_PER_M), abs(sy-MM_PER_M))/MM_PER_M
    if angle_error > MAX_ANGLE_ERROR_DEG:
        raise ValueError(f'两轴夹角偏离 90° 达 {angle_error:.1f}°，请在正确的场地角重新读取')
    if scale_error > MAX_SCALE_ERROR:
        raise ValueError('比例偏离 1000 毫米/米超过 5%，请确认实测距离')
    if abs(sx-sy)/max(sx, sy) > MAX_SCALE_ERROR:
        raise ValueError('两个方向的比例不一致，请核对实测距离')
    return dict(origin=p00, x=xh, y=yh, z=zh, sx=sx, sy=sy, sz=(sx+sy)/2,
                angle_error_deg=angle_error, scale_error=scale_error, zero=float(calib.get('zero') or 0.))


def to_field(calib, raw):
    """Raw reading -> field metres (X right, Y into the field, Z up, height already above the ground zero)."""
    f = fit_calibration(calib)
    d = [raw[i]-f['origin'][i] for i in range(3)]
    return _dot(d, f['x'])/f['sx'], _dot(d, f['y'])/f['sy'], _dot(d, f['z'])/f['sz']-f['zero']


def accept_position(value, mission, wall, demo):
    """Check one UDP position packet.

    Returns (name, raw_xyz or None, timestamp, valid, frame, info); raises ValueError saying why a packet is rejected.
    """
    if not isinstance(value, dict) or value.get('type') != 'position':
        raise ValueError('报文类型不是 position')
    name, frame, unit = value.get('name'), value.get('frame'), value.get('unit')
    if not isinstance(name, str) or not 1 <= len(name) <= 40:
        raise ValueError('刚体名无效')
    if (frame, unit) not in FRAMES.items():
        raise ValueError('坐标系或单位不受支持')
    if value.get('demo', False) is not demo:
        raise ValueError('仿真标记不匹配')
    stamp = value.get('timestamp')
    if not finite(stamp):
        raise ValueError('时间戳无效')
    if not 0 <= wall-stamp <= mission.external_ttl:
        raise ValueError('报文已过期或来自未来')
    valid = value.get('valid')
    raw = None
    if valid is not False:
        raw = (value.get('x'), value.get('y'), value.get('z'))
        if valid is not True or not all(finite(v) for v in raw):
            raise ValueError('坐标无效')
    return name, raw, stamp, valid is True, frame, {k: value.get(k) for k in ('frame_id', 'quality', 'axis')}


def field_position(mission, frame, raw):
    """Packet coordinates -> field metres, refusing anything implausibly far outside the arena."""
    if frame == 'room':
        x, y, z = raw
    else:
        if not mission.external_calib:
            raise ValueError('尚未完成三点标定')
        x, y, z = to_field(mission.external_calib, raw)
    if not (-FIELD_MARGIN <= x <= mission.width+FIELD_MARGIN and -FIELD_MARGIN <= y <= mission.depth+FIELD_MARGIN):
        raise ValueError('外部定位超出场地范围')
    if not -Z_BELOW <= z <= mission.ceiling+Z_ABOVE:
        raise ValueError('外部定位超出高度范围')
    return x, y, z
