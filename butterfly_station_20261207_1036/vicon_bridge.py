"""Vicon motion capture -> workbench bridge: reads rigid-body positions and sends them to the workbench over UDP.

Protocol: Vicon CGStream (Vicon Motion Systems Ltd, MIT licence, as published in the DataStream SDK).
  packet = [u32 Objects = 0x1a2b0001][u32 length][objects...]      object = [u32 ObjectID][u32 length][data]
  little-endian, no padding; vector = [u32 count][items]; string = [u32 length][bytes]; bool = 1 byte.
Client sequence, the same as Vicon's own client:
  connect -> read the server's ObjectEnums -> send the wanted types -> send RequestFrame(streaming = true) -> read packets.
Read-only: nothing here writes to the motion-capture system or to any butterfly.

Usage:
  python vicon_bridge.py                               # 192.168.10.1:801 -> UDP 127.0.0.1:19104, run until Ctrl+C
  python vicon_bridge.py --list                        # frame rate, axis convention and rigid bodies, then exit
  python vicon_bridge.py --host 192.168.10.1 --port 801 --udp 127.0.0.1:19104 --subjects 0001,0002 [--demo] [--seconds 10]
"""
import argparse
import json
import socket
import struct
import time

OBJECTS = 0x1A2B0001
OBJECT_ENUMS, REQUEST_FRAME = 100001, 100002
STREAM_INFO, SUBJECT_INFO, FRAME_INFO, GLOBAL_SEGMENTS = 1, 2, 5, 9
APPLICATION_INFO, FRAME_RATE_INFO, OBJECT_QUALITY = 37, 39, 40
WANTED = {SUBJECT_INFO, FRAME_INFO, GLOBAL_SEGMENTS, APPLICATION_INFO, FRAME_RATE_INFO, OBJECT_QUALITY}
RECONNECT_SECONDS = 0.5
REPEAT_MESSAGE_SECONDS = 5.0


class Reader:
    """Cursor over one object's payload."""

    def __init__(self, data):
        self.data, self.offset = data, 0

    def take(self, n):
        if self.offset + n > len(self.data):
            raise ValueError('对象数据不完整')
        chunk = self.data[self.offset:self.offset + n]
        self.offset += n
        return chunk

    def u32(self):
        return struct.unpack('<I', self.take(4))[0]

    def f64(self, n):
        return struct.unpack(f'<{n}d', self.take(8 * n))

    def string(self):
        return self.take(self.u32()).decode('utf-8', 'replace')

    def u32_list(self):
        count = self.u32()
        return list(struct.unpack(f'<{count}I', self.take(4 * count))) if count else []


def recv_exact(sock, n):
    data = b''
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError('动捕服务器断开了连接')
        data += chunk
    return data


def read_packet(sock):
    """One CGStream packet -> [(ObjectID, payload bytes)]."""
    tag, length = struct.unpack('<II', recv_exact(sock, 8))
    if tag != OBJECTS:
        raise ValueError(f'不是 CGStream 数据包（标记 0x{tag:08x}）')
    body = recv_exact(sock, length)
    objects, offset = [], 0
    while offset < len(body):
        oid, size = struct.unpack_from('<II', body, offset)
        offset += 8
        if offset + size > len(body):
            raise ValueError('CGStream 数据包长度不对')
        objects.append((oid, body[offset:offset + size]))
        offset += size
    return objects


def object_enums(payload):
    return Reader(payload).u32_list()


def packet(*blocks):
    payload = b''.join(blocks)
    return struct.pack('<II', OBJECTS, len(payload)) + payload


def object_block(oid, data):
    return struct.pack('<II', oid, len(data)) + data


def u32_set(values):
    return struct.pack('<I', len(values)) + struct.pack(f'<{len(values)}I', *values)


def parse_subject_info(payload):
    """-> (subject_id, name, [(parent_segment_id, segment_id, segment_name)])"""
    r = Reader(payload)
    subject_id, name = r.u32(), r.string()
    segments = []
    for _ in range(r.u32()):
        parent, segment_id = r.u32(), r.u32()
        r.take(24)                                   # six float32 bounds
        segments.append((parent, segment_id, r.string()))
    for _ in range(r.u32()):                         # markers
        r.u32()
        r.string()
    for _ in range(r.u32()):                         # marker-to-segment attachments
        r.take(8)
    return subject_id, name, segments


def make_packet(name, xyz, frame_id, demo, quality=None, axis=None, now=None):
    """The UDP packet the workbench accepts (see external.accept_position)."""
    return dict(type='position', name=name, frame='vicon', unit='mm',
                x=float(xyz[0]), y=float(xyz[1]), z=float(xyz[2]),
                timestamp=time.time() if now is None else now, valid=True, frame_id=frame_id, demo=bool(demo),
                quality=quality, axis=axis)


def send_packet(sock, target, value):
    if isinstance(target, str):
        host, port = target.rsplit(':', 1)
        target = (host, int(port))
    sock.sendto(json.dumps(value).encode('utf-8'), target)


class ViconClient:
    """One CGStream connection. Read-only: it asks the server for frames and sends nothing else."""

    def __init__(self, host, port=801):
        self.host, self.port = host, port
        self.sock = None
        self.axis = None             # 'Z-up' or 'Y-up', as the server declares it
        self.frame_rate = None       # Hz, as the server reports it
        self.subjects = {}           # subject id -> name
        self.roots = {}              # subject id -> root segment id
        self.quality = {}            # subject id -> last reported quality (0..1)

    def connect(self):
        self.close()
        sock = socket.create_connection((self.host, self.port), timeout=5)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            offered = []
            for oid, payload in read_packet(sock):
                if oid == OBJECT_ENUMS:
                    offered = object_enums(payload)
            if not {SUBJECT_INFO, FRAME_INFO, GLOBAL_SEGMENTS} <= set(offered):
                raise ValueError('服务器不提供刚体位置（SubjectInfo / FrameInfo / GlobalSegments）')
            sock.sendall(packet(object_block(OBJECT_ENUMS, u32_set(sorted(WANTED & set(offered))))))
            sock.sendall(packet(object_block(REQUEST_FRAME, b'\x01')))     # VRequestFrame.m_bStreaming = true
        except (OSError, ValueError) as exc:
            sock.close()
            raise ConnectionError(f'与动捕服务器握手失败：{exc}') from exc
        self.sock, self.subjects, self.roots, self.quality = sock, {}, {}, {}

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def _read(self, oid, payload):
        if oid == SUBJECT_INFO:
            subject_id, name, segments = parse_subject_info(payload)
            self.subjects[subject_id] = name
            candidates = [segment_id for parent, segment_id, _ in segments if parent == 0] \
                or [segment_id for _, segment_id, _ in segments]      # root segment, else the lowest-numbered one
            self.roots[subject_id] = min(candidates) if candidates else None
        elif oid == APPLICATION_INFO:
            self.axis = 'Z-up' if payload[:1] == b'\x00' else 'Y-up'
        elif oid == FRAME_RATE_INFO:
            r = Reader(payload)
            for _ in range(r.u32()):
                name, hz = r.string(), r.f64(1)[0]
                if self.frame_rate is None or name == 'Process Rate':
                    self.frame_rate = hz
        elif oid == OBJECT_QUALITY:
            subject_id, quality = struct.unpack('<Id', payload[:12])
            self.quality[subject_id] = quality

    def next_frame(self, timeout):
        """-> [dict(name, xyz, frame_id, quality)] for the rigid bodies in the next frame; [] on timeout."""
        self.sock.settimeout(timeout)
        try:
            objects = read_packet(self.sock)
        except socket.timeout:
            return []
        except (ValueError, OSError) as exc:
            raise ConnectionError(f'读取动捕数据失败：{exc}') from exc
        frame_id, found = None, {}
        for oid, payload in objects:
            if oid == FRAME_INFO:
                frame_id = struct.unpack('<I', payload[:4])[0]
                continue
            self._read(oid, payload)
            if oid == GLOBAL_SEGMENTS:
                r = Reader(payload)
                subject_id = r.u32()
                root = self.roots.get(subject_id)
                segments = []
                for _ in range(r.u32()):
                    segment_id, xyz = r.u32(), r.f64(3)
                    r.take(72)                                     # 3x3 rotation matrix, row major
                    segments.append((segment_id, xyz))
                if segments:
                    # The root segment when SubjectInfo has told us which it is, else the lowest-numbered one.
                    root = self.roots.get(subject_id)
                    if root is None or all(segment_id != root for segment_id, _ in segments):
                        root = min(segment_id for segment_id, _ in segments)
                    found.setdefault(subject_id, dict(segments)[root])
        return [dict(name=self.subjects.get(subject_id, str(subject_id)), xyz=xyz, frame_id=frame_id,
                     quality=self.quality.get(subject_id)) for subject_id, xyz in found.items()]


def main(argv=None):
    parser = argparse.ArgumentParser(description='把 Vicon 动捕刚体坐标发给蝶舞集群工作台（只读）。')
    parser.add_argument('--host', default='192.168.10.1', help='动捕服务器地址（默认 192.168.10.1）')
    parser.add_argument('--port', type=int, default=801, help='CGStream 端口（默认 801）')
    parser.add_argument('--udp', default='127.0.0.1:19104', help='工作台的外部定位 UDP 入口（默认 127.0.0.1:19104）')
    parser.add_argument('--subjects', default='', help='只转发这些刚体，逗号分隔；默认全部')
    parser.add_argument('--demo', action='store_true', help='报文标记为仿真数据（demo=true）')
    parser.add_argument('--seconds', type=float, default=0., help='运行多少秒后退出；默认一直运行到 Ctrl+C')
    parser.add_argument('--list', action='store_true', help='打印帧率、坐标轴朝向和刚体名单后退出')
    args = parser.parse_args(argv)
    only = {name.strip() for name in args.subjects.split(',') if name.strip()}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    deadline, last_message, last_print = time.monotonic() + args.seconds, '', 0.
    try:
        while True:
            client = ViconClient(args.host, args.port)
            try:
                client.connect()
                if args.list:
                    until = time.monotonic() + 3.
                    while not client.subjects and time.monotonic() < until:
                        client.next_frame(.5)
                    rate = f'{client.frame_rate:g} Hz' if client.frame_rate else '帧率未知'
                    print(f'动捕服务器 {args.host}:{args.port}：{rate}', flush=True)
                    print(f'坐标轴：{client.axis or "未知"}   单位：毫米', flush=True)
                    print('刚体：' if client.subjects else '服务器目前没有在跟踪的刚体。', flush=True)
                    for subject_id, name in client.subjects.items():
                        print(f'  {name}   根段 {client.roots.get(subject_id)}', flush=True)
                    return 0
                print(f'已连接 {args.host}:{args.port}，数据发往 UDP {args.udp}', flush=True)
                while not args.seconds or time.monotonic() < deadline:
                    for item in client.next_frame(.5):
                        if only and item['name'] not in only:
                            continue
                        send_packet(sock, args.udp, make_packet(item['name'], item['xyz'], item['frame_id'], args.demo,
                                                                quality=item['quality'], axis=client.axis))
            except (ConnectionError, OSError, ValueError) as exc:
                message = str(exc)
                if args.list:                      # a one-shot query reports the failure instead of retrying forever
                    print(f'无法读取动捕服务器：{message}', flush=True)
                    return 1
                if message != last_message or time.monotonic() - last_print >= REPEAT_MESSAGE_SECONDS:
                    print(f'连接中断：{message}；{RECONNECT_SECONDS:g} 秒后重连', flush=True)
                    last_message, last_print = message, time.monotonic()
            finally:
                client.close()
            if args.seconds and time.monotonic() >= deadline:
                return 0
            time.sleep(RECONNECT_SECONDS)
    except KeyboardInterrupt:
        return 0
    finally:
        sock.close()


if __name__ == '__main__':
    raise SystemExit(main())
