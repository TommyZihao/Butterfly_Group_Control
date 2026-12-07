import copy
import json
import math
from pathlib import Path
import queue
import tempfile
import time
import unittest

from flight import (Fleet, Pose, build_route_path, solve_xy, wrap_angle,
                    LAND_TIMEOUT as land_timeout, LAUNCH_TIMEOUT as launch_timeout,
                    AUTO_TURN_GAIN, AUTO_TURN_LIMIT, UWB_REFERENCE_HEIGHT)
from links import SerialLink, Simulator
from model import Mission, Waypoint, default_mission, demo_mission, load_mission, save_mission
from protocol import (BROADCAST, CONTROL, RAW_IMU, RAW_IMU_MAGIC, STATUS,
                      STATUS_MAGIC, TELEMETRY, TELEMETRY_MAGIC,
                      STICK_CENTER, UWB_RANGE_INVALID, LineDecoder, Stick, command_line,
                      decode_line, parse_butterfly_frame, parse_control,
                      parse_raw_imu, parse_status, parse_telemetry,
                      raw_imu_frame, rotate_sensor_to_body, status_frame,
                      telemetry_frame)


class ProtocolTests(unittest.TestCase):
    def test_control_matches_existing_c_layout(self):
        data = Stick(rx=3848, ry=3700, armed=True, takeoff=True, light=True).pack()
        self.assertEqual(len(data), 28)
        fields = CONTROL.unpack(data)
        self.assertEqual(fields[:5], (1, 2048, 2048, 3848, 3700))
        self.assertEqual(fields[5:], (1, 0, 0, 0, 1, 1, 0, 0))
        self.assertEqual(Stick.unpack(data).rx, 3848)

    def test_status_layout_and_fragmented_gateway_rx(self):
        data = status_frame('02:42:00:00:00:01', Simulator.MAC, '蝴蝶一', armed=True)
        self.assertEqual(len(data), 40)
        status = parse_status(data)
        self.assertEqual(status['bound_mac'], Simulator.MAC)
        self.assertEqual(status['name'], '蝴蝶一')
        line = f'RX 02:42:00:00:00:01 -48 {data.hex()}\r\n'.encode()
        d = LineDecoder()
        events = []
        for b in line:
            events.extend(d.feed(bytes([b])))
        self.assertEqual(events[0]['data'], data)
        self.assertEqual(events[0]['rssi'], -48)

    def test_decoder_recovers_after_oversized_and_bad_frames(self):
        d = LineDecoder()
        events = d.feed(b'x'*5000+b'\nRX bad -40 00\nGW BF-GW/1 02:42:FF:00:00:01 1\n')
        self.assertEqual([e['kind'] for e in events], ['bad', 'bad', 'hello'])
        self.assertEqual(decode_line('RX 02:42:00:00:00:01 -40 zz')['kind'], 'bad')

    def test_tx_envelope_is_addressed_and_length_bounded(self):
        line = command_line('02:42:00:00:00:01', Stick().pack(), 42)
        self.assertTrue(line.startswith(b'TX 42 02:42:00:00:00:01 '))
        with self.assertRaises(ValueError):
            command_line('02:42:00:00:00:01', bytes(251), 42)

    def test_v54_struct_sizes_control_extended_and_utf8_status(self):
        self.assertEqual((CONTROL.size, TELEMETRY.size, STATUS.size, RAW_IMU.size), (28, 32, 40, 58))
        raw = Stick(rx=1500, ry=2600, armed=True, stunt=True, buttons_ext=0x5A).pack(pairing=True)
        parsed = parse_control(raw)
        self.assertTrue(parsed['pairing'])
        self.assertTrue(parsed['stunt'])
        self.assertEqual(parsed['buttons_ext'], 0x5A)
        unpacked = Stick.unpack(raw)
        self.assertTrue(unpacked.stunt)
        self.assertEqual(unpacked.buttons_ext, 0x5A)
        unbound = parse_status(status_frame('02:42:00:00:00:01', BROADCAST, '一只非常非常长的中文蝴蝶名字'))
        self.assertFalse(unbound['bound_flag'])
        self.assertEqual(unbound['bound_mac'], BROADCAST)
        self.assertLessEqual(len(unbound['name'].encode('utf-8')), 19)
        self.assertNotIn('\ufffd', unbound['name'])

    def test_telemetry_and_raw_imu_roundtrip_and_dispatch(self):
        mac = 'F0:F5:BD:B4:FE:94'
        tbytes = telemetry_frame(
            mac, roll_deg=3.55, pitch_deg=-2.34, heading_deg=22.63, alt_m=1.25,
            range_cm=(210, 345, UWB_RANGE_INVALID, 412), uwb_seq=17, uwb_tag=3,
            battery=827, armed=True, flying=True,
        )
        self.assertEqual(len(tbytes), 32)
        tf = parse_butterfly_frame(tbytes)
        self.assertEqual(tf['kind'], 'telemetry')
        self.assertEqual(tf['mac'], mac)
        self.assertAlmostEqual(tf['roll_deg'], 3.55, places=2)
        self.assertAlmostEqual(tf['pitch_deg'], -2.34, places=2)
        self.assertAlmostEqual(tf['heading_deg'], 22.63, places=2)
        self.assertAlmostEqual(tf['alt_m'], 1.25, places=2)
        self.assertTrue(tf['uwb_valid'])
        self.assertEqual(tf['uwb_anchor_count'], 3)
        self.assertEqual(tf['ranges_m'], {0: 2.1, 1: 3.45, 3: 4.12})
        self.assertEqual(tf['uwb_seq'], 17)
        self.assertEqual(tf['uwb_tag'], 3)
        self.assertAlmostEqual(tf['battery'], 8.27, places=2)
        # Wrong magic must be rejected.
        bad = bytearray(tbytes); bad[0] ^= 0xFF
        self.assertIsNone(parse_butterfly_frame(bytes(bad)))

        rbytes = raw_imu_frame(
            mac, seq=255, gyro_raw=(10, -20, 30), mag_raw=(1, 2, 3), acc_raw=(0, 0, 16384),
            gyro_dps=(12.3, -4.5, 67.8), mag_uT=(21.5, -10.2, 42.0), acc_mg=(-15, 25, 998),
            alt_rel_m=0.85, alt_abs_m=123.45, temp_c=34.56, mount_deg=180.0,
            armed=True, flying=False, mag_valid=True, baro_valid=True, imu_valid=True,
        )
        self.assertEqual(len(rbytes), 58)
        rf = parse_butterfly_frame(rbytes)
        self.assertEqual(rf['kind'], 'raw_imu')
        self.assertEqual(rf['seq'], 255)
        self.assertTrue(rf['mag_valid'] and rf['baro_valid'] and rf['imu_valid'])
        self.assertEqual(rf['gyro_raw'], (10, -20, 30))
        self.assertAlmostEqual(rf['gyro_dps'][0], 12.3, places=1)
        self.assertAlmostEqual(rf['alt_rel_m'], 0.85, places=2)
        self.assertAlmostEqual(rf['alt_abs_m'], 123.45, places=2)
        self.assertAlmostEqual(rf['temp_c'], 34.56, places=2)
        self.assertAlmostEqual(rf['mount_deg'], 180.0, places=2)
        self.assertEqual(rotate_sensor_to_body((10.0, -5.0, 1000.0), 180.0), (-10.0, 5.0, 1000.0))
        self.assertEqual(rotate_sensor_to_body((10.0, -5.0, 1000.0), 0.0), (10.0, -5.0, 1000.0))

    def test_real_captured_telemetry_from_received_jsonl(self):
        capture = Path(__file__).resolve().parent / 'received.jsonl'
        if not capture.exists():
            self.skipTest('received.jsonl not present')
        decoded = []
        for line in capture.read_text(encoding='utf-8').splitlines():
            item = json.loads(line)
            if item.get('kind') == 'radio':
                frame = parse_butterfly_frame(bytes.fromhex(item['data']))
                self.assertIsNotNone(frame)
                self.assertEqual(frame['kind'], 'telemetry')
                self.assertEqual(frame['mac'], item['mac'])
                decoded.append(frame)
        self.assertGreater(len(decoded), 0)
        self.assertAlmostEqual(decoded[0]['battery'], 8.27, places=2)
        self.assertFalse(decoded[0]['uwb_valid'])


class PositionTests(unittest.TestCase):
    def setUp(self):
        self.m = demo_mission()
        self.fleet = Fleet(self.m, demo=True)
        self.sim = Simulator(self.m)

    def height(self, now=100., z=1., **changes):
        value = dict(type='height', tag=1, z_m=z, timestamp=1000+now, valid=True,
                     source='barometer', frame='room', unit='m', demo=True)
        value.update(changes)
        return self.fleet.ingest_height(value, now, 1000+now)

    def test_slant_ranges_with_known_baro_height(self):
        point = (2.4, 4.3, 1.25)
        ds = {k: math.dist(a, point) for k, a in self.m.anchors.items()}
        x, y, rms = solve_xy(self.m.anchors, ds, point[2], 0.2)
        self.assertAlmostEqual(x, point[0], places=5)
        self.assertAlmostEqual(y, point[1], places=5)
        self.assertLess(rms, 1e-5)

    def test_reject_collinear_and_inconsistent_geometry(self):
        with self.assertRaises(ValueError):
            solve_xy({0:(0,0,1), 1:(1,0,1), 2:(2,0,1)}, {0:1,1:1,2:1}, 1, .2)
        with self.assertRaises(ValueError):
            solve_xy(self.m.anchors, {0:1,1:1,2:1,3:1}, 1, .2)

    def test_height_rejects_stale_future_replay_wrong_frame_and_demo(self):
        self.assertTrue(self.height())
        self.assertFalse(self.height())
        for changes in ({'timestamp': 1098}, {'timestamp':1101}, {'frame':'absolute'},
                        {'demo':False}, {'z_m':float('nan')}, {'source':'manual'}, {'tag':True}):
            self.assertFalse(self.height(**changes))

    def test_duplicate_range_does_not_refresh_freshness(self):
        self.fleet.ingest_range((1,0,2.,5), 10.)
        self.fleet.ingest_range((1,0,2.,5), 11.)
        self.assertEqual(self.fleet.runtime[1].ranges[0][1], 10.)

    def test_invalid_height_revokes_position_and_blocks_older_replay(self):
        self.assertTrue(self.height())
        self.assertTrue(self.height(now=100.1,valid=False,z_m=None))
        self.assertIsNone(self.fleet.runtime[1].height)
        self.assertFalse(self.height(now=100.2,timestamp=1100.05))
        self.assertTrue(self.height(now=100.3))

    def test_position_without_barometer_uses_reference_plane(self):
        p = (2., 3., 1.)
        for k, a in self.m.anchors.items():
            self.fleet.ingest_range((1,k,math.dist(a,p),1), 100.)
        self.assertTrue(self.fleet.locate(1,100.))       # no barometer: 1.6 m reference plane is enough
        self.assertEqual(self.fleet.runtime[1].pose.z, UWB_REFERENCE_HEIGHT)
        self.height()
        self.assertTrue(self.fleet.locate(1,100.))
        self.assertFalse(self.fleet.locate(1,102.))

    def test_flat_mode_locates_from_ranges_alone_at_the_assumed_height(self):
        self.m.use_height = False                       # height switched off: only the horizontal position counts
        p = (2., 3., 1.)                                # flying exactly at the assumed height
        for k, a in self.m.anchors.items():
            self.fleet.ingest_range((1, k, math.dist(a, p), 1), 100.)
        self.assertTrue(self.fleet.locate(1, 100.))
        pose = self.fleet.runtime[1].pose
        self.assertAlmostEqual(pose.x, 2., delta=.02); self.assertAlmostEqual(pose.y, 3., delta=.02)
        self.assertEqual((pose.z, pose.vz), (self.m.flat_height, 0.))
        self.assertIn('不使用高度', pose.mode)
        self.assertIsNone(self.fleet.runtime[1].height)  # no barometer was ever needed
        self.assertTrue(self.fleet.locate(1, 101.))      # the height time limit does not apply...
        self.assertFalse(self.fleet.locate(1, 101.3))    # ...the range limit still does
        high = (2., 3., 2.2)                             # 1.2 m above the assumed height: centimetres of error
        for k, a in self.m.anchors.items():
            self.fleet.ingest_range((1, k, math.dist(a, high), 2), 101.5)
        self.assertTrue(self.fleet.locate(1, 101.5))
        self.assertAlmostEqual(self.fleet.runtime[1].pose.x, 2., delta=.1)
        self.assertAlmostEqual(self.fleet.runtime[1].pose.y, 3., delta=.1)

    def test_speed_is_estimated_from_consecutive_fixes(self):
        self.m.use_height = False
        for k, a in self.m.anchors.items():
            self.fleet.ingest_range((1, k, math.dist(a, (2., 3., 1.)), 1), 100.)
        self.assertTrue(self.fleet.locate(1, 100.))
        for k, a in self.m.anchors.items():
            self.fleet.ingest_range((1, k, math.dist(a, (2., 3.4, 1.)), 2), 100.2)
        self.assertTrue(self.fleet.locate(1, 100.2))
        self.assertGreater(self.fleet.runtime[1].speed, 1.0)       # 0.4 m in 0.2 s

    def test_spoofed_payload_mac_cannot_attach_another_vehicle(self):
        self.fleet.gateway_mac = Simulator.MAC
        p = status_frame(self.m.vehicles[0].mac, Simulator.MAC, 'fake')
        self.fleet.ingest_radio(self.m.vehicles[1].mac, p, -30, 100., 1000.)
        self.assertFalse(self.fleet.online(1,100.))

    def test_observing_a_flying_butterfly_does_not_send_control_or_disarm(self):
        self.fleet.gateway_mac, self.fleet.link_ready = Simulator.MAC, True
        mac = self.m.vehicles[0].mac
        packet = status_frame(mac,Simulator.MAC,'flying',armed=True,flying=True)
        self.fleet.ingest_radio(mac,packet,-40,100.,1100.)
        self.assertTrue(self.fleet.online(1,100.))
        self.assertTrue(self.fleet.runtime[1].stick.armed)
        self.assertEqual(self.fleet.output_frames(),{})
        self.fleet.runtime[1].control_active = True
        self.assertTrue(Stick.unpack(self.fleet.output_frames()[mac]).armed)

    def test_telemetry_provides_filtered_baro_and_uwb_without_using_baro_for_fix(self):
        f = Fleet(self.m)
        f.gateway_mac = Simulator.MAC
        v = self.m.vehicles[0]
        point = (2.5, 3.5, 1.2)
        range_cm = tuple(round(math.dist(self.m.anchors[i], point) * 100) for i in range(4))
        t1 = telemetry_frame(v.mac, roll_deg=1.5, pitch_deg=-0.5, heading_deg=90.0, alt_m=1.2,
                             range_cm=range_cm, uwb_seq=10, uwb_tag=v.tag, battery=810)
        f.ingest_radio(v.mac, t1, -42, 100.0, 1100.0)
        self.assertTrue(f.locate(v.number, 100.0))
        self.assertAlmostEqual(f.runtime[v.number].pose.x, point[0], delta=0.05)
        self.assertAlmostEqual(f.runtime[v.number].pose.y, point[1], delta=0.05)
        # Same uwb_seq must not refresh UWB range freshness timestamp.
        f.ingest_radio(v.mac, t1, -42, 100.5, 1100.5)
        self.assertEqual(f.runtime[v.number].ranges[0][1], 100.0)
        # 58 B raw IMU reporting baro_valid=False revokes telemetry height.
        r_no_baro = raw_imu_frame(v.mac, seq=1, baro_valid=False, mag_valid=False, imu_valid=True)
        f.ingest_radio(v.mac, r_no_baro, -42, 100.6, 1100.6)
        self.assertIsNone(f.runtime[v.number].height)
        self.assertTrue(f.locate(v.number, 100.6))       # barometer invalid no longer blocks the fix
        self.assertEqual(f.runtime[v.number].pose.z, UWB_REFERENCE_HEIGHT)
        # Spoofed payload MAC must be ignored.
        spoof = telemetry_frame(v.mac, alt_m=2.0)
        f.ingest_radio(self.m.vehicles[1].mac, spoof, -30, 100.7, 1100.7)
        self.assertEqual(f.runtime[v.number].alt_baro_m, 1.2)


class MissionTests(unittest.TestCase):
    def test_atomic_save_roundtrip(self):
        m = demo_mission()
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            path = Path(directory)/'mission.json'
            save_mission(path,m)
            loaded = load_mission(path)
            self.assertEqual(loaded.to_dict(),m.to_dict())

    def test_reject_duplicate_tag_nan_and_outside_waypoint(self):
        for mutate in (lambda m: setattr(m.vehicles[1],'tag',m.vehicles[0].tag),
                       lambda m: setattr(m,'width',float('nan')),
                       lambda m: m.vehicles[0].route.append(Waypoint(-1,2,1))):
            m = demo_mission()
            mutate(m)
            with self.assertRaises(ValueError):
                m.validate()

    def test_arrival_height_tolerance_defaults_to_one_metre_and_survives_old_files(self):
        m = demo_mission()
        self.assertEqual(m.arrival_height, 1.0)          # was a hard-coded 0.25 m in the guidance
        m.arrival_height = .6
        self.assertEqual(Mission.from_dict(m.to_dict()).arrival_height, .6)
        old = m.to_dict(); del old['arrival_height']     # saved before this parameter existed
        self.assertEqual(Mission.from_dict(old).arrival_height, 1.0)
        for bad in (0, -1, float('nan')):
            m.arrival_height = bad
            with self.assertRaises(ValueError):
                m.validate()

    def test_turn_lead_defaults_to_off_and_is_validated(self):
        m = demo_mission()
        self.assertEqual(m.turn_lead, 0.0)                 # off until the operator sets it
        m.turn_lead = 2.5
        self.assertEqual(Mission.from_dict(m.to_dict()).turn_lead, 2.5)
        old = m.to_dict(); del old['turn_lead']             # saved before this parameter existed
        self.assertEqual(Mission.from_dict(old).turn_lead, 0.0)
        for bad in (-1, 11, float('nan')):
            m.turn_lead = bad
            with self.assertRaises(ValueError):
                m.validate()

    def test_default_mission_uses_the_measured_site_preset(self):
        m = default_mission()
        self.assertEqual((m.width, m.depth, m.ceiling), (4.2, 7.2, 6.0))
        self.assertEqual((m.margin, m.arrival_radius, m.min_separation), (.3, .45, .6))
        self.assertEqual((m.range_ttl, m.height_ttl, m.max_rms), (1.2, 1.0, .4))
        self.assertEqual((m.arrival_height, m.flat_height, m.turn_lead), (1.0, 1.6, 0.0))
        self.assertEqual(m.anchors, {0: (0., 0., 1.6), 1: (4.2, 0., 1.6),
                                     2: (4.2, 7.2, 1.6), 3: (0., 7.2, 1.6)})
        self.assertEqual(m.route_mode, 'path')

    def test_route_mode_defaults_to_path_and_is_validated(self):
        m = demo_mission()
        self.assertEqual(m.route_mode, 'path')              # 沿线跟踪 is the new default
        m.route_mode = 'point'
        self.assertEqual(Mission.from_dict(m.to_dict()).route_mode, 'point')
        old = m.to_dict(); del old['route_mode']            # saved before this switch existed
        self.assertEqual(Mission.from_dict(old).route_mode, 'path')
        m.route_mode = 'circle'
        with self.assertRaises(ValueError):
            m.validate()

    def test_height_switch_defaults_to_on_and_survives_old_files(self):
        m = demo_mission()
        self.assertTrue(m.use_height)                    # height data is used until the operator switches it off
        self.assertFalse(m.flat)
        self.assertEqual(m.flat_height, 1.0)             # what a butterfly is assumed to fly at when height is off
        m.use_height, m.flat_height = False, 1.6
        self.assertTrue(m.flat)
        self.assertEqual(Mission.from_dict(m.to_dict()).flat_height, 1.6)
        old = m.to_dict(); del old['use_height']; del old['flat_height']   # saved before the switch existed
        self.assertTrue(Mission.from_dict(old).use_height)
        for bad in (-1, 31, float('nan')):
            m.flat_height = bad
            with self.assertRaises(ValueError):
                m.validate()


class FlightTests(unittest.TestCase):
    @staticmethod
    def fly(f, sim, seconds, now):
        for _ in range(int(seconds/.03)):
            now += .03
            sim.tick(f,.03,now,1000+now)
            f.tick(now)
        return now

    def test_launched_fleet_flies_its_routes_and_lands_at_the_last_point(self):
        m = demo_mission()
        f, sim = Fleet(m,demo=True), Simulator(m)
        for r in f.runtime.values():
            r.unlocked = r.stick.armed = True
        now = self.fly(f, sim, .3, 100.)
        with self.assertRaisesRegex(ValueError,'解锁'):
            Fleet(m,demo=True).launch([1], now)          # never unlocked by the operator
        f.launch([1,2,3], now)
        self.assertTrue(all(r.launching for r in f.runtime.values()))
        for _ in range(1500):
            now = self.fly(f, sim, .03, now)
            if all(r.state == '已降落' for r in f.runtime.values()):
                break
        for v in m.vehicles:
            r = f.runtime[v.number]
            self.assertEqual(r.state, '已降落')
            self.assertFalse(r.stick.armed or r.running or r.landing or r.launching)
            # It comes down on the last waypoint, not wherever the route used to stop.
            self.assertLess(math.hypot(r.pose.x-v.route[-1].x, r.pose.y-v.route[-1].y), .8)
        self.assertTrue(all(Stick.unpack(frame).armed is False for frame in f.output_frames().values()))

    def test_route_exits_immediately_when_radio_beacon_is_lost(self):
        m = demo_mission()
        f, sim = Fleet(m,demo=True), Simulator(m)
        for r in f.runtime.values():
            r.unlocked = r.stick.armed = True
        now = self.fly(f, sim, .3, 100.)
        f.launch([1,2,3], now)
        now = self.fly(f, sim, 2., now)
        self.assertTrue(all(r.running for r in f.runtime.values()))
        for r in f.runtime.values():
            r.beacon_stamp = now-6                       # no beacon bound to this gateway any more
        f.tick(now+.03)
        self.assertFalse(any(r.running for r in f.runtime.values()))
        self.assertTrue(all(r.stick.rx == 2048 and r.stick.ry == 2048 for r in f.runtime.values()))
        self.assertTrue(all('状态回传' in r.reason for r in f.runtime.values()))

    def test_route_exits_immediately_on_a_position_dropout(self):
        f, r = self.parked([Waypoint(2., 5., 1.), Waypoint(4., 5., 1.)])
        bad = {'on': False}
        def locate(number, now):                            # asked for every vehicle: only butterfly 1 is stubbed
            if number != 1:
                return True
            if bad['on']:
                r.reason = '测距残差超限：0.5 m'
            else:
                r.course_stamp, r.reason = now, ''
            return not bad['on']
        f.locate = locate
        r.pose = Pose(2., 1., 1., 100.)                    # airborne at 1 m
        f.launch([1], 100.)
        r.flying, r.course = True, 0.                       # heading along +x, waypoint 1 is straight ahead in +y
        f.tick(100.05)
        self.assertTrue(r.running) and self.assertNotEqual(r.stick.rx, 2048)
        bad['on'] = True
        f.tick(100.2)
        self.assertFalse(r.running)
        self.assertEqual((r.stick.rx, r.stick.ry), (2048, 2048))
        self.assertIn('测距残差超限', r.reason)

    def test_launch_exits_immediately_when_position_is_lost(self):
        f, r = self.parked([Waypoint(2., 5., 1.)])
        f.launch([1], 100.)
        f.tick(100.05)
        self.assertTrue(r.launching)
        f.locate = lambda number, now: False
        r.reason = '测距残差超限：0.5 m'
        f.tick(100.2)
        self.assertFalse(r.launching or r.running)
        self.assertIn('测距残差超限', r.reason)

    def test_legacy_delayed_start_still_flies_a_looping_route(self):
        # The old Tk window arms, pulses takeoff and calls start() about 1.2 s later.
        m = demo_mission()
        for v in m.vehicles:
            v.loop = True
        f, sim = Fleet(m,demo=True), Simulator(m)
        now = 100.
        for r in f.runtime.values():
            r.stick.armed, r.takeoff_until = True, now+.3
        now = self.fly(f, sim, 1.35, now)
        f.start([1,2,3], now)
        now = self.fly(f, sim, 36., now)
        self.assertTrue(all(r.running and r.laps >= 1 for r in f.runtime.values()))
        self.assertFalse(any(r.landing for r in f.runtime.values()))

    def parked(self, route):
        """A real-mode butterfly unlocked and sitting at its route start, no simulator."""
        m = demo_mission()
        v = m.vehicles[0]
        v.route, v.calibrated = route, True
        f = Fleet(m, demo=True)
        f.link_ready = True
        r = f.runtime[1]
        r.bound, r.beacon_stamp = True, 100.
        r.unlocked = r.stick.armed = True
        f.locate = lambda number, now: True
        r.pose = Pose(2., 1., 0., 100.)
        return f, r

    def test_takeoff_starts_with_a_full_stick_pulse_towards_the_first_waypoint(self):
        f, r = self.parked([Waypoint(2., 3., 1.)])       # first leg is due north
        v = f.vehicle(1)
        r.course, r.course_stamp = 0., 100.              # facing east: waypoint is 90° left
        self.assertEqual(f._takeoff_prime_rx(v, r, 100.), 1)       # turn_sign=-1: rx=1 is left
        r.course = None
        self.assertEqual(f._takeoff_prime_rx(v, r, 100.), 4095)    # no heading: default right
        r.course, r.course_stamp = 0., 100.
        f.launch([1], 100.)
        self.assertAlmostEqual(r.prime_until, 100.2)
        f.tick(100.05)
        self.assertEqual(r.stick.rx, 1)                 # full-stick pulse, not the centred launch stick
        f.tick(100.21)
        self.assertEqual(r.stick.rx, 2048)              # pulse over: normal launch control

    def test_real_launch_needs_the_operator_unlock_and_engages_once_airborne(self):
        f, r = self.parked([Waypoint(3., 3., 1.)])
        # The status frame reports it armed, but no operator clicked 解锁: still not a launch target.
        r.unlocked = False
        with self.assertRaisesRegex(ValueError,'解锁'):
            f.launch([1], 100.)
        r.unlocked = True
        f.launch([1], 100.)
        f.tick(100.05)
        self.assertTrue(r.launching and not r.running)
        self.assertTrue(r.stick.takeoff)     # the one-key takeoff bit rides on the control frame
        r.flying, r.course, r.course_stamp = True, 1.57, 100.1
        f.tick(100.15)
        self.assertTrue(r.running and r.land_at_end);self.assertFalse(r.launching)
        f.tick(100.35)                        # the 0.3 s takeoff pulse is over by now
        self.assertFalse(r.stick.takeoff)
        # Nothing takes off within the launch window: give the wings back, still unlocked on the floor.
        r2 = f.runtime[1]
        r2.launching, r2.running, r2.flying = True, False, False
        r2.beacon_stamp = 100.+launch_timeout+1.       # link still fine, it simply never left the floor
        f.tick(100.+launch_timeout+1.)
        self.assertFalse(r2.launching or r2.stick.takeoff)
        self.assertIn('起飞后', r2.reason)

    def test_real_launch_is_refused_until_calibrated_and_acknowledged(self):
        m = demo_mission()
        f = Fleet(m)                               # real mode: no simulator shortcuts
        f.link_ready = True
        r = f.runtime[1]
        r.bound, r.beacon_stamp = True, 100.
        r.unlocked = r.stick.armed = True
        f.locate = lambda number, now: True
        r.pose = Pose(2., 1., 0., 100.)
        with self.assertRaisesRegex(ValueError,'校准'):
            f.launch([1], 100.)
        m.vehicles[0].calibrated = True
        with self.assertRaisesRegex(ValueError,'回执'):      # no proof yet that the arm bit arrived
            f.launch([1], 100.)
        r.armed_report = True
        f.report_delivery(m.vehicles[0].mac, True, 98.9)     # receipt older than a second
        with self.assertRaisesRegex(ValueError,'回执'):
            f.launch([1], 100.)
        f.report_delivery(m.vehicles[0].mac, True, 100.)
        f.launch([1], 100.)
        self.assertTrue(r.launching and r.control_active and r.stick.armed)

    def test_preflight_reports_why_takeoff_would_be_refused_without_starting_it(self):
        m = demo_mission()
        f = Fleet(m)                               # real mode: no simulator shortcuts
        f.link_ready = True
        r = f.runtime[1]
        r.bound, r.beacon_stamp = True, 100.
        r.unlocked = r.stick.armed = True
        f.locate = lambda number, now: True
        r.pose = Pose(2., 1., 0., 100.)
        # The operator sees the same words launch() raises, before confirming anything.
        failures = f.preflight([1], 100.)
        with self.assertRaises(ValueError) as refused:
            f.launch([1], 100.)
        self.assertEqual(failures, str(refused.exception).split('\n'))
        self.assertEqual(failures, ['蝴蝶 1：需完成实机转向与爬升校准'])
        # Asking costs nothing: still parked and unlocked, no takeoff bit was ever set.
        self.assertFalse(r.launching or r.running or r.stick.takeoff or r.takeoff_until)
        m.vehicles[0].calibrated = True
        r.armed_report = True
        f.report_delivery(m.vehicles[0].mac, True, 100.)
        self.assertEqual(f.preflight([1], 100.), [])
        # A gateway problem is reported once, not once per butterfly.
        f.link_ready = False
        f.runtime[2].unlocked = f.runtime[2].stick.armed = True
        self.assertEqual(f.preflight([1, 2], 100.), ['网关尚未完成 BF-GW/1 握手'])

    def test_waypoint_counts_as_reached_within_the_arrival_height_tolerance(self):
        route = [Waypoint(2., 1., 1.5), Waypoint(2., 3., 1.5), Waypoint(2., 5., 1.5)]
        f, r = self.parked(route)
        f.mission.route_mode = 'point'                  # arrival_height is a point-chasing rule
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, 0., 100.
        f.tick(100.05)
        r.pose = Pose(2., 1., .9, 100.1)                # right over waypoint 1, 0.6 m under its height
        f.tick(100.11)
        self.assertEqual(r.waypoint, 1)                 # default 1.0 m: within reach, move on
        f, r = self.parked(route)
        f.mission.route_mode = 'point'
        f.mission.arrival_height = .25                  # the old hard-coded value keeps waiting for the height
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, 0., 100.
        f.tick(100.05)
        r.pose = Pose(2., 1., .9, 100.1)
        f.tick(100.11)
        self.assertEqual(r.waypoint, 0); self.assertGreater(r.stick.ry, 2048)   # still climbing to 1.5 m
        r.waypoint, r.pose = 2, Pose(2., 5., .4, 100.16)   # over the landing spot, 1.1 m under its descent height
        f.tick(100.16)
        self.assertTrue(r.landing)                      # the landing spot never waits for its height

    def test_landing_holds_over_the_last_point_and_stops_the_wings_at_the_floor(self):
        f, r = self.parked([Waypoint(3., 5., .6)])
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, 0., 100.    # airborne after the takeoff pulse
        f.tick(100.05)
        r.pose = Pose(3., 5., 1.2, 100.1)    # reaches the landing spot, higher than its approach height
        f.tick(100.11)
        self.assertTrue(r.landing and not r.running);self.assertEqual(r.state, '降落中')
        f.tick(100.2)
        self.assertLess(r.stick.ry, 2048-200);self.assertEqual(r.stick.rx, 2048)   # dive, no turning
        for z, stamp in ((.8, 100.4), (.4, 100.7), (.14, 101.)):
            r.pose = Pose(3., 5., z, stamp)
            f.tick(stamp+.01)
            if z > .15:
                self.assertTrue(r.landing);self.assertTrue(r.stick.armed)
        self.assertEqual(r.state, '已降落')
        self.assertFalse(r.stick.armed or r.landing or r.unlocked);self.assertTrue(r.control_active)

    def test_touchdown_is_also_detected_when_the_barometer_stops_falling_low_down(self):
        f, r = self.parked([Waypoint(3., 3., 1.)])
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, 0., 100.
        f.tick(100.05);r.pose = Pose(3., 3., .6, 100.1);f.tick(100.11)
        for step in range(8):
            stamp = 100.3+step*.4
            r.pose = Pose(3., 3., .26, stamp)     # on the floor, but the height reads 26 cm
            f.tick(stamp+.01)
        self.assertEqual(r.state, '已降落')
        # Stuck higher up: never disarm in the air, hand it over after the landing timeout instead.
        f, r = self.parked([Waypoint(3., 3., 1.)])
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, 0., 100.
        f.tick(100.05);r.pose = Pose(3., 3., 1.4, 100.1);f.tick(100.11)
        self.assertTrue(r.landing)
        for step in range(int(land_timeout/.5)+2):
            r.pose = Pose(3., 3., 1.4, 100.2+step*.5);r.beacon_stamp = 100.2+step*.5
            f.tick(100.2+step*.5+.01)
        self.assertFalse(r.landing or r.running)
        self.assertTrue(r.stick.armed);self.assertIn('降落超过', r.reason)

    def test_flat_guidance_never_steers_by_height_and_locks_at_the_last_point(self):
        f, r = self.parked([Waypoint(2., 3., 2.5), Waypoint(4., 3., 2.5)])
        f.mission.use_height = False
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, 0., 100.
        f.tick(100.05)
        self.assertTrue(r.running, r.reason)
        r.pose = Pose(2., 1., 1., 100.1)                 # 1.5 m under the waypoint height
        f.tick(100.11)
        self.assertTrue(r.running, r.reason)
        self.assertEqual(r.stick.ry, 2048)                # no climb: the butterfly keeps the height its own controller holds
        self.assertNotEqual(r.stick.rx, 2048)             # the turn towards the waypoint is steered as usual
        r.pose = Pose(2., 3., 1., 100.16)                 # over waypoint 1: reached whatever the height
        f.tick(100.17)
        self.assertEqual(r.waypoint, 1)
        r.pose = Pose(4., 3., 1.9, 100.2)                 # reaches the last point
        f.tick(100.21)
        self.assertEqual(r.state, '已降落')               # height is off: the wings stop right there
        self.assertFalse(r.stick.armed or r.running or r.landing or r.unlocked); self.assertTrue(r.control_active)
        self.assertIn('上锁', f.notices[-1])
        self.assertTrue(all(not Stick.unpack(frame).armed for frame in f.output_frames().values()))

    def test_flat_mode_checks_only_the_horizontal_boundary(self):
        f, r = self.parked([Waypoint(2., 7., 1.)])
        f.mission.use_height = False; f.mission.flat_height = 3.   # as high as the ceiling: no room for a 3-D boundary
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, math.pi/2, 100.
        r.pose = Pose(2., 3., 3., 100.04)                # at the assumed height, well short of the waypoint
        f.tick(100.05)
        f.tick(100.06)
        self.assertTrue(r.running, r.reason)              # a 3-D boundary would stop it here: 3 m is past ceiling - margin
        r.pose = Pose(2., 7.75, 3., 100.1)                # past the horizontal boundary
        f.tick(100.11)
        self.assertFalse(r.running); self.assertIn('边界', r.reason)

    def test_flat_preflight_does_not_wait_for_the_barometer(self):
        m = demo_mission(); v = m.vehicles[0]; v.calibrated = True; m.use_height = False
        f = Fleet(m); f.link_ready = True; f.gateway_mac = Simulator.MAC
        r = f.runtime[1]; r.bound, r.beacon_stamp = True, 100.
        r.unlocked = r.stick.armed = r.armed_report = True
        f.report_delivery(v.mac, True, 100.)
        p = (2., 3., 1.)
        for k, a in m.anchors.items():
            f.ingest_range((1, k, math.dist(a, p), 1), 100.)
        self.assertIsNone(r.height)
        self.assertEqual(f.preflight([1], 100.), [])
        f.launch([1], 100.); self.assertTrue(r.launching)

    def test_launched_fleet_flies_and_locks_at_the_last_point_without_height(self):
        m = demo_mission(); m.use_height = False
        f, sim = Fleet(m, demo=True), Simulator(m)
        for r in f.runtime.values():
            r.unlocked = r.stick.armed = True
        now = self.fly(f, sim, .3, 100.)
        f.launch([1, 2, 3], now)
        diving = set()
        for _ in range(1500):
            now = self.fly(f, sim, .03, now)
            diving.update(v.number for v in m.vehicles if f.runtime[v.number].landing or f.runtime[v.number].stick.ry != 2048)
            if all(r.state == '已降落' for r in f.runtime.values()):
                break
        self.assertEqual(diving, set())                   # height is off: never a descent command, never a landing phase
        for v in m.vehicles:
            r = f.runtime[v.number]
            self.assertEqual(r.state, '已降落', r.reason)
            self.assertFalse(r.stick.armed or r.landing or r.running)   # locked straight over the last point
            self.assertLess(math.hypot(r.pose.x-v.route[-1].x, r.pose.y-v.route[-1].y), .8)

    def test_fitted_route_passes_through_waypoints_and_rounds_the_corner(self):
        route = [Waypoint(2., 1., 1.), Waypoint(2., 3., 1.), Waypoint(4., 3., 1.)]
        path = build_route_path(route)
        self.assertFalse(path.closed)
        for w in route:
            self.assertTrue(any(math.hypot(x-w.x, y-w.y) < 1e-6 for x, y, _ in path.points))
        # The first leg is x = 2; a Catmull-Rom arc bows to the inside of the right turn.
        self.assertTrue(any(x < 1.99 for x, y, _ in path.points if 1.2 < y < 2.8))
        loop = build_route_path(route, loop=True)
        self.assertTrue(loop.closed)
        self.assertLess(math.hypot(loop.points[-1][0]-route[0].x, loop.points[-1][1]-route[0].y), 1e-6)

    def test_path_guidance_turns_before_the_corner(self):
        f, r = self.parked([Waypoint(2., 1., 1.), Waypoint(2., 3., 1.), Waypoint(4., 3., 1.)])
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, math.pi/2, 100.
        f.tick(100.05)                                   # launch -> running, still inside the takeoff pulse
        # 0.8 m before the corner, still flying north at 1 m/s. Pure pursuit with lookahead must
        # already aim at the next leg (east), so rx goes right before the waypoint is reached.
        r.pose = Pose(2., 2.2, 1., 100.24, 0, 0., 1.)
        r.course, r.course_stamp = math.pi/2, 100.24
        f.tick(100.25)
        self.assertTrue(r.running)
        self.assertEqual(r.waypoint, 1)                   # already past waypoint 1, aiming for the corner
        self.assertGreater(r.stick.rx, 2048+300)          # right turn starts early
        f.mission.route_mode = 'point'                    # point chasing still aims straight at the corner
        f.paths.clear(); r.waypoint, r.path_index = 1, 0
        f.tick(100.26)
        self.assertLess(abs(r.stick.rx-2048), 300)

    def test_path_guidance_chases_the_real_last_point_and_converges(self):
        f, r = self.parked([Waypoint(2., 2., 1.), Waypoint(4., 6., 1.)])
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, math.pi/4, 100.
        f.tick(100.05)
        r.pose = Pose(3.4, 5.4, 1., 100.24, 0, 1., 1.)    # about 0.85 m from the last waypoint
        r.course, r.course_stamp = 0., 100.24             # flying east, the point is 45° to the left
        f.tick(100.25)
        self.assertLess(r.stick.rx, 2048-200)             # direct bearing to the point, not the curve
        r.pose = Pose(3.8, 5.8, 1., 100.26, 0, 1., 1.)    # inside the arrival radius
        f.tick(100.27)
        self.assertTrue(r.landing)                        # height on: descend over the point

    def test_turn_lead_switches_to_the_next_waypoint_before_reaching_the_current_one(self):
        f, r = self.parked([Waypoint(2., 3., 1.), Waypoint(4., 3., 1.), Waypoint(4., 6., 1.)])
        f.mission.route_mode = 'point'
        f.mission.turn_lead = 1.5
        f.launch([1], 100.)
        r.flying, r.course = True, math.pi/2               # flying along +y at right angles to the next leg
        r.pose = Pose(2., 1., 1., 100.04); r.course_stamp = 100.04
        f.tick(100.05)
        self.assertEqual(r.waypoint, 0)                    # speed not known yet: nothing to lead
        r.speed = 2.
        f.tick(100.06)                                     # 2 m/s x 1.5 s = 3 m ahead: waypoint 1 is behind the lead point
        self.assertEqual(r.waypoint, 1)
        self.assertGreater(r.stick.rx, 2048)               # already steering right, towards waypoint 2

    def test_auto_route_steering_is_boosted_and_clamped_at_the_new_limit(self):
        f, r = self.parked([Waypoint(4., 3., 1.)])
        v = f.vehicle(1); v.turn_gain = 800.
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, 0., 100.
        r.pose = Pose(2., 1., 1., 100.04)
        f.tick(100.05)                                    # enters the route phase
        r.pose = Pose(2., 1., 1., 100.06)                 # 45° right of the target
        f.tick(100.07)
        offset = abs(r.stick.rx-STICK_CENTER)
        self.assertGreater(offset, 1500)                  # old 1500 clamp could not produce this
        self.assertGreater(offset, 800*.785*AUTO_TURN_GAIN*.9)
        r.course, r.course_stamp = math.pi, 100.08        # 135° error: saturate at the new limit
        r.pose = Pose(2., 1., 1., 100.09)
        f.tick(100.10)
        self.assertEqual(abs(r.stick.rx-STICK_CENTER), AUTO_TURN_LIMIT)

    def test_the_last_waypoint_is_never_reached_early_by_the_lead(self):
        f, r = self.parked([Waypoint(2., 3., 1.), Waypoint(2., 6., 1.)])
        f.mission.turn_lead = 1.5
        f.launch([1], 100.)
        r.flying, r.course = True, math.pi/2
        r.pose = Pose(2., 4., 1., 100.04); r.course_stamp = 100.04; r.speed = 2.
        f.tick(100.05)
        f.tick(100.06)                                            # in the route now
        self.assertEqual(r.waypoint, 1); self.assertTrue(r.running)   # 2 m short of the landing spot: keep going
        f.tick(100.21)                                            # takeoff prime (0.2 s) is over
        self.assertEqual(r.stick.rx, 2048)
        r.pose = Pose(2., 5.7, 1., 100.22); r.course_stamp = 100.22
        f.tick(100.23)
        self.assertEqual(r.state, '降落中')                          # the real position reached it

    def test_real_mode_requires_calibration_before_any_route(self):
        m = demo_mission()
        f = Fleet(m)
        f.gateway_mac, f.link_ready = Simulator.MAC, True
        r = f.runtime[1]
        r.bound, r.beacon_stamp = True, 100.
        with self.assertRaisesRegex(ValueError,'校准'):
            f.start([1],100.)
        self.assertFalse(r.running)

    def test_emergency_stop_cancels_takeoff_and_every_arm_bit(self):
        f = Fleet(demo_mission(),demo=True)
        for r in f.runtime.values():
            r.running, r.stick.armed, r.takeoff_until = True, True, 200.
        f.stop([1,2,3])
        f.tick(100.)
        self.assertTrue(all(not r.stick.armed and not r.stick.takeoff and not r.running for r in f.runtime.values()))

    def test_real_guidance_exits_immediately_on_a_downlink_failure(self):
        m = demo_mission()
        m.vehicles[0].calibrated = True
        f = Fleet(m)
        r = f.runtime[1]
        f.link_ready, r.bound, r.beacon_stamp = True, True, 100.
        r.stick.armed = r.armed_report = r.flying = True
        r.course, r.course_stamp = 0., 100.
        r.pose = Pose(1,1,1,100.)
        f.locate = lambda number, now: True
        with self.assertRaisesRegex(ValueError,'回执'):
            f.start([1],100.)
        f.report_delivery(m.vehicles[0].mac,True,100.)
        f.start([1],100.)
        for _ in range(5):
            f.report_delivery(m.vehicles[0].mac,False,100.1)
        f.tick(100.2)
        self.assertFalse(r.running)
        self.assertEqual(r.stick.rx,2048)
        self.assertIn('下行',r.reason)


class SerialTests(unittest.TestCase):
    def test_fake_gateway_full_duplex_and_no_transmit_without_control_snapshot(self):
        class FakeSerial:
            def __init__(self, **kw):
                self.rx = bytearray(b'GW BF-GW/1 02:42:FF:00:00:01 1\n')
                self.writes = []
                self.is_closed = False
            def open(self): pass
            def close(self): self.is_closed = True
            @property
            def in_waiting(self): return len(self.rx)
            def read(self,n):
                out = bytes(self.rx[:n]); del self.rx[:n]; return out
            def write(self,data):
                self.writes.append(data)
                if data.startswith(b'TX '):
                    request = data.split()[1]
                    self.rx.extend(b'ACK '+request+b' QUEUED\nDONE '+request+b' OK\n')
                return len(data)
        fake = FakeSerial()
        events = queue.Queue(maxsize=1000)
        link = SerialLink('FAKE',921600,events,lambda **kw: fake)
        link.start()
        time.sleep(.04)
        self.assertFalse(any(w.startswith(b'TX ') for w in fake.writes))
        link.controls({'02:42:00:00:00:01':Stick().pack()},time.monotonic())
        time.sleep(.08)
        link.closed.set(); link.join(1.)
        self.assertTrue(fake.is_closed)
        self.assertFalse(link.is_alive())
        decoded = []
        while not events.empty():
            e = events.get_nowait()
            if e['kind'] == 'received': decoded.append(e['event']['kind'])
        self.assertIn('hello',decoded)
        self.assertIn('done',decoded)


class FusionTests(unittest.TestCase):
    def test_baro_and_58b_imu_fuse_z_smoothly_and_learn_accel_bias(self):
        m = demo_mission()
        f = Fleet(m)
        v = m.vehicles[0]
        # Feed noisy barometer around 1.50 m plus 58B IMU with +0.05 g static bias.
        noise = [0.22, -0.18, 0.15, -0.25, 0.19, -0.14, 0.21, -0.20, 0.16, -0.17] * 3
        for i, n in enumerate(noise):
            t = 100.0 + i * 0.1
            f.ingest_radio(v.mac, raw_imu_frame(v.mac, seq=i * 2, acc_mg=(0, 0, 1050), mount_deg=180.0), -40, t - 0.05, 1100.0 + t)
            f.ingest_radio(v.mac, telemetry_frame(v.mac, alt_m=1.5 + n), -40, t, 1100.0 + t)
            f.ingest_radio(v.mac, raw_imu_frame(v.mac, seq=i * 2 + 1, acc_mg=(0, 0, 1050), mount_deg=180.0), -40, t + 0.02, 1100.0 + t)
        r = f.runtime[v.number]
        self.assertTrue(r.fusion.z_ready)
        self.assertAlmostEqual(r.fusion.z, 1.5, delta=0.12)
        # Accelerometer Z bias (+0.05 g ~ +0.49 m/s^2) should be learned positively.
        self.assertGreater(r.fusion.bz, 0.1)

    def test_ekf_rejects_single_anchor_multipath_spike_and_holds_through_partial_dropout(self):
        m = demo_mission()
        f = Fleet(m)
        v = m.vehicles[0]
        # Move smoothly along x from 2.0 to 3.0 m at y=4.0, z=1.2 with separate BU01 UWB + 32B baro + 58B IMU.
        for step in range(12):
            t = 100.0 + step * 0.1
            pos = (2.0 + step * 0.08, 4.0, 1.2)
            f.ingest_radio(v.mac, telemetry_frame(v.mac, alt_m=pos[2]), -40, t, 1100.0 + t)
            f.ingest_radio(v.mac, raw_imu_frame(v.mac, seq=step, acc_mg=(0, 0, 1000), mount_deg=180.0), -40, t, 1100.0 + t)
            for aid, xyz in m.anchors.items():
                dist = math.dist(pos, xyz)
                # Inject a massive 3.5 m multipath spike on anchor 0 at step 8.
                if step == 8 and aid == 0:
                    dist += 3.5
                f.ingest_range((v.tag, aid, dist, step + 1), t)
            self.assertTrue(f.locate(v.number, t))
            if step == 8:
                # Spike must be rejected without pulling pose off track.
                self.assertGreaterEqual(f.runtime[v.number].fusion.outliers_rejected, 1)
                self.assertAlmostEqual(f.runtime[v.number].pose.x, pos[0], delta=0.2)
                self.assertAlmostEqual(f.runtime[v.number].pose.y, pos[1], delta=0.2)

        # Partial anchor dropout: after anchors 2 and 3 expire (>1.2s), anchors 0 and 1 keep EKF alive briefly.
        t_drop = 102.4
        pos_drop = (3.0, 4.0, 1.2)
        f.ingest_radio(v.mac, telemetry_frame(v.mac, alt_m=pos_drop[2]), -40, t_drop, 1100.0 + t_drop)
        for aid in (0, 1):
            f.ingest_range((v.tag, aid, math.dist(pos_drop, m.anchors[aid]), 99), t_drop)
        self.assertTrue(f.locate(v.number, t_drop))
        self.assertIn('维持', f.runtime[v.number].pose.mode)
        self.assertAlmostEqual(f.runtime[v.number].pose.x, pos_drop[0], delta=0.35)
        self.assertAlmostEqual(f.runtime[v.number].pose.y, pos_drop[1], delta=0.35)

    def test_gyro_z_does_not_push_the_heading(self):
        """In flapping flight the onboard gyro z reads +30..40 deg/s while the butterfly flies straight (wing
        vibration): steering by it invents a turn. Only the UWB displacement may turn the course estimate."""
        m = demo_mission()
        f = Fleet(m)
        v = m.vehicles[0]
        r = f.runtime[v.number]
        r.course = r.fusion.update_course(0.0, 100.0)
        r.course_stamp = 100.0
        f.ingest_radio(v.mac, raw_imu_frame(v.mac, seq=1, gyro_dps=(0.0, 0.0, 90.0), mount_deg=180.0), -40, 100.0, 1100.0)
        f.ingest_radio(v.mac, raw_imu_frame(v.mac, seq=2, gyro_dps=(0.0, 0.0, 90.0), mount_deg=180.0), -40, 100.2, 1100.2)
        self.assertEqual(math.degrees(r.course), 0.0)


if __name__ == '__main__':
    unittest.main()
