"""Render and exercise the real Qt workbench with explicit synthetic data."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import json,math,sys,time
from pathlib import Path
from desktop import QApplication,Workbench,QPointF,Qt,QTimer,QDialog,QDialogButtonBox,QMessageBox
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit
from protocol import Stick, status_frame
from model import Mission, Waypoint
from station_service import StationService

HERE=Path(__file__).resolve().parent
OUT=HERE/'artifacts/v2';OUT.mkdir(parents=True,exist_ok=True)
app=QApplication([]);app.setStyle('Fusion')
# This harness needs a 10 x 8 test field; the operator default is the smaller live site preset.
test_mission=Mission(width=10.,depth=8.,ceiling=3.,flat_height=1.0)
window=Workbench(StationService(test_mission,None));window.resize(1480,940);window.show()
errors=[]
sys.excepthook=lambda typ,value,tb:errors.append(str(value))


def pump(seconds):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        app.processEvents();time.sleep(.01)


def capture(name):
    app.processEvents();assert window.grab().save(str(OUT/name))


pump(.15);capture('connect-empty.png')
assert window.discovery_table.rowCount()==0
# Real mode, no serial port: a takeoff that would be refused has to say so BEFORE the confirm box,
# otherwise "confirm, then nothing happens" reads as a dead button. Synthetic state only.
s=window.service;s.save_path=None                       # this script must never overwrite the operator's saved mission
# The arrival height tolerance is a scene parameter next to the arrival radius: default 1 m, saved with the scene.
window.navigate(5);window.refresh()
assert window.scene_fields['arrival_height'].value()==1.0,window.scene_fields['arrival_height'].value()
assert window.scene_fields['flat_height'].value()==1.0,window.scene_fields['flat_height'].value()   # assumed height when height data is switched off
window.scene_fields['arrival_height'].setValue(.6);window.apply_scene()
assert s.mission.arrival_height==.6 and s.fleet.mission.arrival_height==.6,s.mission.arrival_height
s.register('7C:4F:AD:D8:31:30',1,'实机样例')
# 外部定位：设置区、三点标定、地面归零、顶栏上的动捕名称
number=s.mission.vehicles[0].number
window.navigate(5);window.refresh()
assert '动捕外部定位' in window.subtitle.text(),window.subtitle.text()   # says where the section is: it sits below the fold
assert window.position_source.currentData()=='onboard' and window.external_vendor.text()=='Vicon'
assert window.position_badge.isHidden()
window.position_source.setCurrentIndex(window.position_source.findData('external'));window.external_vendor.setText('Vicon 演示')
window.external_ttl.setValue(.8);window.external_agree.setValue(1.5);window.external_name_rows[number].setText('  rb-demo  ')
for key,text in (('p00','0, 0, 0'),('px','10000, 0, 0'),('py','0, 8000, 0')):window.ext_points[key].setText(text)
window.ext_dx.setValue(10.);window.ext_dy.setValue(8.)
window.ext_swap()
assert window.ext_points['px'].text()=='0, 8000, 0' and window.ext_points['py'].text()=='10000, 0, 0' and (window.ext_dx.value(),window.ext_dy.value())==(8.,10.)   # corners swapped, distances too
window.ext_swap()                                                    # back to the assignment used below
window.ext_fit();assert '直角偏差' in window.ext_quality.text() and '比例偏差' in window.ext_quality.text()
window.save_external()
assert s.mission.position_source=='external' and s.mission.external_vendor=='Vicon 演示' and s.fleet.mission is s.mission
assert s.mission.vehicles[0].external_name=='rb-demo' and s.mission.external_ttl==.8 and s.mission.external_agree==1.5
window.refresh();assert window.position_badge.text()=='定位：Vicon 演示 动捕 · 等待数据',window.position_badge.text()   # named, no data yet
window.external_name_rows[number].setText('');window.save_external();window.refresh()
assert window.position_badge.text()=='定位：Vicon 演示 动捕 · 未填刚体名',window.position_badge.text()            # nothing is named
window.external_name_rows[number].setText('rb-demo');window.save_external()
assert s.mission.external_calib=={'p00':[0.,0.,0.],'px':[10000.,0.,0.],'py':[0.,8000.,0.],'dx':10.,'dy':8.,'zero':0.}
s.fleet.ingest_position(dict(type='position',name='rb-demo',frame='vicon',unit='mm',x=1500.,y=2400.,z=50.,timestamp=time.time(),valid=True,axis='Z-up'),time.monotonic(),time.time())
pump(.08);window.refresh()
assert window.position_badge.text()=='定位：Vicon 演示 动捕 · 数据正常',window.position_badge.text()
assert 'X 1.50  Y 2.40  Z 0.05' in window.external_live.text(),window.external_live.text()
v=s.mission.vehicles[0]
assert window.map.parked(v) is not None and window.map.parked(v,time.monotonic()+.9) is None   # beyond external_ttl (0.8 s; UWB would still say 1.0 s)
assert 'Z-up' in window.external_axis.text(),window.external_axis.text()                        # the capture system's axis convention is shown
window.ext_zero_vehicle.setCurrentIndex(window.ext_zero_vehicle.findData(number));window.ext_zero()
assert '0.050' in window.ext_zero_label.text(),window.ext_zero_label.text()
window.save_external();assert abs(s.mission.external_calib['zero']-.05)<1e-9        # ground zero saved with the same three points
s.fleet.ingest_position(dict(type='position',name='rb-demo',frame='vicon',unit='mm',x=1500.,y=2400.,z=50.,timestamp=time.time(),valid=True,axis='Z-up'),time.monotonic(),time.time())
pump(.08);window.refresh()                                                       # a fresh frame, now converted with the saved zero
window.ext_zero();window.save_external();assert abs(s.mission.external_calib['zero']-.05)<1e-9,s.mission.external_calib   # reading the floor again keeps it
capture('settings-external.png')
window.external_vendor.setText('Vicon');window.external_name_rows[number].setText('')
for key in ('p00','px','py'):window.ext_points[key].setText('')
window.position_source.setCurrentIndex(window.position_source.findData('onboard'));window.save_external()
assert s.mission.position_source=='onboard' and s.mission.external_calib=={} and s.mission.vehicles[0].external_name==''
window.refresh();assert window.position_badge.isHidden()
s.mission.vehicles[0].route[:]=[Waypoint(5.5,4.5,1.),Waypoint(5.,4.,1.)]   # parked at (5,4): route and landing spot are in reach
f=s.fleet;r=f.runtime[1]
f.link_ready=True;f.gateway_mac=s.gateway_mac='80:65:99:C8:7E:0C';s.connected=True
window.external_vendor.setText('不该保存');window.save_external()            # gateway connected: the section cannot be saved
assert '断开网关' in window.banner.text() and s.mission.external_vendor=='Vicon'
def fresh():
    now=time.monotonic()
    for aid,xyz in s.mission.anchors.items():f.ingest_range((1,aid,math.dist((5.,4.,0.),xyz),int(now*1000)),now)
    r.height=(0.,now,0.);r.bound=r.armed_report=True;r.beacon_stamp=r.delivery_stamp=now
fresh()
asked=[];warned=[]
question,warning=QMessageBox.question,QMessageBox.warning
QMessageBox.question=staticmethod(lambda parent,title,text,*a,**k:asked.append(text) or QMessageBox.StandardButton.Yes)
QMessageBox.warning=staticmethod(lambda parent,title,text,*a,**k:warned.append(text) or QMessageBox.StandardButton.Ok)
window.navigate(4);window.toggle_arm(1)                  # 解锁：未校准的蝴蝶是“待起飞”
assert r.state=='已解锁' and window.launch_button.isEnabled()
assert '校准' in window.launch_check.text() and '未通过' in window.launch_check.text(),window.launch_check.text()   # says what is missing right away
capture('route-preflight-blocked.png')
window.launch_armed()
assert len(warned)==1 and '校准' in warned[0] and '停止扑翼' in warned[0] and not asked,(warned,asked)   # refused before any confirmation box
assert not (r.launching or r.stick.takeoff) and r.state=='已解锁'                                      # nothing was sent
# The way out: saving is refused while the butterfly is unlocked, so stop first, save, unlock again.
window.navigate(5);window.refresh();window.calibrated.setChecked(True);window.save_calibration()
assert '停止扑翼' in window.banner.text() and not s.mission.vehicles[0].calibrated,window.banner.text()
window.stop_one(1);window.save_calibration()
assert s.mission.vehicles[0].calibrated
fresh();window.navigate(4);window.toggle_arm(1);window.refresh()
assert '通过' in window.launch_check.text(),window.launch_check.text()
window.launch_armed()
assert len(asked)==1 and len(warned)==1 and r.launching,(asked,warned,r.state)                         # confirm box, then the takeoff pulse
window.stop_all()
QMessageBox.question,QMessageBox.warning=question,warning
window.toggle_demo();pump(.3)
assert window.discovery_table.rowCount()==3
# A foreign-bound device must appear rather than vanish behind the old filter.
mac='02:42:00:00:00:04'
window.service.inventory.radio(mac,status_frame(mac,'AA:BB:CC:DD:EE:00','待配对蝴蝶'),-61,time.monotonic())
window.refresh();assert window.discovery_table.rowCount()==4
capture('connect-discovery.png')
window.navigate(1);capture('fleet.png')
# Exercise double-click joystick identification dialog and verify auto-center on close.
def inspect_joystick():
    dialog=app.activeModalWidget()
    assert isinstance(dialog,QDialog)
    dialog.btn_arm.click();app.processEvents()
    dialog.stick.set_stick(3100,2600,emit=True);app.processEvents()
    assert window.service.fleet.runtime[1].stick.rx==3100
    dialog.grab().save(str(OUT/'joystick-dialog.png'))
    dialog.accept()
window.fleet_table.selectRow(0);window.fleet_selection()
QTimer.singleShot(80,inspect_joystick)
window.fleet_table.itemDoubleClicked.emit(window.fleet_table.item(0,0))
assert window.service.fleet.runtime[1].stick.rx==2048 and window.service.fleet.runtime[1].stick.ry==2048
window.service.manual(1,'stop')
window.navigate(2);capture('anchors.png')
window.anchor_tabs.setCurrentIndex(1);pump(.1)
assert window.uwb_view.distances.rowCount()==12
assert '+RANGE:' in window.uwb_view.raw.toPlainText()
window.uwb_view.tag.setText('1');window.refresh()
assert window.uwb_view.distances.rowCount()==4
window.uwb_view.pause.setChecked(True);old=window.uwb_view.raw.toPlainText()
pump(.2);assert window.uwb_view.raw.toPlainText()==old
window.uwb_view.pause.setChecked(False);window.uwb_view.tag.clear();pump(.1)
capture('uwb-data.png')
window.resize(1180,800);pump(.1);capture('compact-uwb.png');window.resize(1480,940)
window.anchor_tabs.setCurrentIndex(0)
window.navigate(3);pump(.1)
assert window.distance_view.matrix_table.rowCount()==3
assert window.distance_view.detail_table.rowCount()==12
capture('distances.png')
window.resize(1180,800);pump(.1);capture('compact-distances.png');window.resize(1480,940)
window.navigate(4);pump(.1)
v=window.map.vehicle();before=len(v.route)
point=window.map.screen(2.,3.)
QTest.mouseClick(window.map,Qt.MouseButton.LeftButton,pos=point.toPoint());pump(.1)
assert len(v.route)==before+1
v.route.pop();window.route_changed()
window.map.editing=False
point=window.map.screen(v.route[0].x,v.route[0].y)
QTest.mouseClick(window.map,Qt.MouseButton.RightButton,pos=point.toPoint());assert len(v.route)==before
window.map.editing=True
rt=window.service.fleet.runtime
# A double-click on a leg inserts a waypoint between its ends; the landing point stays last.
def route_of(number):return next(v for v in window.service.mission.vehicles if v.number==number).route
planning=window.map.number;route=route_of(planning);before=len(route);origin=[(p.x,p.y) for p in route]
mid=window.map.screen((route[1].x+route[2].x)/2,(route[1].y+route[2].y)/2)
# QTest.mouseDClick only sends the double-click event itself, so the leading click is sent by hand:
# that is the order a real mouse produces (press, release, double-click, release).
QTest.mouseClick(window.map,Qt.MouseButton.LeftButton,pos=mid.toPoint())
QTest.mouseDClick(window.map,Qt.MouseButton.LeftButton,pos=mid.toPoint());pump(.1)
assert len(route)==before+1,[(p.x,p.y) for p in route]
assert (route[2].x,route[2].y) not in origin and [(p.x,p.y) for p in route[:2]+route[3:]]==origin   # inserted in the leg
assert (route[-1].x,route[-1].y)==origin[-1]                                                     # landing point stays last
# Clicking another butterfly on the map switches the planning target without adding a waypoint.
other=next(n for n in rt if n!=planning);count=len(route_of(other))
QTest.mouseClick(window.map,Qt.MouseButton.LeftButton,pos=window.map.screen(rt[other].pose.x,rt[other].pose.y).toPoint());pump(.05)
assert window.map.number==other and len(route_of(other))==count
window.pick_route_vehicle(planning);pump(.05)
# Unlock butterflies one by one; only those ever receive the takeoff command.
window.toggle_arm(1);pump(.2)
assert rt[1].unlocked and rt[1].stick.armed and rt[1].state=='已解锁'
assert not rt[2].unlocked and not rt[3].unlocked
rt[2].stick.rx=2848;pump(.1)                       # turn indicator: rx off-centre -> lamp on
assert rt[2].stick.light and not rt[2].stick.armed and rt[2].state=='待命'
rt[2].stick.rx=2048;pump(.1)
assert not rt[2].stick.light
capture('route-unlocked.png')
window.launch_armed()
# Sample what actually goes on the air: the takeoff bit may only ever appear in butterfly 1's frames,
# and the two that were never unlocked must not be sent armed or takeoff bits at all.
number_of={v.mac:v.number for v in window.service.mission.vehicles};seen=set();bad=set();deadline=time.monotonic()+8
while time.monotonic()<deadline and not rt[1].running:
    pump(.05)
    for mac,payload in window.service.fleet.output_frames().items():
        frame=Stick.unpack(payload);n=number_of[mac]
        if frame.takeoff:seen.add(n)
        if n in (2,3) and (frame.armed or frame.takeoff):bad.add(n)
assert rt[1].running,'butterfly 1 did not engage its route'
assert seen=={1} and not bad,(seen,bad)
assert not any(rt[n].stick.armed or rt[n].launching or rt[n].running for n in (2,3))
capture('routes-single.png')
for n in (2,3):window.toggle_arm(n)
pump(.05);window.launch_armed();pump(2.5)
assert all(rt[n].running for n in (1,2,3)),{n:rt[n].state for n in rt}
assert not window.map.editable()                  # routes are locked while anything is flying
capture('routes.png')
deadline=time.monotonic()+30
while time.monotonic()<deadline and not all(rt[n].state=='已降落' for n in (1,2,3)):pump(.05)
assert all(rt[n].state=='已降落' and not rt[n].stick.armed and not rt[n].running for n in (1,2,3)),{n:rt[n].state for n in rt}
assert window.map.editable()
capture('routes-landed.png')
window.navigate(5);capture('settings.png')
window.navigate(6);capture('logs.png')
window.resize(1180,800);window.navigate(0);pump(.1);capture('compact-connect.png')
window.navigate(4);capture('compact-routes.png')
# Leaving a route cancels only the selected butterfly's launch; the others keep going.
for n in (1,2):window.toggle_arm(n)
pump(.05);window.launch_armed();pump(.1)
window.pick_route_vehicle(1);window.pause_current()
assert not (rt[1].launching or rt[1].running) and (rt[2].launching or rt[2].running)
window.stop_all();assert not window.service.owned_armed()
# Exercise the actual registration dialog without touching any real serial port.
def save_dialog():
    dialog=app.activeModalWidget()
    assert isinstance(dialog,QDialog)
    dialog.grab().save(str(OUT/'registration.png'))
    dialog.findChild(QDialogButtonBox).accepted.emit()
QTimer.singleShot(80,save_dialog)
window.registration_dialog(mac)
assert any(v.mac==mac for v in window.service.mission.vehicles)
# Render confirmed USB parameters using a clearly labeled synthetic query fixture.
import threading
class FakeUSB:
    closed=threading.Event()
    def join(self,timeout):pass
window.service.device=FakeUSB();window.service.device_confirmed=True
window.service.device_port='仿真 USB';window.service.device_version='BU01-C3-OFFICIAL-PORT,3.0.0（仿真诊断）'
window.service.device_config=dict(ROLE='ANCHOR',ADDR='0',ANCHORS='4',CH='1',PERIOD_MS='80',TXPWR='15',TAGS='6',SWARM='1',ESPNOW='1',AUTORUN='1',PEER='02:42:FF:00:00:01')
window.service.device_status=dict(INIT='1',RUN='1',GOOD='120',FAILED='0',IO_ERRORS='0',LAST_ERROR='NONE')
window.service.device_id=dict(chip='0xDECA0130',ok=True);window.service.last_device_status=time.monotonic()
window.navigate(2);window.resize(1480,940);pump(.1);capture('usb-config.png')
# A new USB snapshot must replace an unapplied edit even if config values match.
window.usb_fields['ADDR'].setValue(7)
window.service.device_snapshot_revision+=1
window.refresh();assert window.usb_fields['ADDR'].value()==0
window.service.usb_disconnect()
# Height data switched off from the launch panel: horizontal guidance only, and the wings lock over the last point.
# A fresh simulation, so the butterflies are parked on the front row again, facing into the field.
window.resize(1480,940);window.navigate(4);window.refresh()
assert window.use_height.isChecked()                                   # on until the operator switches it off
window.toggle_demo();pump(.3);assert not s.connected
window.toggle_demo();pump(.3);rt=window.service.fleet.runtime
window.use_height.setChecked(False);pump(.1);window.refresh()
assert not s.mission.use_height and not window.use_height.isChecked()
assert any('已关闭高度数据' in e['text'] for e in s.logs),[e['text'] for e in s.logs][-3:]
assert '未使用高度' in window.route_status.text(),window.route_status.text()
for n in (1,2,3):window.toggle_arm(n)
pump(.05);window.launch_armed()
diving=set();turned=set();deadline=time.monotonic()+45
while time.monotonic()<deadline and not all(rt[n].state=='已降落' for n in (1,2,3)):
    pump(.05)
    for n in (1,2,3):
        turned.add(n) if abs(rt[n].stick.rx-2048)>400 else None       # steering towards a waypoint, as usual
        if rt[n].landing or rt[n].stick.ry!=2048:diving.add(n)        # never a descent command, never a landing phase
assert all(rt[n].state=='已降落' and not rt[n].stick.armed for n in (1,2,3)),{n:(rt[n].state,rt[n].reason) for n in rt}
assert not diving,diving
assert turned=={1,2,3},turned
assert all(any('直接上锁' in e['text'] and v.name in e['text'] for e in s.logs) for v in s.mission.vehicles)
capture('routes-height-off.png')
window.use_height.setChecked(True);pump(.05)
assert s.mission.use_height and window.use_height.isChecked()
# Space emergency stop: only while a butterfly is in flight, and never while typing in an input.
calls=[];real_stop=window.stop_all;window.stop_all=lambda:calls.append(1)
r=rt[1];r.running=True;r.stick.armed=True
QTest.keyClick(window,Qt.Key.Key_Space);pump(.05)
assert calls==[1]                                         # immediate, no confirmation
calls.clear()
window.activateWindow();pump(.05)
box=QLineEdit(window);box.show();box.setFocus();pump(.05)
r.running=True;r.stick.armed=True
QTest.keyClick(box,Qt.Key.Key_Space);pump(.05)
assert not calls and box.text()==' '                      # typing a space must not stop the fleet
box.deleteLater();window.stop_all=real_stop
window.toggle_demo();assert not window.service.connected
assert not errors,errors
result=dict(passed=True,pages=7,window_sizes=[[1480,940],[1180,800]],
            checks=['empty real inventory','unregistered and foreign discovery','UWB raw and parsed data','UWB filter and display pause','tag-anchor distance matrix and visual links','metric map edit','insert waypoint on a leg','pick butterfly on the map','unlock one by one','turn light follows rx','takeoff reaches only unlocked butterflies','auto route after takeoff','edit lock','automatic landing','single launch abort','stop','mode isolation','height switch off: horizontal route, locked over the last point','space emergency stop with input guard'],
            captures=[p.name for p in OUT.glob('*.png')])
(OUT/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
window.close();print(json.dumps(result,ensure_ascii=False))
