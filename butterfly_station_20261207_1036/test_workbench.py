import json
import math
from pathlib import Path
import queue
import tempfile
import time
import unittest

from devices import Inventory,configuration_commands,parse_at,DeviceLink
from model import Mission,Waypoint,load_mission
from protocol import (BROADCAST, STICK_CENTER, STICK_DEADZONE, Stick, UWB_RANGE_INVALID, parse_control,
                      raw_imu_frame, status_frame, telemetry_frame)
from station_service import StationService
from uwb import UwbMonitor

GW='80:65:99:C8:7E:0C'
MAC='7C:4F:AD:D8:31:30'


class UwbTests(unittest.TestCase):
    def test_raw_duplicates_do_not_refresh_distance_but_remain_exportable(self):
        monitor=UwbMonitor()
        raw=b'+RANGE:TAG=2,ANCHOR=0,M=3.125,CYCLE=90\r\n'
        monitor.receive(raw,'网关转发',MAC,100.,1100.,-57)
        monitor.receive(raw,'网关转发',MAC,102.,1102.,-58)
        self.assertEqual(len(monitor.records),2)
        self.assertEqual(monitor.records[-1]['kind'],'重复测距')
        self.assertEqual(monitor.filtered(latest=True)[0]['stamp'],100.)
        self.assertEqual(monitor.records[0]['hex'],raw.hex())
        self.assertEqual(monitor.records[0]['metres'],3.125)

    def test_unknown_binary_malformed_ranges_and_filters_are_preserved(self):
        monitor=UwbMonitor()
        monitor.receive(b'\x00\xff','网关转发',MAC,1.,101.,-70)
        monitor.receive('+RANGE:TAG=1,ANCHOR=0,M=nan,CYCLE=1','USB 直连','COM9',2.,102.)
        monitor.receive('+RANGE:TAG=1,ANCHOR=0,M=1.234,CYCLE=1','USB 直连','COM9',3.,103.)
        self.assertEqual([r['kind'] for r in monitor.records],['未识别载荷','格式错误','测距'])
        self.assertEqual(len(monitor.filtered(tag=1,anchor=0)),1)
        self.assertEqual(len(monitor.filtered(source='网关转发')),1)
        self.assertEqual(len(monitor.latest),1)

    def test_buffers_are_bounded_and_sources_have_independent_latest_rows(self):
        monitor=UwbMonitor(capacity=2)
        for source in ('网关转发','USB 直连','仿真'):
            monitor.receive('+RANGE:TAG=1,ANCHOR=0,M=1.234,CYCLE=1',source,'test',1.,101.)
        self.assertEqual(len(monitor.records),2);self.assertEqual(len(monitor.latest),2)
        self.assertEqual(len(monitor.filtered(source='USB 直连',latest=True)),1)

    def test_service_collects_gateway_and_usb_without_control_output(self):
        s=StationService()
        s.receive(dict(kind='radio',mac=MAC,rssi=-60,data=b'+RANGE:TAG=2,ANCHOR=0,M=2.450,CYCLE=9\r\n'),100.,1100.)
        s.receive(dict(kind='radio',mac=MAC,rssi=-60,data=status_frame(MAC,GW,'test')),100.,1100.)
        s.events.put(dict(kind='device_line',port='COM9',stamp=100.,text='+RANGE:TAG=2,ANCHOR=1,M=3.200,CYCLE=9'))
        s.tick(now=100.,wall=1100.)
        self.assertEqual(len(s.uwb.records),2)
        self.assertEqual([r['source'] for r in s.uwb.records],['网关转发','USB 直连'])
        self.assertEqual(s.fleet.output_frames(),{})
        self.assertEqual(s.inventory.anchors[1].ranges[2][0],3.2)

    def test_demo_monitor_is_labeled_and_never_leaks_into_real_session(self):
        s=StationService();s.connect(demo=True)
        s.tick(now=time.monotonic()+.1)
        self.assertTrue(s.uwb.records)
        self.assertEqual({r['source'] for r in s.uwb.records},{'仿真'})
        s.disconnect();self.assertFalse(s.uwb.records)


class InventoryTests(unittest.TestCase):
    def test_unregistered_and_foreign_bound_butterflies_stay_visible(self):
        i=Inventory();data=status_frame(MAC,'AA:BB:CC:DD:EE:00','测试蝴蝶')
        self.assertEqual(i.radio(MAC,data,-48,100.),'butterfly')
        self.assertEqual(i.butterflies[MAC].pairing(GW),'绑定其他遥控器')
        self.assertEqual(i.butterflies[MAC].packets,1)

    def test_no_range_is_unknown_not_hardware_failure(self):
        s=StationService();s.tick()
        self.assertFalse(s.inventory.anchors)
        from devices import AnchorEvidence
        self.assertEqual(AnchorEvidence(0).health(100,1),'尚无测距证据')

    def test_duplicate_ranges_do_not_keep_anchor_fresh(self):
        i=Inventory();i.range((1,0,2.,5),100.);i.range((1,0,2.,5),101.)
        self.assertEqual(i.anchors[0].stamp,100.)
        self.assertEqual(i.anchors[0].packets,1)
        self.assertEqual(i.anchors[0].health(102,1),'测距已过期')

    def test_gateway_uart_rx_does_not_overwrite_radio_rx_count(self):
        i=Inventory();i.stats('STAT RX=42 DROP=3 QUEUED=0 TX=IO18 RX=IO8')
        self.assertEqual(i.gateway_stats['RX'],42)

    def test_old_armed_firmware_blocks_discovery(self):
        i=Inventory();payload=bytearray(status_frame(MAC,GW,'old',armed=True));payload[33]=0
        i.radio(MAC,bytes(payload),-40,100.)
        self.assertFalse(i.discovery_allowed(GW,101.))

    def test_spoofed_payload_mac_is_not_a_butterfly(self):
        i=Inventory();i.radio('AA:BB:CC:DD:EE:02',status_frame(MAC,GW,'fake'),-40,100.)
        self.assertFalse(i.butterflies)

    def test_inventory_merges_three_streams_tracks_rates_and_seq_loss(self):
        i=Inventory()
        self.assertEqual(i.radio(MAC,telemetry_frame(MAC,roll_deg=2.0,alt_m=0.5,battery=825),-45,100.0),'telemetry')
        self.assertEqual(i.butterflies[MAC].pairing(GW),'待状态信标')
        self.assertEqual(i.radio(MAC,status_frame(MAC,GW,'一号',battery=825),-44,100.1),'butterfly')
        self.assertEqual(i.butterflies[MAC].pairing(GW),'已配对本网关')
        # Raw IMU seq wrap-around 254 -> 255 -> 2 drops seq 0 and 1 (2 packets).
        self.assertEqual(i.radio(MAC,raw_imu_frame(MAC,seq=254,mag_valid=False,baro_valid=True),-43,100.10),'raw_imu')
        self.assertEqual(i.radio(MAC,raw_imu_frame(MAC,seq=255,mag_valid=False,baro_valid=True),-43,100.15),'raw_imu')
        self.assertEqual(i.radio(MAC,raw_imu_frame(MAC,seq=2,mag_valid=True,baro_valid=True),-43,100.30),'raw_imu')
        bf=i.butterflies[MAC]
        self.assertEqual(bf.status_packets,1)
        self.assertEqual(bf.telemetry_packets,1)
        self.assertEqual(bf.raw_imu_packets,3)
        self.assertEqual(bf.raw_imu_dropped,2)
        self.assertTrue(bf.has_mag and bf.has_baro)
        self.assertGreater(bf.rate_hz('raw_imu',100.30),0.0)

    def test_telemetry_and_raw_do_not_flood_uwb_while_embedded_uwb_records(self):
        s=StationService()
        s.receive(dict(kind='radio',mac=MAC,rssi=-40,data=telemetry_frame(MAC,alt_m=0.2)),100.0,1100.0)
        s.receive(dict(kind='radio',mac=MAC,rssi=-40,data=raw_imu_frame(MAC,seq=1)),100.05,1100.05)
        self.assertEqual(len(s.uwb.records),0)
        with_uwb=telemetry_frame(MAC,range_cm=(250,310,UWB_RANGE_INVALID,UWB_RANGE_INVALID),uwb_seq=5,uwb_tag=2)
        s.receive(dict(kind='radio',mac=MAC,rssi=-40,data=with_uwb),100.1,1100.1)
        s.receive(dict(kind='radio',mac=MAC,rssi=-40,data=with_uwb),100.2,1100.2)
        self.assertEqual([r['kind'] for r in s.uwb.records],['测距','测距','重复测距','重复测距'])
        self.assertEqual(s.inventory.anchors[0].ranges[2][0],2.5)


class ServiceTests(unittest.TestCase):
    def test_real_start_has_no_fake_registered_devices(self):
        s=StationService();self.assertEqual(s.mission.vehicles,[])
        self.assertEqual(s.fleet.output_frames(),{})
        self.assertFalse(s.connected)

    def test_register_from_discovery_and_persist_without_arming(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as d:
            path=Path(d)/'mission.json';s=StationService(save_path=path)
            s.receive(dict(kind='hello',mac=GW,channel=1),100.,1100.)
            s.receive(dict(kind='radio',mac=MAC,rssi=-40,data=status_frame(MAC,GW,'一号')),100.,1100.)
            n=s.register(MAC,1,'一号')
            self.assertEqual(n,1);self.assertTrue(path.exists())
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['vehicles'][0]['tag'],1)
            self.assertEqual(s.fleet.output_frames(),{})
            self.assertTrue(s.fleet.runtime[1].bound)

    def test_duplicate_tag_registration_is_atomic(self):
        s=StationService();s.register(MAC,1)
        with self.assertRaises(ValueError):s.register('AA:BB:CC:DD:EE:02',1)
        self.assertEqual(len(s.mission.vehicles),1)

    def test_discovery_requires_gateway_and_does_not_arm(self):
        s=StationService()
        with self.assertRaises(ValueError):s.discover()
        s.connected=s.fleet.link_ready=True;s.gateway_mac=GW
        s.discover();self.assertGreater(s.discovery_until,time.monotonic())
        self.assertFalse(s.owned_armed())

    def test_demo_data_does_not_replace_saved_real_mapping(self):
        s=StationService();s.register(MAC,7,'真实设备')
        s.connect(demo=True);s.tick()
        self.assertEqual(s.mode,'仿真');self.assertEqual(len(s.mission.vehicles),3)
        s.disconnect();self.assertEqual(s.mission.vehicles[0].tag,7)
        self.assertFalse(s.inventory.butterflies)
        self.assertEqual(s.mode,'实机')

    @staticmethod
    def advance(s,seconds,now):
        """Step the simulator on a controlled clock; arm()/launch() take that same clock."""
        for _ in range(int(seconds/.03)):
            s.tick(now=now,wall=1000+now);now+=.03
        return now

    def test_takeoff_only_reaches_butterflies_unlocked_one_by_one(self):
        s=StationService();s.connect(demo=True);now=time.monotonic();now=self.advance(s,.5,now)
        with self.assertRaisesRegex(ValueError,'解锁'):s.launch(now=now)      # 没有解锁：拒绝起飞
        s.arm(2,now=now)                                                       # 只解锁 2 号
        self.assertEqual(s.launch(now=now),[2])
        rt=s.fleet.runtime;takeoff_seen=set();frames=set()
        for _ in range(500):
            now=self.advance(s,.03,now)
            frames|=set(s.fleet.output_frames())
            takeoff_seen|={n for n in (1,2,3) if rt[n].stick.takeoff}
            if rt[2].state=='已降落':break
        self.assertEqual(takeoff_seen,{2})                                     # 起飞位只出现在 2 号的帧里
        self.assertEqual(frames,{s.mission.vehicles[1].mac})                   # 未解锁的蝴蝶收不到任何控制帧
        self.assertFalse(rt[1].stick.armed or rt[3].stick.armed or rt[1].control_active or rt[3].control_active)
        self.assertEqual(rt[2].state,'已降落')
        self.assertFalse(rt[2].stick.armed or rt[2].unlocked or rt[2].running or rt[2].landing)

    def test_launch_targets_says_why_nothing_can_take_off(self):
        s=StationService();s.connect(demo=True);now=time.monotonic();now=self.advance(s,.5,now)
        with self.assertRaisesRegex(ValueError,'解锁'):s.launch_targets(now=now)   # 没有解锁：同 launch()
        s.discovery_until=now+30
        with self.assertRaisesRegex(ValueError,'发现窗口'):s.launch_targets(now=now)
        s.discovery_until=0;s.arm(2,now=now)
        self.assertEqual(s.launch_targets(now=now),[2])                          # only what launch() would send
        self.assertFalse(any(r.launching or r.stick.takeoff for r in s.fleet.runtime.values()))
        s.fleet.link_ready=False
        with self.assertRaisesRegex(ValueError,'网关未就绪'):s.launch_targets(now=now)

    def test_launch_is_all_or_nothing_when_one_unlocked_butterfly_is_not_ready(self):
        s=StationService();s.connect(demo=True);now=time.monotonic();now=self.advance(s,.5,now)
        s.arm(1,now=now);s.arm(2,now=now)
        s.mission.vehicles[0].route.clear()
        with self.assertRaisesRegex(ValueError,'航线'):s.launch(now=now)
        self.assertFalse(any(r.launching or r.stick.takeoff for r in s.fleet.runtime.values()))

    def test_light_follows_the_turn_command_for_manual_and_auto(self):
        s=StationService();s.connect(demo=True);now=time.monotonic();now=self.advance(s,.5,now)
        r=s.fleet.runtime[2]
        r.stick.rx=STICK_CENTER+800
        now=self.advance(s,.03,now)
        self.assertTrue(r.stick.light)                      # manual right turn -> lamp on
        r.stick.rx=STICK_CENTER
        now=self.advance(s,.03,now)
        self.assertFalse(r.stick.light)                     # stick centred -> lamp off
        s.arm(1,now=now);s.launch(now=now);a=s.fleet.runtime[1]
        while not a.running:now=self.advance(s,.03,now)
        self.assertEqual(a.stick.light,abs(a.stick.rx-STICK_CENTER)>STICK_DEADZONE)
        s.pause_routes([1]);now=self.advance(s,.03,now)
        self.assertFalse(a.stick.light)                     # route released, rx centred -> lamp off

    def test_pause_only_cancels_the_selected_launch(self):
        s=StationService();s.connect(demo=True);now=time.monotonic();now=self.advance(s,.5,now)
        s.arm(1,now=now);s.arm(2,now=now);s.launch(now=now);rt=s.fleet.runtime
        s.pause_routes([1])
        self.assertFalse(rt[1].launching);self.assertTrue(rt[2].launching)
        now=self.advance(s,1.5,now)
        self.assertFalse(rt[1].running or rt[1].stick.takeoff);self.assertTrue(rt[2].running)

    def test_unlock_is_refused_in_flight_and_stop_clears_it(self):
        s=StationService();s.connect(demo=True);now=time.monotonic();now=self.advance(s,.5,now)
        s.arm(1,now=now);s.launch(now=now)
        with self.assertRaisesRegex(ValueError,'飞行中'):s.arm(1,False,now=now)
        s.stop_one(1);r=s.fleet.runtime[1]
        self.assertFalse(r.unlocked or r.stick.armed or r.launching or r.stick.takeoff)
        self.assertEqual(r.state,'已停止')
        with self.assertRaisesRegex(ValueError,'解锁'):s.launch(now=now)       # 上锁后不再是起飞对象

    def test_demo_blocks_physical_usb_operations(self):
        s=StationService();s.connect(demo=True)
        for operation in (lambda:s.usb_connect('FAKE'),s.usb_query,lambda:s.usb_apply({}),lambda:s.usb_run(True)):
            with self.assertRaises(ValueError):operation()
        self.assertIsNone(s.device)

    def test_successful_usb_requery_replaces_error_and_increments_snapshot(self):
        class Fake:
            def submit(self,commands):return True
        s=StationService();s.device=Fake();s.device_error='old timeout'
        s.usb_query();self.assertEqual(s.device_error,'');self.assertTrue(s.device_busy)
        old=s.device_snapshot_revision
        s.events.put(dict(kind='device_line',port='FAKE',stamp=time.monotonic(),text='+CONFIG:ROLE=ANCHOR,ADDR=0,ANCHORS=4'))
        s.tick();self.assertGreater(s.device_snapshot_revision,old)

    def test_unicast_pair_target_and_stunt_command(self):
        class FakeSerial:
            def __init__(self): self.sent=[]
            def one_shot(self,mac,data): self.sent.append((mac,data)); return True
        s=StationService();s.connected=s.fleet.link_ready=True;s.gateway_mac=s.fleet.gateway_mac=GW;s.serial=FakeSerial()
        s.pair_target(MAC)
        self.assertEqual(len(s.serial.sent),1)
        dst,payload=s.serial.sent[0]
        self.assertEqual(dst,MAC)
        self.assertTrue(parse_control(payload)['pairing'])
        with self.assertRaises(ValueError): s.pair_target(BROADCAST)
        # Armed butterfly cannot be paired.
        now=time.monotonic()
        s.receive(dict(kind='radio',mac=MAC,rssi=-40,data=status_frame(MAC,GW,'一号',armed=True)),now,time.time())
        with self.assertRaises(ValueError): s.pair_target(MAC)
        # Register and test stunt toggle requires armed.
        s.receive(dict(kind='radio',mac=MAC,rssi=-40,data=status_frame(MAC,GW,'一号',armed=False)),now,time.time())
        n=s.register(MAC,1,'一号')
        with self.assertRaises(ValueError): s.manual(n,'stunt')
        s.manual(n,'arm');s.manual(n,'stunt')
        self.assertTrue(s.fleet.runtime[n].stick.stunt)
        s.serial=None

    def test_continuous_stick_requires_arm_clamps_and_auto_centers(self):
        s=StationService();s.connect(demo=True)
        s.tick()
        # Cannot push joystick before arming.
        with self.assertRaises(ValueError):
            s.set_stick(1,3200,2048)
        s.manual(1,'arm')
        s.set_stick(1,5000,-100,duration=0.3)
        r=s.fleet.runtime[1]
        self.assertEqual((r.stick.rx,r.stick.ry),(4095,0))
        self.assertIn(1,s.manual_until)
        # Deadman timeout auto-centers stick if caller stops refreshing.
        s.tick(now=s.manual_until[1]+0.05)
        self.assertEqual((r.stick.rx,r.stick.ry),(2048,2048))
        s.set_stick(1,1200,2800,duration=1.0)
        s.center_stick(1)
        self.assertEqual((r.stick.rx,r.stick.ry),(2048,2048))
        s.disconnect(force=True)

    def test_height_switch_applies_at_once_and_is_saved_with_the_mission(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'mission.json'
            s=StationService(save_path=path);s.persist()
            self.assertTrue(load_mission(path).use_height)         # on until the operator switches it off
            s.set_use_height(False)
            self.assertFalse(s.mission.use_height);self.assertTrue(s.fleet.mission.flat)
            self.assertFalse(load_mission(path).use_height)        # still off after a restart
            self.assertTrue(any('高度' in e['text'] and e['source']=='航线' for e in s.logs))
            s.set_use_height(True)
            self.assertTrue(load_mission(path).use_height)
            s.connect(demo=True);s.set_use_height(False)           # a simulation never writes the operator's task file
            self.assertFalse(s.mission.use_height);self.assertTrue(load_mission(path).use_height)


class DeviceTests(unittest.TestCase):
    def test_usb_diagnostics_parse_spi_and_run_status(self):
        self.assertEqual(parse_at('+ID:0xDECA0130,SPI_OK,MODE=0,HZ=400000')[1]['ok'],True)
        result=parse_at('+STATUS:INIT=1,RUN=1,GOOD=2,FAILED=0,IO_ERRORS=0')
        self.assertEqual(result[1]['RUN'],'1')

    def test_configuration_preserves_spi_and_antenna_calibration(self):
        current={'SWARM':'1','TXPWR':'15','RUN':'1'}
        target=dict(ROLE='ANCHOR',ADDR=2,ANCHORS=4,CH=1,PERIOD_MS=80,TXPWR=18,SWARM=1,TAGS=6,PEER=GW,ESPNOW=1,AUTORUN=1)
        commands=configuration_commands(current,target)
        self.assertIn('AT+SWARM=1',commands);self.assertIn('AT+PERIOD=80',commands)
        self.assertLess(commands.index('AT+ROLE=TAG'),commands.index('AT+ADDR=2'))
        self.assertLess(commands.index('AT+INIT'),commands.index('AT+SAVE'))
        self.assertFalse(any('ANT=' in c or 'SPIHZ=' in c for c in commands))

    def test_legacy_firmware_does_not_receive_unsupported_swarm_commands(self):
        target=dict(ROLE='TAG',ADDR=1,ANCHORS=4,CH=1,PERIOD_MS=500,PEER=GW,ESPNOW=1,AUTORUN=1)
        commands=configuration_commands({},target)
        self.assertFalse(any('SWARM=' in c or 'TAGS=' in c for c in commands))

    def test_usb_failed_transaction_does_not_run_remaining_writes(self):
        class Fake:
            def __init__(self,**kw):self.rx=bytearray();self.sent=[]
            def open(self):pass
            def close(self):pass
            @property
            def in_waiting(self):return len(self.rx)
            def read(self,n):
                result=bytes(self.rx[:n]);del self.rx[:n];return result
            def write(self,data):self.sent.append(data);self.rx.extend(b'ERROR:NOT_BU01\r\n');return len(data)
        f=Fake();events=queue.Queue();worker=DeviceLink('FAKE',events,lambda **kw:f)
        worker.start();time.sleep(.08);worker.closed.set();worker.join(1.)
        self.assertEqual(f.sent,[b'AT+VERSION?\r\n'])
        self.assertFalse(f.dtr)
        self.assertFalse(f.rts)

    def test_v3_firmware_accepts_50ms_period_in_both_modes(self):
        current={'SWARM':'0','TXPWR':'15','RUN':'0'}
        target=dict(ROLE='ANCHOR',ADDR=0,ANCHORS=4,CH=1,PERIOD_MS=50,TXPWR=15,SWARM=0,TAGS=6,PEER=GW,ESPNOW=1,AUTORUN=1)
        commands=configuration_commands(current,target)
        self.assertIn('AT+PERIOD=50',commands)
        self.assertIn('AT+SWARM=0',commands)


class ClockRaceTests(unittest.TestCase):
    """The serial thread stamps a line when it reads it. That can be a fraction of a millisecond after the tick
    took its own time, and the tick still goes on to process that line: it is the newest data, not stale."""
    def feed(self,s,now,wall,x):
        """Four ranges and a barometer height that all put the butterfly at (x, 4.0, 1.0), stamped `now`."""
        for aid,xyz in s.mission.anchors.items():
            dist=math.dist((x,4.,1.),xyz)
            s.events.put(dict(kind='received',stamp=now,wall=wall,event=dict(kind='range',reading=(1,aid,dist,1),text=f'+RANGE:TAG=1,ANCHOR={aid},M={dist:.3f},CYCLE=1')))
        s.events.put(dict(kind='received',stamp=now,wall=wall,event=dict(kind='radio',mac=MAC,rssi=-48,data=telemetry_frame(MAC,alt_m=1.0,armed=True,flying=True))))

    def airborne(self,beacon_at=99.5):
        # 10 x 8 test field: these clock-race cases fly at x = 4.0 m, outside the live-site preset.
        s=StationService(Mission(width=10.,depth=8.,ceiling=3.));s.fleet.link_ready=True;s.gateway_mac=s.fleet.gateway_mac=GW
        s.receive(dict(kind='radio',mac=MAC,rssi=-48,data=status_frame(MAC,GW,'浅蓝')),beacon_at,1000.+beacon_at)
        n=s.register(MAC,1,'浅蓝')
        s.mission.vehicles[n-1].route=[Waypoint(6.,4.,1.),Waypoint(6.,4.,.5)]
        r=s.fleet.runtime[n]
        self.feed(s,100.,1100.,3.8);s.tick(now=100.,wall=1100.)        # a first fix: the course needs two
        r.control_active=True;r.stick.armed=r.unlocked=r.flying=True
        r.running=r.land_at_end=True;r.waypoint=0
        s.receive(dict(kind='done',text='DONE 1 OK',mac=MAC),100.45,1100.45)
        return s,n,r

    def test_a_frame_stamped_just_after_the_tick_began_is_fresh_in_that_tick(self):
        s,n,r=self.airborne()
        self.feed(s,100.5005,1100.5005,4.0)                            # stamped 0.5 ms after the tick starts
        s.tick(now=100.5,wall=1100.5)
        self.assertTrue(r.running,r.reason)
        self.assertEqual((round(r.pose.x,2),r.reason),(4.0,''))

    def test_a_status_beacon_stamped_just_after_the_tick_began_still_counts_as_online(self):
        s,n,r=self.airborne(beacon_at=95.4)                            # the previous beacon is already 5.1 s old
        s.events.put(dict(kind='received',stamp=100.5005,wall=1100.5005,event=dict(kind='radio',mac=MAC,rssi=-48,data=status_frame(MAC,GW,'浅蓝',armed=True,flying=True))))
        self.feed(s,100.5005,1100.5005,4.0)
        s.tick(now=100.5,wall=1100.5)
        self.assertTrue(r.running,r.reason)


class RecorderTests(unittest.TestCase):
    """The on-disk record of one workbench run: event log, gateway lines, what was commanded, what was flown."""
    def lines(self,folder,name):
        return [json.loads(line) for path in sorted(Path(folder).glob('record_*/'+name))
                for line in path.read_text(encoding='utf-8').splitlines()]

    def service(self,folder):
        s=StationService(save_path=None,record_dir=folder);self.addCleanup(s.close)
        return s

    def armed(self,s,now,wall):
        """A registered butterfly bound to this gateway, unlocked, with control heartbeat on."""
        s.fleet.link_ready=True;s.gateway_mac=s.fleet.gateway_mac=GW
        s.receive(dict(kind='radio',mac=MAC,rssi=-48,data=status_frame(MAC,GW,'浅蓝')),now,wall)
        n=s.register(MAC,1,'浅蓝')
        r=s.fleet.runtime[n];r.control_active=True;r.stick.armed=r.unlocked=True
        return n,r

    def test_event_log_is_written_to_a_session_folder(self):
        with tempfile.TemporaryDirectory() as d:
            s=self.service(d)
            s.log('浅蓝：已到达场地边界，请接管','warning','航线')
            rows=self.lines(d,'events.jsonl')
            row=next(r for r in rows if r['text']=='浅蓝：已到达场地边界，请接管')
            self.assertEqual((row['level'],row['source'],row['seq']),('warning','航线',2))
            self.assertGreater(row['time'],1_700_000_000)        # 电脑时间：能和串口记录逐行对齐
            self.assertTrue(list(Path(d).glob('record_20*')))     # 一次运行一个文件夹，按启动时间命名

    def test_gateway_lines_and_commands_are_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            s=self.service(d)
            now,wall=time.monotonic(),time.time()
            n,r=self.armed(s,now,wall)
            r.stick.rx,r.stick.ry=1600,3000
            s.receive(dict(kind='done',text='DONE 7 OK',mac=MAC),now,wall)
            s.receive(dict(kind='ack',text='ACK 8 QUEUED'),now,wall)
            s.tick(now=now,wall=wall)
            rows=self.lines(d,'wire.jsonl')
            self.assertEqual([row['kind'] for row in rows],['radio','done','ctl'])   # ACK 只是回声，不记
            radio=rows[0]
            self.assertEqual((radio['mac'],radio['rssi']),(MAC,-48))
            self.assertEqual(radio['data'],status_frame(MAC,GW,'浅蓝').hex())
            ctl=rows[2]
            self.assertEqual((ctl['number'],ctl['name'],ctl['rx'],ctl['ry'],ctl['armed']),(n,'浅蓝',1600,3000,True))

    def test_commands_are_recorded_every_tick_in_flight_and_sparse_on_the_ground(self):
        with tempfile.TemporaryDirectory() as d:
            s=self.service(d)
            now,wall=time.monotonic(),time.time()
            n,r=self.armed(s,now,wall)
            for _ in range(100):                                  # 3 秒，停在地上、指令没变
                wall+=.03;s.tick(now=now,wall=wall)
            on_ground=len([row for row in self.lines(d,'wire.jsonl') if row['kind']=='ctl'])
            r.flying=True
            for _ in range(30):                                   # 升空后每一拍都记
                wall+=.03;s.tick(now=now,wall=wall)
            self.assertEqual(len([row for row in self.lines(d,'wire.jsonl') if row['kind']=='ctl']),on_ground+30)
            self.assertTrue(4<=on_ground<=10,on_ground)

    def test_launch_saves_the_mission_that_is_flown(self):
        with tempfile.TemporaryDirectory() as d:
            s=self.service(d);s.connect(demo=True)
            s.tick();s.manual(1,'arm')
            now=time.monotonic()
            for _ in range(40):s.tick(now=now,wall=1000+now);now+=.03
            s.launch(now)
            saved=sorted(Path(d).glob('record_*/mission_*.json'))
            self.assertEqual(len(saved),1)
            flown=json.loads(saved[0].read_text(encoding='utf-8'))
            self.assertEqual([v['name'] for v in flown['vehicles']],[v.name for v in s.mission.vehicles])
            self.assertEqual(flown['vehicles'][0]['route'],[dict(x=p.x,y=p.y,z=p.z) for p in s.mission.vehicles[0].route])

    def test_wire_file_stops_at_its_size_limit_and_events_continue(self):
        from recorder import SessionRecorder
        with tempfile.TemporaryDirectory() as d:
            notices=[];rec=SessionRecorder(d,limit=500,notify=notices.append)
            for i in range(50):rec.wire(dict(kind='stat',text=f'STAT RX={i} DROP=0 PC_TIMEOUT=0 QUEUED=0'))
            written=len(self.lines(d,'wire.jsonl'))
            self.assertTrue(0<written<50,written)
            self.assertEqual(len(notices),1);self.assertIn('上限',notices[0])
            rec.event(dict(seq=1,text='还在记'))
            self.assertEqual([r['text'] for r in self.lines(d,'events.jsonl')],['还在记'])
            rec.close()

    def test_a_broken_record_folder_never_gets_in_the_way_of_control(self):
        with tempfile.TemporaryDirectory() as d:
            blocked=Path(d)/'not-a-folder';blocked.write_text('x')
            s=StationService(save_path=None,record_dir=str(blocked));self.addCleanup(s.close)
            now,wall=time.monotonic(),time.time()
            n,r=self.armed(s,now,wall)
            s.receive(dict(kind='radio',mac=MAC,rssi=-48,data=status_frame(MAC,GW,'浅蓝',armed=True)),now,wall)
            s.tick(now=now,wall=wall)
            self.assertEqual(s.fleet.output_frames(),{MAC:r.stick.pack()})        # 控制照常
            self.assertTrue(any(e['level']=='error' and e['source']=='记录' for e in s.logs))
            self.assertFalse(list(Path(d).glob('record_*')))


if __name__=='__main__':unittest.main()
