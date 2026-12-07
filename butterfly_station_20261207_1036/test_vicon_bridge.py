import contextlib
import io
import json
import socket
import struct
import threading
import time
import unittest

from vicon_bridge import ViconClient, make_packet, main, object_enums, read_packet, send_packet

OBJECTS = 0x1A2B0001


def enc_str(text):
    data = text.encode('utf-8')
    return struct.pack('<I', len(data)) + data


def enc_obj(oid, data):
    return struct.pack('<II', oid, len(data)) + data


def enc_packet(*objects):
    body = b''.join(objects)
    return struct.pack('<II', OBJECTS, len(body)) + body


class FakeVicon(threading.Thread):
    """One-connection CGStream server: type list, then records what the client asks for, then N frames."""

    def __init__(self, frames, segments=None, with_subject=True):
        super().__init__(daemon=True)
        self.frames, self.received, self.port = frames, [], None
        self.segments, self.with_subject = segments, with_subject           # segments: [(segment_id, xyz)]

    def run(self):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(5)
        self.port = listener.getsockname()[1]
        conn, _ = listener.accept()
        with conn, listener:
            conn.sendall(enc_packet(enc_obj(100001, struct.pack('<I', 7)
                                           + struct.pack('<7I', 2, 5, 9, 37, 39, 40, 100004))))   # Contents is offered but not wanted
            while True:
                head = self.read(conn, 8)
                if not head:
                    return
                tag, length = struct.unpack('<II', head)
                body = self.read(conn, length)
                self.received.append((tag, body))
                if struct.unpack_from('<I', body, 0)[0] == 100002:      # streaming requested
                    break
            for frame in range(1, self.frames + 1):
                # VGlobalSegments: SubjectID, then segments: SegmentID, Translation[3], Rotation[9] (row major).
                body = self.segments if self.segments is not None else [(1, (10. * frame, 20., 30.))]
                segment = b''.join(struct.pack('<I', segment_id) + struct.pack('<3d', *xyz)
                                   + struct.pack('<9d', 1., 0., 0., 0., 1., 0., 0., 0., 1.) for segment_id, xyz in body)
                segment = struct.pack('<I', len(body)) + segment
                subject = (struct.pack('<I', 7) + enc_str('0001') + struct.pack('<I', 1)
                           + struct.pack('<II', 0, 1) + struct.pack('<6f', 0., 0., 0., 0., 0., 0.) + enc_str('0001')
                           + struct.pack('<I', 0) + struct.pack('<I', 0))
                rate = struct.pack('<I', 1) + enc_str('Process Rate') + struct.pack('<d', 100.)   # as captured from the real server
                objects = [enc_obj(5, struct.pack('<I', frame))] + ([enc_obj(2, subject)] if self.with_subject else [])
                conn.sendall(enc_packet(*objects,
                                        enc_obj(9, struct.pack('<I', 7) + segment),
                                        enc_obj(40, struct.pack('<I', 7) + struct.pack('<d', .98)), enc_obj(37, b'\x00'),
                                        enc_obj(39, rate)))

    @staticmethod
    def read(conn, n):
        data = b''
        while len(data) < n:
            chunk = conn.recv(n - len(data))
            if not chunk:
                return None
            data += chunk
        return data


class BrokenVicon(threading.Thread):
    """Accepts one connection and speaks nonsense, like a port that is not a CGStream server."""

    def __init__(self):
        super().__init__(daemon=True)
        self.port = None

    def run(self):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        self.port = listener.getsockname()[1]
        conn, _ = listener.accept()
        with conn, listener:
            conn.sendall(b'not a cgstream packet at all')


class FakeSocket:
    def __init__(self, data):
        self.data = data

    def recv(self, n):
        chunk, self.data = self.data[:n], self.data[n:]
        return chunk


# The 208 bytes the Vicon server at the hackathon pushed on connect, 2026-12-06:
# packet (200 bytes) holding one ObjectEnums object (192 bytes): 47 supported object types.
GREETING = (b'\x01\x00+\x1a\xc8\x00\x00\x00\xa1\x86\x01\x00\xc0\x00\x00\x00/\x00\x00\x00'
            b'\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00\x00\x04\x00\x00\x00\x05\x00\x00\x00\x06\x00\x00\x00\x07\x00\x00\x00'
            b'\x08\x00\x00\x00\t\x00\x00\x00\n\x00\x00\x00\x0b\x00\x00\x00\x0c\x00\x00\x00\r\x00\x00\x00\x0e\x00\x00\x00'
            b'\x0f\x00\x00\x00\x10\x00\x00\x00\x11\x00\x00\x00\x12\x00\x00\x00\x13\x00\x00\x00\x14\x00\x00\x00\x16\x00\x00\x00'
            b'\x17\x00\x00\x00\x19\x00\x00\x00\x1a\x00\x00\x00\x1b\x00\x00\x00\x1c\x00\x00\x00\x1d\x00\x00\x00\x1e\x00\x00\x00'
            b'\x1f\x00\x00\x00 \x00\x00\x00!\x00\x00\x00"\x00\x00\x00$\x00\x00\x00%\x00\x00\x00&\x00\x00\x00\'\x00\x00\x00'
            b'(\x00\x00\x00)\x00\x00\x00*\x00\x00\x00+\x00\x00\x00\x85\x03\x00\x00y\x05\x00\x00\xa5\x06\x00\x00am\x00\x00'
            b'\xa3\x86\x01\x00\xa4\x86\x01\x00\xa7\x86\x01\x00')


class ViconBridgeTests(unittest.TestCase):
    def setUp(self):
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()

    def client(self, host, port):
        client = ViconClient(host, port)
        self.clients.append(client)
        return client

    def test_the_captured_server_greeting_decodes(self):
        self.assertEqual(len(GREETING), 208)
        objects = read_packet(FakeSocket(GREETING))
        self.assertEqual([oid for oid, _ in objects], [100001])
        types = object_enums(objects[0][1])
        self.assertEqual(len(types), 47)
        self.assertTrue({1, 2, 5, 9, 37, 40, 100004, 100007} <= set(types) and 100002 not in types)

    def test_handshake_and_frame_decoding_follow_the_wire_format(self):
        server = FakeVicon(frames=3)
        server.start()
        while server.port is None:
            time.sleep(.01)
        client = self.client('127.0.0.1', server.port)
        client.connect()
        deadline = time.monotonic() + 3.
        while len(server.received) < 2 and time.monotonic() < deadline:
            time.sleep(.01)                                            # the server thread records what it read
        self.assertEqual([struct.unpack_from('<I', body, 0)[0] for _, body in server.received], [100001, 100002])
        self.assertEqual(struct.unpack_from('<I', server.received[0][1], 8)[0], 6)       # only the six types it wants...
        self.assertEqual(set(struct.unpack_from('<6I', server.received[0][1], 12)), {2, 5, 9, 37, 39, 40})   # ...not Contents
        self.assertEqual(server.received[1][1][8:], b'\x01')                             # streaming = true
        frames = [client.next_frame(2.) for _ in range(3)]
        self.assertEqual(frames[0], [dict(name='0001', xyz=(10., 20., 30.), frame_id=1, quality=.98)])
        self.assertEqual(frames[2][0]['xyz'], (30., 20., 30.))
        self.assertEqual(client.axis, 'Z-up')
        self.assertEqual(client.frame_rate, 100.)
        with self.assertRaises(ConnectionError):
            client.next_frame(2.)                      # the fake server closes after its last frame

    def test_without_subject_info_the_lowest_numbered_segment_is_taken(self):
        # No SubjectInfo yet: the root segment is unknown, so the documented fallback is the lowest segment id.
        server = FakeVicon(frames=1, segments=[(3, (30., 20., 30.)), (1, (10., 20., 30.))], with_subject=False)
        server.start()
        while server.port is None:
            time.sleep(.01)
        client = self.client('127.0.0.1', server.port)
        client.connect()
        self.assertEqual(client.next_frame(2.), [dict(name='7', xyz=(10., 20., 30.), frame_id=1, quality=.98)])

    def test_make_packet_round_trips_over_udp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(('127.0.0.1', 0))
            send_packet(sock, sock.getsockname(), make_packet('0001', (174.4, 2035.7, 323.6), 99, False,
                                                               quality=.97, axis='Z-up', now=1234.5))
            got = json.loads(sock.recv(4096))
        self.assertEqual(got, dict(type='position', name='0001', frame='vicon', unit='mm', x=174.4, y=2035.7, z=323.6,
                                   timestamp=1234.5, valid=True, frame_id=99, demo=False, quality=.97, axis='Z-up'))

    def test_main_forwards_frames_to_udp_then_exits(self):
        server = FakeVicon(frames=4)
        server.start()
        while server.port is None:
            time.sleep(.01)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(('127.0.0.1', 0))
            sock.settimeout(3.)
            with contextlib.redirect_stdout(io.StringIO()):          # the bridge's progress lines are not test output
                code = main(['--host', '127.0.0.1', '--port', str(server.port), '--udp', f'127.0.0.1:{sock.getsockname()[1]}',
                             '--seconds', '.3'])
            self.assertEqual(code, 0)
            got = [json.loads(sock.recv(4096)) for _ in range(4)]
        self.assertEqual([g['frame_id'] for g in got], [1, 2, 3, 4])

    def test_list_exits_with_an_error_instead_of_retrying_when_the_port_is_not_vicon(self):
        server = BrokenVicon()
        server.start()
        while server.port is None:
            time.sleep(.01)
        result = []
        with contextlib.redirect_stdout(io.StringIO()):
            worker = threading.Thread(target=lambda: result.append(main(['--host', '127.0.0.1', '--port', str(server.port),
                                                                         '--list'])), daemon=True)
            worker.start()
            worker.join(5.)
        self.assertFalse(worker.is_alive(), '--list 必须在连不上时退出，而不是一直重试')
        self.assertEqual(result, [1])

    def test_list_prints_the_subjects(self):
        server = FakeVicon(frames=1)
        server.start()
        while server.port is None:
            time.sleep(.01)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(['--host', '127.0.0.1', '--port', str(server.port), '--list']), 0)
        self.assertIn('0001', out.getvalue()); self.assertIn('100 Hz', out.getvalue())


if __name__ == '__main__':
    unittest.main()
