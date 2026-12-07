"""Butterfly V54 ESP-NOW frames and the versioned BF-GW/1 serial envelope."""
from dataclasses import dataclass
import json
import math
import re
import struct

CONTROL = struct.Struct('<5i8B')
TELEMETRY = struct.Struct('<I6sBhhHh4HBHH')
STATUS = struct.Struct('<I6s20sHBB6s')
RAW_IMU = struct.Struct('<I6sBB' + '3h' * 6 + 'hi' + 'hh')

TELEMETRY_MAGIC = 0x544C4D42
STATUS_MAGIC = 0x54465342
MAGIC = STATUS_MAGIC
RAW_IMU_MAGIC = 0x57415242

CTRL_BROADCAST = 0
CTRL_JOYSTICK = 1
STICK_CENTER = 2048
STICK_DEADZONE = 200
UWB_RANGE_INVALID = 0xFFFF

BROADCAST = 'FF:FF:FF:FF:FF:FF'
MAC_PATTERN = re.compile(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\Z')

assert CONTROL.size == 28
assert TELEMETRY.size == 32
assert STATUS.size == 40
assert RAW_IMU.size == 58


def mac_address(value):
    if not isinstance(value, str) or not MAC_PATTERN.fullmatch(value):
        raise ValueError('MAC 需为 AA:BB:CC:DD:EE:FF 格式')
    return value.upper()


def _mac_bytes(value):
    return bytes.fromhex(mac_address(value).replace(':', ''))


def _encode_name(name):
    out = bytearray()
    for ch in name:
        encoded = ch.encode('utf-8')
        if len(out) + len(encoded) > 19:
            break
        out.extend(encoded)
    return bytes(out).ljust(20, b'\0')


def _clamp_int(value, lo, hi):
    return max(lo, min(hi, int(round(value))))


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def rotate_sensor_to_body(vec, mount_deg):
    """Rotate a 3-axis sensor-frame vector into the body frame by mount_deg (Z yaw)."""
    x, y, z = vec
    deg = mount_deg % 360.0
    if deg == 0.0:
        return (float(x), float(y), float(z))
    if deg == 180.0:
        return (float(-x), float(-y), float(z))
    if deg == 90.0:
        return (float(-y), float(x), float(z))
    if deg == 270.0:
        return (float(y), float(-x), float(z))
    rad = math.radians(mount_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (x * c - y * s, x * s + y * c, float(z))


@dataclass
class Stick:
    rx: int = STICK_CENTER
    ry: int = STICK_CENTER
    armed: bool = False
    takeoff: bool = False
    light: bool = False
    discovery: bool = False
    stunt: bool = False
    buttons_ext: int = 0
    lx: int = STICK_CENTER
    ly: int = STICK_CENTER

    def pack(self, pairing=False):
        if not (0 <= self.rx <= 4095 and 0 <= self.ry <= 4095
                and 0 <= self.lx <= 4095 and 0 <= self.ly <= 4095):
            raise ValueError('摇杆范围必须为 0..4095')
        if not 0 <= self.buttons_ext <= 255:
            raise ValueError('buttons_ext 范围必须为 0..255')
        return CONTROL.pack(
            CTRL_BROADCAST if pairing else CTRL_JOYSTICK,
            self.lx, self.ly, self.rx, self.ry,
            int(self.takeoff), 0, int(self.stunt), 0,
            int(self.armed), int(self.light), int(self.discovery),
            self.buttons_ext,
        )

    @classmethod
    def unpack(cls, data):
        if len(data) != CONTROL.size:
            raise ValueError('控制帧长度必须为 28 字节')
        p = CONTROL.unpack(data)
        if p[0] not in (CTRL_BROADCAST, CTRL_JOYSTICK) or any(v not in (0, 1) for v in p[5:12]):
            raise ValueError('无效控制帧')
        return cls(
            rx=p[3], ry=p[4], armed=bool(p[9]), takeoff=bool(p[5]),
            light=bool(p[10]), discovery=bool(p[11]), stunt=bool(p[7]),
            buttons_ext=p[12], lx=p[1], ly=p[2],
        )


def parse_control(data):
    if len(data) != CONTROL.size:
        return None
    p = CONTROL.unpack(data)
    if p[0] not in (CTRL_BROADCAST, CTRL_JOYSTICK) or any(v not in (0, 1) for v in p[5:12]):
        return None
    return dict(
        kind='control',
        type=p[0],
        pairing=p[0] == CTRL_BROADCAST,
        lx=p[1], ly=p[2], rx=p[3], ry=p[4],
        takeoff=bool(p[5]), button2=bool(p[6]), stunt=bool(p[7]), button4=bool(p[8]),
        armed=bool(p[9]), light=bool(p[10]), discovery=bool(p[11]),
        buttons_ext=p[12],
    )


def status_frame(mac, gateway, name, battery=820, armed=False, flying=False, bound=None, caps=1):
    gw = mac_address(gateway)
    is_bound = (gw != BROADCAST) if bound is None else bool(bound)
    flags = int(bool(armed)) | (int(bool(flying)) << 1) | (int(is_bound) << 2)
    return STATUS.pack(
        STATUS_MAGIC, _mac_bytes(mac), _encode_name(name),
        _clamp_int(battery, 0, 65535), flags, _clamp_int(caps, 0, 255), _mac_bytes(gw),
    )


def parse_status(data):
    if len(data) != STATUS.size:
        return None
    magic, mac, name, battery, flags, caps, bound = STATUS.unpack(data)
    if magic != STATUS_MAGIC:
        return None
    return dict(
        kind='status',
        mac=mac.hex(':').upper(),
        name=name.split(b'\0')[0].decode('utf-8', 'replace'),
        vbat_cV=battery,
        battery=battery / 100.0,
        battery_known=battery > 0,
        flags=flags,
        armed=bool(flags & 1),
        flying=bool(flags & 2),
        bound_flag=bool(flags & 4),
        caps=caps,
        ignores_presence=bool(caps & 1),
        bound_mac=bound.hex(':').upper(),
    )


def telemetry_frame(mac, roll_deg=0.0, pitch_deg=0.0, heading_deg=0.0, alt_m=0.0,
                    range_cm=(UWB_RANGE_INVALID,) * 4, uwb_seq=0, uwb_tag=0,
                    battery=820, armed=False, flying=False, uwb_valid=None):
    ranges = tuple(_clamp_int(r, 0, UWB_RANGE_INVALID) for r in range_cm)
    if len(ranges) != 4:
        raise ValueError('range_cm 必须包含 4 个元素')
    valid_count = sum(1 for r in ranges if r != UWB_RANGE_INVALID)
    has_uwb = (valid_count > 0) if uwb_valid is None else bool(uwb_valid)
    flags = (int(bool(armed)) | (int(bool(flying)) << 1)
             | (int(has_uwb) << 2) | ((valid_count & 0x1F) << 3))
    heading_cdeg = int(round(heading_deg * 100.0)) % 36000
    return TELEMETRY.pack(
        TELEMETRY_MAGIC, _mac_bytes(mac), flags,
        _clamp_int(roll_deg * 100.0, -32768, 32767),
        _clamp_int(pitch_deg * 100.0, -32768, 32767),
        heading_cdeg,
        _clamp_int(alt_m * 100.0, -32768, 32767),
        ranges[0], ranges[1], ranges[2], ranges[3],
        int(uwb_seq) & 0xFF, int(uwb_tag) & 0xFFFF,
        _clamp_int(battery, 0, 65535),
    )


def parse_telemetry(data):
    if len(data) != TELEMETRY.size:
        return None
    (magic, mac, flags, roll_cdeg, pitch_cdeg, heading_cdeg, alt_cm,
     r0, r1, r2, r3, uwb_seq, uwb_tag, vbat_cV) = TELEMETRY.unpack(data)
    if magic != TELEMETRY_MAGIC:
        return None
    range_cm = (r0, r1, r2, r3)
    uwb_valid = bool(flags & 4)
    uwb_anchor_count = (flags >> 3) & 0x1F
    ranges_m = ({idx: r / 100.0 for idx, r in enumerate(range_cm) if r != UWB_RANGE_INVALID}
                if uwb_valid else {})
    return dict(
        kind='telemetry',
        mac=mac.hex(':').upper(),
        flags=flags,
        armed=bool(flags & 1),
        flying=bool(flags & 2),
        uwb_valid=uwb_valid,
        uwb_anchor_count=uwb_anchor_count,
        roll_cdeg=roll_cdeg,
        pitch_cdeg=pitch_cdeg,
        heading_cdeg=heading_cdeg,
        roll_deg=roll_cdeg / 100.0,
        pitch_deg=pitch_cdeg / 100.0,
        heading_deg=heading_cdeg / 100.0,
        alt_cm=alt_cm,
        alt_m=alt_cm / 100.0,
        range_cm=range_cm,
        ranges_m=ranges_m,
        uwb_seq=uwb_seq,
        uwb_tag=uwb_tag,
        vbat_cV=vbat_cV,
        battery=vbat_cV / 100.0,
        battery_known=vbat_cV > 0,
    )


def raw_imu_frame(mac, seq=0, gyro_raw=(0, 0, 0), mag_raw=(0, 0, 0), acc_raw=(0, 0, 0),
                  gyro_dps=(0.0, 0.0, 0.0), mag_uT=(0.0, 0.0, 0.0), acc_mg=(0, 0, 1000),
                  alt_rel_m=0.0, alt_abs_m=0.0, temp_c=25.0, mount_deg=180.0,
                  armed=False, flying=False, mag_valid=False, baro_valid=True, imu_valid=True):
    flags = (int(bool(armed)) | (int(bool(flying)) << 1)
             | (int(bool(mag_valid)) << 2) | (int(bool(baro_valid)) << 3)
             | (int(bool(imu_valid)) << 4))
    return RAW_IMU.pack(
        RAW_IMU_MAGIC, _mac_bytes(mac), flags, int(seq) & 0xFF,
        *(_clamp_int(v, -32768, 32767) for v in gyro_raw),
        *(_clamp_int(v, -32768, 32767) for v in mag_raw),
        *(_clamp_int(v, -32768, 32767) for v in acc_raw),
        *(_clamp_int(v * 10.0, -32768, 32767) for v in gyro_dps),
        *(_clamp_int(v * 10.0, -32768, 32767) for v in mag_uT),
        *(_clamp_int(v, -32768, 32767) for v in acc_mg),
        _clamp_int(alt_rel_m * 100.0, -32768, 32767),
        _clamp_int(alt_abs_m * 100.0, -2147483648, 2147483647),
        _clamp_int(temp_c * 100.0, -32768, 32767),
        _clamp_int(mount_deg * 100.0, -32768, 32767),
    )


def parse_raw_imu(data):
    if len(data) != RAW_IMU.size:
        return None
    u = RAW_IMU.unpack(data)
    if u[0] != RAW_IMU_MAGIC:
        return None
    mac, flags, seq = u[1], u[2], u[3]
    gyro_raw = u[4:7]
    mag_raw = u[7:10]
    acc_raw = u[10:13]
    gyro_dps = tuple(v / 10.0 for v in u[13:16])
    mag_uT = tuple(v / 10.0 for v in u[16:19])
    acc_mg = u[19:22]
    alt_rel_cm, alt_abs_cm, temp_cdeg, mount_cdeg = u[22:26]
    mount_deg = mount_cdeg / 100.0
    return dict(
        kind='raw_imu',
        mac=mac.hex(':').upper(),
        flags=flags,
        armed=bool(flags & 1),
        flying=bool(flags & 2),
        mag_valid=bool(flags & 4),
        baro_valid=bool(flags & 8),
        imu_valid=bool(flags & 16),
        seq=seq,
        gyro_raw=gyro_raw,
        mag_raw=mag_raw,
        acc_raw=acc_raw,
        gyro_dps=gyro_dps,
        mag_uT=mag_uT,
        acc_mg=acc_mg,
        acc_g=tuple(v / 1000.0 for v in acc_mg),
        alt_rel_cm=alt_rel_cm,
        alt_rel_m=alt_rel_cm / 100.0,
        alt_abs_cm=alt_abs_cm,
        alt_abs_m=alt_abs_cm / 100.0,
        temp_cdeg=temp_cdeg,
        temp_c=temp_cdeg / 100.0,
        mount_cdeg=mount_cdeg,
        mount_deg=mount_deg,
    )


def parse_butterfly_frame(data):
    """Dispatch downlink butterfly frames by length first, then magic (§1.1)."""
    length = len(data)
    if length == TELEMETRY.size:
        return parse_telemetry(data)
    if length == STATUS.size:
        return parse_status(data)
    if length == RAW_IMU.size:
        return parse_raw_imu(data)
    return None


def parse_range(text):
    if not text.startswith('+RANGE:'):
        return None
    try:
        fields = {}
        for item in text[7:].strip().split(','):
            k, v = item.split('=', 1)
            if k in fields:
                return None
            fields[k] = v
        tag, anchor, cycle = (int(fields[k]) for k in ('TAG', 'ANCHOR', 'CYCLE'))
        distance = float(fields['M'])
        if not (0 <= tag <= 255 and 0 <= anchor <= 44 and 0 <= cycle <= 0xFFFFFFFF
                and math.isfinite(distance) and 0 < distance <= 255.99):
            return None
        return tag, anchor, distance, cycle
    except (ValueError, KeyError):
        return None


def command_line(mac, payload, request_id):
    """This envelope is implemented by gateway_bridge, not the old BU01 gateway."""
    if not 1 <= len(payload) <= 250 or not 0 <= request_id <= 0xFFFFFFFF:
        raise ValueError('发送数据长度或请求编号无效')
    return f'TX {request_id} {mac_address(mac)} {payload.hex()}\n'.encode('ascii')


def decode_line(text):
    """Unknown log lines stay logs; malformed envelopes never become telemetry."""
    text = text.strip()
    if text.startswith('RX '):
        try:
            _, mac, rssi, hexdata = text.split()
            payload = bytes.fromhex(hexdata)
            signal = int(rssi)
            if not 1 <= len(payload) <= 250 or not -127 <= signal <= 0:
                return {'kind': 'bad', 'text': text}
            return dict(kind='radio', mac=mac_address(mac), rssi=signal, data=payload)
        except ValueError:
            return {'kind': 'bad', 'text': text}
    if text.startswith('GW '):
        try:
            _, version, mac, channel = text.split()
            if version != 'BF-GW/1' or not 1 <= int(channel) <= 13:
                raise ValueError()
            return dict(kind='hello', mac=mac_address(mac), channel=int(channel))
        except ValueError:
            return {'kind': 'bad', 'text': text}
    if text.startswith(('ACK ', 'ERR ', 'DONE ', 'STAT ')):
        return {'kind': text.split()[0].lower(), 'text': text}
    reading = parse_range(text)
    if reading:
        return dict(kind='range', reading=reading, text=text)
    if text.startswith('{'):
        try:
            value = json.loads(text)
            if isinstance(value, dict):
                return dict(kind='json', value=value)
        except ValueError:
            pass
    return dict(kind='log', text=text)


class LineDecoder:
    def __init__(self):
        self.buffer = bytearray()
        self.discard = False

    def feed(self, data):
        result = []
        for b in data:
            if b == 10:
                if self.discard:
                    result.append({'kind': 'bad', 'text': '串口行超过 4096 字节'})
                elif self.buffer:
                    result.append(decode_line(self.buffer.decode('utf-8', 'replace')))
                self.buffer.clear()
                self.discard = False
            elif not self.discard:
                if len(self.buffer) >= 4096:
                    self.buffer.clear()
                    self.discard = True
                else:
                    self.buffer.append(b)
        return result
