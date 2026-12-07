import json
import math
import socket
import tempfile
import time
import unittest
from pathlib import Path

from flight import Fleet, Pose
from model import Mission, Vehicle, Waypoint, demo_mission, load_mission, load_startup_mission, save_mission
from protocol import raw_imu_frame
from external import POSITION_PORT, accept_position, field_position, fit_calibration, to_field
from station_service import StationService


class ExternalModelTests(unittest.TestCase):
    def test_defaults_keep_onboard_behaviour_and_old_files_load(self):
        m = Mission()
        self.assertEqual((m.position_source, m.external_vendor, m.external_ttl, m.external_agree, m.external_calib),
                         ('onboard', 'Vicon', .5, 1., {}))
        self.assertEqual(Vehicle(1, 1, '02:42:00:00:00:01', 'a').external_name, '')
        self.assertFalse(Vehicle(1, 1, '02:42:00:00:00:01', 'a').loop)      # desktop routes end at the landing point
        self.assertFalse(m.external_position)
        self.assertEqual((m.pose_ttl, m.pose_table_ttl),
                         (min(m.range_ttl, m.height_ttl), max(m.range_ttl, m.height_ttl)))
        old = demo_mission().to_dict()
        for key in ('position_source', 'external_vendor', 'external_ttl', 'external_agree', 'external_calib'):
            old.pop(key)
        for v in old['vehicles']:
            v.pop('external_name')
        loaded = Mission.from_dict(old).validate()                      # a file written before this feature
        self.assertEqual((loaded.position_source, loaded.vehicles[0].external_name), ('onboard', ''))

    def test_external_settings_round_trip(self):
        m = demo_mission()
        m.position_source, m.external_vendor, m.external_ttl, m.external_agree = 'external', 'Nokov', .3, 0.
        m.external_calib = {'p00': [0, 0, 0], 'px': [4000, 0, 0], 'py': [0, 6000, 0], 'dx': 4., 'dy': 6., 'zero': .07}
        m.vehicles[0].external_name = '0001'
        self.assertTrue(m.external_position)
        self.assertEqual((m.pose_ttl, m.pose_table_ttl), (.3, .3))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'mission.json'
            save_mission(path, m)
            back = load_mission(path)
        self.assertEqual(back.external_calib, m.external_calib)
        self.assertEqual((back.external_vendor, back.vehicles[0].external_name), ('Nokov', '0001'))

    def test_an_unreadable_mission_file_is_copied_aside_and_reported(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'mission.local.json'
            path.write_text('{"version": 1, "width": "oops"}', encoding='utf-8')
            mission, problem = load_startup_mission(path)
            self.assertEqual(mission.vehicles, [])
            self.assertIn('读取失败', problem)
            backups = list(Path(d).glob('mission.local.读取失败-*.json'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding='utf-8'), path.read_text(encoding='utf-8'))   # the original is untouched
            fresh, problem = load_startup_mission(Path(d) / 'never-saved.json')
            self.assertEqual((fresh.vehicles, problem), ([], ''))
            self.assertEqual((fresh.width, fresh.depth, fresh.ceiling, fresh.flat_height), (4.2, 7.2, 6.0, 1.6))

    def test_invalid_external_settings_are_rejected(self):
        for attr, bad, words in (('position_source', 'gps', '定位来源'), ('external_ttl', 0., '有效期'), ('external_ttl', 6., '有效期'),
                                 ('external_agree', -1., '核对'), ('external_agree', 11., '核对'),
                                 ('external_vendor', ' ', '名称'), ('external_vendor', 'x' * 41, '名称')):
            m = demo_mission()
            setattr(m, attr, bad)
            with self.assertRaisesRegex(ValueError, words):
                m.validate()
        good = {'p00': [0, 0, 0], 'px': [4000, 0, 0], 'py': [0, 6000, 0], 'dx': 4., 'dy': 6.}
        for broken in ({'p00': [0, 0], **{k: good[k] for k in ('px', 'py', 'dx', 'dy')}}, {**good, 'dx': 0.},
                       {**good, 'zero': 'abc'}, [1, 2, 3]):
            m = demo_mission()
            m.external_calib = broken
            with self.assertRaisesRegex(ValueError, '标定'):
                m.validate()
        m = demo_mission()
        m.vehicles[0].external_name = m.vehicles[1].external_name = 'a'
        with self.assertRaisesRegex(ValueError, '刚体名'):
            m.validate()
        m = demo_mission()
        m.vehicles[0].external_name = 'x' * 41
        with self.assertRaisesRegex(ValueError, '刚体名'):
            m.validate()


class CalibrationTests(unittest.TestCase):
    """Field +X runs along raw (0.6, 0.8, 0), field +Y along raw (-0.8, 0.6, 0); raw +Z is up, 1000 mm per metre."""
    CAL = {'p00': [1000., 2000., 100.], 'px': [3400., 5200., 100.], 'py': [-3800., 5600., 100.], 'dx': 4., 'dy': 6.}

    def test_three_points_recover_field_metres_under_rotation(self):
        fit = fit_calibration(self.CAL)
        self.assertLess(fit['angle_error_deg'], 1e-6)
        self.assertLess(fit['scale_error'], 1e-9)
        for got, want in zip(to_field(self.CAL, (1000., 2000., 100.)), (0., 0., 0.)):
            self.assertAlmostEqual(got, want)
        raw = (1000. + 2000 * .6 - 3000 * .8, 2000. + 2000 * .8 + 3000 * .6, 1600.)      # field (2, 3, 1.5) m
        for got, want in zip(to_field(self.CAL, raw), (2., 3., 1.5)):
            self.assertAlmostEqual(got, want)

    def test_ground_zero_shifts_height_only(self):
        for got, want in zip(to_field({**self.CAL, 'zero': .07}, (1000., 2000., 170.)), (0., 0., 0.)):
            self.assertAlmostEqual(got, want)

    def test_bad_corner_readings_are_refused_with_a_reason(self):
        with self.assertRaisesRegex(ValueError, '90°'):
            fit_calibration({**self.CAL, 'py': [-5000., 2000., 100.]})       # corners 36.9° apart
        with self.assertRaisesRegex(ValueError, '比例'):
            fit_calibration({**self.CAL, 'dx': 5.})                          # 20% off 1000 mm/m
        with self.assertRaisesRegex(ValueError, '比例'):
            fit_calibration({**self.CAL, 'dy': 5.5})                         # the two axes disagree
        with self.assertRaisesRegex(ValueError, '直线'):
            fit_calibration({**self.CAL, 'py': [1600., 2800., 100.]})       # on the p00-px line
        with self.assertRaisesRegex(ValueError, '距离'):
            fit_calibration({**self.CAL, 'dx': 0.})


class PositionPacketTests(unittest.TestCase):
    def packet(self, **over):
        p = dict(type='position', name='0001', frame='room', unit='m', x=1., y=2., z=.5, timestamp=1000., valid=True, frame_id=7)
        p.update(over)
        return p

    def test_a_valid_room_packet_is_accepted(self):
        name, raw, stamp, valid, frame, info = accept_position(self.packet(), demo_mission(), 1000.2, False)
        self.assertEqual((name, raw, stamp, valid, frame, info),
                         ('0001', (1., 2., .5), 1000., True, 'room', {'frame_id': 7, 'quality': None, 'axis': None}))
        self.assertEqual(field_position(demo_mission(), 'room', raw), (1., 2., .5))

    def test_bad_packets_are_rejected_with_a_reason(self):
        for key, bad, words in (('type', 'height', '类型'), ('name', '', '刚体名'), ('frame', 'utm', '坐标系'), ('demo', True, '仿真'),
                                ('timestamp', float('nan'), '时间戳'), ('timestamp', 999., '过期'), ('timestamp', 1001., '过期'),
                                ('x', float('nan'), '坐标'), ('valid', 'yes', '坐标')):
            with self.assertRaisesRegex(ValueError, words):
                accept_position(self.packet(**{key: bad}), demo_mission(), 1000.2, False)

    def test_an_invalid_flag_needs_no_coordinates(self):
        name, raw, stamp, valid, frame, info = accept_position(self.packet(valid=False, x=None, y=None, z=None),
                                                               demo_mission(), 1000.2, False)
        self.assertEqual((raw, valid), (None, False))

    def test_vicon_frame_needs_calibration_and_respects_bounds(self):
        m = demo_mission()
        name, raw, stamp, valid, frame, info = accept_position(self.packet(frame='vicon', unit='mm', x=0., y=0., z=0.),
                                                               m, 1000.2, False)
        with self.assertRaisesRegex(ValueError, '标定'):
            field_position(m, frame, raw)
        m.external_calib = {'p00': [0, 0, 0], 'px': [10000, 0, 0], 'py': [0, 8000, 0], 'dx': 10., 'dy': 8.}
        self.assertEqual(field_position(m, 'vicon', (1000, 2000, 500)), (1., 2., .5))
        with self.assertRaisesRegex(ValueError, '场地'):
            field_position(m, 'vicon', (-400, 0, 0))
        self.assertEqual(field_position(m, 'vicon', (-200, 0, 0)), (-.2, 0., 0.))          # a small excursion outside is tolerated
        with self.assertRaisesRegex(ValueError, '高度'):
            field_position(m, 'vicon', (0, 0, -300))


def external_fleet(**settings):
    m = demo_mission()
    m.position_source, m.external_vendor = 'external', 'Vicon'
    for v in m.vehicles:
        v.external_name = f'rb{v.number}'
    for key, value in settings.items():
        setattr(m, key, value)
    return Fleet(m, demo=True)


def sample(number, x, y, z, stamp, **over):
    """One external sample in field metres for butterfly `number`; `stamp` is the packet's Unix time."""
    p = dict(type='position', name=f'rb{number}', frame='room', unit='m', x=x, y=y, z=z, timestamp=stamp, valid=True, demo=True)
    p.update(over)
    return p


class ExternalFleetTests(unittest.TestCase):
    def test_external_position_locates_without_uwb_or_barometer(self):
        f = external_fleet()
        self.assertFalse(f.locate(1, 100.))
        self.assertEqual(f.runtime[1].reason, '等待外部定位数据')
        f.ingest_position(sample(1, 2., 3., .8, 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.))
        p = f.runtime[1].pose
        self.assertEqual((p.x, p.y, p.z, p.stamp, p.mode, p.rms), (2., 3., .8, 100., 'Vicon 外部定位', 0.))
        f.ingest_position(sample(1, 2.1, 3., .8, 1000.1), 100.1, 1000.1)
        self.assertTrue(f.locate(1, 100.1))
        self.assertAlmostEqual(f.runtime[1].pose.vx, 1.)               # velocity is the difference between samples
        self.assertFalse(f.locate(2, 100.1))                            # the other butterflies have no data yet
        f.mission.vehicles[2].external_name = ''
        self.assertFalse(f.locate(3, 100.1))
        self.assertEqual(f.runtime[3].reason, '未填写动捕刚体名')

    def test_stale_invalid_and_out_of_bounds_samples_fail_the_fix(self):
        f = external_fleet(external_ttl=.4)
        f.ingest_position(sample(1, 2., 3., 0., 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.3))                             # 0.3 s after arrival, inside external_ttl = 0.4 s
        self.assertFalse(f.locate(1, 100.6))
        self.assertEqual(f.runtime[1].reason, '外部定位数据过期')
        f.ingest_position(sample(1, None, None, None, 1001., valid=False), 101., 1001.)
        self.assertFalse(f.locate(1, 101.))
        self.assertEqual(f.runtime[1].reason, '动捕报告位置无效')
        f.ingest_position(sample(1, 9., 9., 0., 1002.), 102., 1002.)   # the demo field is 10 x 8 m
        self.assertFalse(f.locate(1, 102.))
        self.assertIn('场地范围', f.runtime[1].reason)
        f.ingest_position(sample(1, 2., 3., 0., 1003., frame='vicon', unit='mm'), 103., 1003.)   # no calibration yet
        self.assertFalse(f.locate(1, 103.))
        self.assertEqual(f.runtime[1].reason, '尚未完成三点标定')

    def test_packets_from_other_modes_replays_and_unknown_names_are_ignored(self):
        f = external_fleet()
        f.ingest_position(sample(1, 2., 3., 0., 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.))
        self.assertFalse(f.ingest_position(sample(1, 5., 5., 0., 1000.5, demo=False), 100.5, 1000.5))   # a real-mode packet in a demo
        self.assertFalse(f.ingest_position(sample(1, 5., 5., 0., 1000.), 100.4, 1000.4))                 # replay of the last packet
        self.assertFalse(f.ingest_position(sample(1, 5., 5., 0., 1002.), 100.6, 1000.6))                 # from the future
        self.assertFalse(f.ingest_position(sample(7, 5., 5., 0., 1000.7), 100.7, 1000.7))                # nobody's rigid body
        f.locate(1, 100.8)
        self.assertEqual(f.runtime[1].pose.x, 2.)
        self.assertEqual(sorted(f.external_seen), ['rb1', 'rb7'])        # unknown names stay visible for calibration

    def test_one_frame_jump_is_discarded_and_the_next_good_sample_is_used(self):
        f = external_fleet(external_ttl=.4)
        f.ingest_position(sample(1, 2., 3., 1., 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.))
        f.ingest_position(sample(1, 3.5, 3., 1., 1000.01), 100.01, 1000.01)          # 150 m/s for one frame
        for now in (100.01, 100.02, 100.03):
            self.assertTrue(f.locate(1, now))
            self.assertEqual((f.runtime[1].pose.x, f.runtime[1].pose.stamp), (2., 100.))
        self.assertEqual(f.runtime[1].external_dropped, 1)                            # counted once, not once per tick
        f.ingest_position(sample(1, 2.01, 3., 1., 1000.04), 100.04, 1000.04)
        self.assertTrue(f.locate(1, 100.04))
        self.assertAlmostEqual(f.runtime[1].pose.x, 2.01)

    def test_a_sustained_jump_expires_and_only_compatible_samples_recover(self):
        f = external_fleet(external_ttl=.4)
        f.ingest_position(sample(1, 2., 3., 1., 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.))
        t, valid = 100., True
        while valid and t < 101.:                                   # the track has swapped to an object 4.5 m away
            t = round(t + .01, 2)
            f.ingest_position(sample(1, 6.5, 3., 1., 1000. + t - 100.), t, 1000. + t - 100.)
            valid = f.locate(1, t)
        # The last good position expires with external_ttl (0.4 s); which of the two frames around 0.4 s tips it over is rounding.
        self.assertTrue(100.40 <= t <= 100.41, t)
        self.assertEqual((f.runtime[1].reason, f.runtime[1].pose.x), ('外部定位数据过期', 2.))
        self.assertIn(f.runtime[1].external_dropped, (40, 41))
        dropped = f.runtime[1].external_dropped
        f.ingest_position(sample(1, 6.5, 3., 1., 1000.42), 100.42, 1000.42)         # still incompatible after the expiry
        self.assertFalse(f.locate(1, 100.42))
        self.assertEqual(f.runtime[1].external_dropped, dropped+1)                   # one more discarded frame
        f.ingest_position(sample(1, 2., 3., 1., 1000.43), 100.43, 1000.43)          # back where it was: accepted at once
        self.assertTrue(f.locate(1, 100.43))
        self.assertIs(f.runtime[1].course_reference, f.runtime[1].pose)              # the course restarts after the gap

    def test_a_small_sustained_shift_is_eventually_accepted(self):
        f = external_fleet()                                         # the known limit: 1.4 m is within 5 m/s x 0.5 s
        f.ingest_position(sample(1, 2., 3., 1., 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.))
        for i in range(1, 41):
            t = round(100. + .01 * i, 3)
            f.ingest_position(sample(1, 3.4, 3., 1., 1000. + .01 * i), t, 1000. + .01 * i)
            self.assertTrue(f.locate(1, t))                           # never a moment without a usable position
        self.assertEqual(f.runtime[1].pose.x, 3.4)
        self.assertGreaterEqual(f.runtime[1].external_dropped, 27)

    def test_the_accepted_sample_is_kept_apart_from_a_rejected_one(self):
        f = external_fleet(external_ttl=.4)
        f.ingest_position(sample(1, 2., 3., 1., 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.))
        f.ingest_position(sample(1, 3.5, 3., 1., 1000.01), 100.01, 1000.01)          # discarded as a jump
        f.locate(1, 100.01)
        self.assertEqual(f.runtime[1].external['raw'], (3.5, 3., 1.))                # what arrived last...
        self.assertEqual(f.runtime[1].external_ok['raw'], (2., 3., 1.))              # ...and what the position is based on
        self.assertTrue(f.external_pose_fresh(1, 100.01))
        f.ingest_position(sample(1, None, None, None, 1000.02, valid=False), 100.02, 1000.02)
        self.assertFalse(f.external_pose_fresh(1, 100.02))                            # a valid:false sample ends the position

    def test_a_sample_received_inside_the_same_tick_is_not_treated_as_stale(self):
        f = external_fleet()
        f.ingest_position(sample(1, 2., 3., 1., 1000.005), 100.005, 1000.005)        # stamped just after the tick took "now"
        self.assertTrue(f.locate(1, 100.))
        self.assertTrue(f.external_pose_fresh(1, 100.))
        f.ingest_position(sample(1, 2., 3., 1., 1000.3), 100.3, 1000.3)
        self.assertFalse(f.locate(1, 100.2))                                          # a genuinely old sample is still old

    def test_external_status_waits_until_every_named_butterfly_has_a_position(self):
        f = external_fleet()
        self.assertEqual(f.external_status(100.), '等待数据')
        f.ingest_position(sample(1, 2., 3., 1., 1000.), 100., 1000.); f.locate(1, 100.)
        self.assertEqual(f.external_status(100.), '等待数据')                          # two more are named and silent
        f.ingest_position(sample(2, 2., 4., 1., 1000.), 100., 1000.); f.locate(2, 100.)
        f.ingest_position(sample(3, 2., 5., 1., 1000.), 100., 1000.); f.locate(3, 100.)
        self.assertEqual(f.external_status(100.), '数据正常')
        self.assertEqual(f.external_status(100.6), '等待数据')
        for v in f.mission.vehicles:
            v.external_name = ''
        self.assertEqual(f.external_status(100.), '未填刚体名')

    def test_a_running_route_exits_with_centred_sticks_when_external_data_stops(self):
        f, r = self.parked_external()
        f.mission.vehicles[0].route = [Waypoint(3., 3., 1.), Waypoint(4., 4., 1.)]
        for i in range(6):                                       # flying along +X at about 0.8 m/s
            f.ingest_position(sample(1, 2. + .08 * i, 3., 1., 1000. + .1 * i), 100. + .1 * i, 1000. + .1 * i)
            f.locate(1, 100. + .1 * i)
        r.running, r.control_active, r.waypoint, r.stick.rx = True, True, 0, 2600
        f.tick(100.5)
        self.assertTrue(r.running)                               # still following the route
        f.tick(101.1)                                            # the stream died at 100.5; external_ttl is 0.5 s
        self.assertFalse(r.running)                              # no grace: hand over at once
        self.assertEqual((r.stick.rx, r.stick.ry, r.state), (2048, 2048, '人工接管'))
        self.assertIn('过期', r.reason)

    def test_course_comes_from_displacement_and_the_gyro_does_not_turn_it(self):
        f = external_fleet()
        v = f.mission.vehicles[0]
        for i in range(3):
            f.ingest_position(sample(1, 2. + .08 * i, 3., 1., 1000. + .1 * i), 100. + .1 * i, 1000. + .1 * i)
            f.locate(1, 100. + .1 * i)
        r = f.runtime[1]
        self.assertAlmostEqual(r.course, 0.)
        self.assertEqual(r.course_stamp, 100.2)
        frame = lambda seq: raw_imu_frame(v.mac, seq=seq, gyro_dps=(0., 0., 90.), mag_uT=(25., 0., -40.), acc_mg=(0, 0, 1000),
                                          alt_rel_m=0., alt_abs_m=45., temp_c=31.5, mount_deg=180.,
                                          armed=False, flying=True, mag_valid=True, baro_valid=True, imu_valid=True)
        f.ingest_radio(v.mac, frame(1), -45, 100.3, 1000.3)
        f.ingest_radio(v.mac, frame(2), -45, 100.35, 1000.35)
        self.assertAlmostEqual(r.course, 0.)                              # the gyro is biased by wing vibration in flight: it never turns the course
        self.assertEqual(r.course_stamp, 100.2)

    def parked_external(self, **settings):
        """A real-mode butterfly in external mode: unlocked on its route start, bound to this gateway."""
        f = external_fleet(**settings)
        f.link_ready = True
        f.mission.vehicles[0].route, f.mission.vehicles[0].calibrated = [Waypoint(3., 3., 1.)], True
        r = f.runtime[1]
        r.bound, r.beacon_stamp = True, 100.
        r.unlocked = r.stick.armed = r.armed_report = True
        r.delivery_stamp = 100.
        return f, r

    def uwb_at(self, f, x, y, cycle):
        for aid, xyz in f.mission.anchors.items():
            f.ingest_range((1, aid, math.dist((x, y, 0.), xyz), cycle), 100.)
        f.runtime[1].height = (0., 100., 0.)

    def test_takeoff_is_refused_when_uwb_disagrees_with_the_external_position(self):
        f, r = self.parked_external()
        f.ingest_position(sample(1, 2., 3., 0., 1000.), 100., 1000.)
        self.uwb_at(f, 2., 3., 1)
        self.assertEqual(f.preflight([1], 100.), [])
        self.uwb_at(f, 5., 3., 2)                                     # UWB puts the butterfly 3 m away from Vicon
        self.assertTrue('相差 3.00 m' in f.preflight([1], 100.)[0])
        with self.assertRaisesRegex(ValueError, '相差'):
            f.launch([1], 100.)
        self.assertFalse(r.launching or r.stick.takeoff)
        f.mission.external_agree = 0.
        self.assertEqual(f.preflight([1], 100.), [])                  # the operator switched the cross-check off
        f.mission.external_agree = 1.
        f.runtime[1].ranges.clear()
        self.assertEqual(f.preflight([1], 100.), [])                  # no UWB at all: external alone may fly

    def test_onboard_mode_is_untouched_by_external_packets(self):
        m = demo_mission()
        m.vehicles[0].external_name = 'rb1'
        f = Fleet(m, demo=True)
        self.assertTrue(f.ingest_position(sample(1, 2., 3., 0., 1000.), 100., 1000.))      # recorded, but never used...
        self.assertFalse(f.locate(1, 100.))
        self.assertEqual(f.runtime[1].reason, '等待至少 3 个基站的新鲜测距（当前 0 个）')
        self.assertIsNone(f.runtime[1].pose)

    def test_external_pose_fresh_says_whether_a_butterfly_has_a_usable_external_position(self):
        f = external_fleet()
        self.assertFalse(f.external_pose_fresh(1, 100.))                         # no data yet
        f.ingest_position(sample(1, 2., 3., 0., 1000.), 100., 1000.)
        f.locate(1, 100.)                                                        # as every tick does
        self.assertTrue(f.external_pose_fresh(1, 100.2))
        self.assertFalse(f.external_pose_fresh(1, 100.7))                        # older than external_ttl
        f.ingest_position(sample(1, 9., 9., 0., 1001.), 101., 1001.)
        self.assertFalse(f.external_pose_fresh(1, 101.))                         # outside the arena
        f.mission.vehicles[0].external_name = ''
        f.ingest_position(sample(1, 2., 3., 0., 1002.), 102., 1002.)
        self.assertFalse(f.external_pose_fresh(1, 102.))                         # no rigid body name

    def test_separation_monitor_uses_the_active_position_ttl(self):
        f = external_fleet(external_ttl=2.)                           # longer than range_ttl (1.2 s)
        f.link_ready = True
        for n in (1, 2):
            r = f.runtime[n]
            r.control_active = r.running = r.bound = True
            r.beacon_stamp = r.delivery_stamp = 101.5
            r.course, r.course_stamp = 0., 101.5
            f.ingest_position(sample(n, 2. + .05 * n, 3., 1., 1000.), 100., 1000.)
        f.tick(101.5)                                                 # positions are 1.5 s old: still valid for Vicon
        self.assertTrue(all('机间距离' in f.runtime[n].reason for n in (1, 2)))


class ExternalLinkTests(unittest.TestCase):
    def wait(self, service, done, timeout=3.):
        """Drive the service tick until `done()` holds, so link events are processed the way the workbench does."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            service.tick(time.monotonic(), time.time())
            if done():
                return
            time.sleep(.01)
        self.fail('timed out')

    def test_udp_positions_reach_the_fleet_through_the_service(self):
        m = demo_mission()
        m.vehicles[0].external_name = '0001'
        s = StationService(mission=m, save_path=None)
        self.assertEqual(POSITION_PORT, 19104)
        self.assertIsNone(s.position_link)
        s.position_start(port=0)
        link = s.position_link
        s.position_start(port=0)
        self.assertIs(s.position_link, link)                        # starting twice is harmless
        self.wait(s, lambda: any('已监听' in e['text'] and e['source'] == '外部定位' for e in s.logs))
        self.assertTrue(1024 < link.port < 65536)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(json.dumps(dict(type='position', name='0001', frame='room', unit='m', x=2., y=3., z=.5,
                                        timestamp=time.time(), valid=True)).encode(), ('127.0.0.1', link.port))
            sock.sendto(b'not json', ('127.0.0.1', link.port))      # junk is dropped
            sock.sendto(b'x' * 9000, ('127.0.0.1', link.port))      # larger than the read buffer
        self.wait(s, lambda: s.fleet.runtime[1].external is not None)
        self.assertEqual(s.fleet.runtime[1].external['field'], (2., 3., .5))
        self.assertTrue(link.is_alive())
        s.close()
        self.assertFalse(link.is_alive())

    def test_a_malformed_datagram_does_not_kill_the_listener(self):
        m = demo_mission()
        m.vehicles[0].external_name = '0001'
        s = StationService(mission=m, save_path=None)
        s.position_start(port=0)
        link = s.position_link
        self.wait(s, lambda: any('已监听' in e['text'] for e in s.logs))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(b'[' * 8192, ('127.0.0.1', link.port))          # deeper nesting than json.loads can take
            sock.sendto(json.dumps(dict(type='position', name='0001', frame='room', unit='m', x=2., y=3., z=.5,
                                        timestamp=time.time(), valid=True)).encode(), ('127.0.0.1', link.port))
        self.wait(s, lambda: s.fleet.runtime[1].external is not None)
        self.assertEqual(s.fleet.runtime[1].external['field'], (2., 3., .5))
        self.assertTrue(link.is_alive())                              # the listener survived and is still reading
        s.close()
        self.assertFalse(link.is_alive())

    def test_a_busy_port_is_reported_and_the_console_carries_on(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
            blocker.bind(('127.0.0.1', 0))
            s = StationService(save_path=None)
            s.position_start(port=blocker.getsockname()[1])
            self.wait(s, lambda: s.position_link is None)
        self.assertTrue(any(e['level'] == 'error' and e['source'] == '外部定位' for e in s.logs))
        s.tick(time.monotonic(), time.time())


if __name__ == '__main__':
    unittest.main()
