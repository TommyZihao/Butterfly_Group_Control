# 外部定位（动捕 XYZ 直接回传）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让控制台用 Vicon 动捕回传的 XYZ 直接作为蝴蝶位置来引导航线，并在「场地与校准」页新开一类「外部定位」参数、显示动捕公司名称。

**Architecture:** 独立桥接程序 `vicon_bridge.py` 用 Vicon 的 CGStream 协议读刚体坐标，经本机 UDP 19104 发给控制台；`Fleet` 在外部模式下用这些坐标生成 `pose`，下游引导不变。坐标换算（三点标定 + 地面归零）和报文校验放在新模块 `external.py`。

**Tech Stack:** Python 3.9（`.venv_mac`，3.9.6）、PySide6 6.10.3、`unittest`；只用标准库，无新依赖。

**Spec:** `docs/superpowers/specs/2026-12-06-external-position-design.md`

## Global Constraints

- 默认值即现状：`position_source='onboard'`、`external_vendor='Vicon'`、`external_ttl=0.5`、`external_agree=1.0`、`external_calib={}`、`Vehicle.external_name=''`；机载模式下的行为和数值不得改变（基线 68 项测试保持通过）。
- 只用标准库，兼容 Python 3.9。
- UDP 端口 `19104`；跳变门限 `5 m/s`；场地容差：平面 0.3 m、高度下 0.2 m 上 0.3 m；标定校验：直角 5°、比例 5%、期望 1000 毫米/米。
- 取值范围：`external_ttl` 0.1..5 s；`external_agree` 0..10 m；`external_vendor` 1..40 字；`external_name` ≤ 40 字且非空不重复。
- 报文：`type='position'`，按 `name` 寻址，`frame`/`unit` 只接受 `vicon`/`mm` 或 `room`/`m`，`timestamp` 为 Unix 秒且年龄在 `external_ttl` 内，`demo` 与当前模式一致。
- 不影响正在运行的控制台：不改 `mission.local.json`；测试里的 UDP 一律绑定端口 0；Qt 一律离屏；不开串口。
- 测试命令都在 `butterfly_station/` 下执行：`.venv_mac/bin/python -m unittest <模块> -v`。
- 项目没有 git：不提交；每个任务以「本任务的测试通过」收尾，最后一个任务跑全量。

## Review Focus

1. 桥接程序在飞行中停了 → `external_ttl` 后定位失败，航线退出并提示接管（Task 3 `test_stale_invalid_and_out_of_bounds_samples_fail_the_fix`）。
2. 外部模式下标定被清空，或任务文件里的标定残缺 → 给出明确原因，不抛异常（Task 1 的校验；Task 2 `test_vicon_frame_needs_calibration_and_respects_bounds`；Task 3 同名过期测试的末段）。
3. UDP 19104 被占用，或收到垃圾 / 超大报文 → 记一条错误或静默丢弃，控制台照常（Task 4）。
4. 刚体名带首尾空格 → 保存时去掉空格再比对（Task 5）。
5. 数据中断后在别处恢复，或对方重设了坐标原点 → 位置只按 ≤ 5 m/s 的相容路径恢复，不瞬间跳走（Task 3 `test_a_sustained_jump_expires_and_only_compatible_samples_recover`）。

---

### Task 1: 任务文件新增字段

**Files:**
- Modify: `model.py`（`Vehicle`、`Mission` 字段、属性、`validate()`）
- Test: `test_external.py`（新建，`ExternalModelTests`）

**Interfaces:**
- Produces: `Vehicle.external_name: str = ''`；`Mission.position_source: str = 'onboard'`、`external_vendor: str = 'Vicon'`、`external_ttl: float = 0.5`、`external_agree: float = 1.0`、`external_calib: dict = field(default_factory=dict)`；
  属性 `Mission.external_position -> bool`、`Mission.pose_ttl -> float`（机载 `min(range_ttl, height_ttl)`，外部 `external_ttl`）、`Mission.pose_table_ttl -> float`（机载 `max(...)`，外部 `external_ttl`）。

- [ ] **Step 1: 写失败测试**（`test_external.py` 开头）

```python
import json, math, socket, tempfile, time, unittest
from pathlib import Path
from flight import Fleet, Pose
from model import Mission, Vehicle, Waypoint, demo_mission, load_mission, save_mission
from protocol import raw_imu_frame


class ExternalModelTests(unittest.TestCase):
    def test_defaults_keep_onboard_behaviour_and_old_files_load(self):
        m = Mission()
        self.assertEqual((m.position_source, m.external_vendor, m.external_ttl, m.external_agree, m.external_calib), ('onboard', 'Vicon', .5, 1., {}))
        self.assertEqual(Vehicle(1, 1, '02:42:00:00:00:01', 'a').external_name, '')
        self.assertFalse(m.external_position)
        self.assertEqual((m.pose_ttl, m.pose_table_ttl), (min(m.range_ttl, m.height_ttl), max(m.range_ttl, m.height_ttl)))
        old = demo_mission().to_dict()
        for key in ('position_source', 'external_vendor', 'external_ttl', 'external_agree', 'external_calib'): old.pop(key)
        for v in old['vehicles']: v.pop('external_name')
        loaded = Mission.from_dict(old).validate()                      # a file written before this feature
        self.assertEqual((loaded.position_source, loaded.vehicles[0].external_name), ('onboard', ''))

    def test_external_settings_round_trip(self):
        m = demo_mission()
        m.position_source, m.external_vendor, m.external_ttl, m.external_agree = 'external', 'Nokov', .3, 0.
        m.external_calib = {'p00': [0, 0, 0], 'px': [4000, 0, 0], 'py': [0, 6000, 0], 'dx': 4., 'dy': 6., 'zero': .07}
        m.vehicles[0].external_name = '0001'
        self.assertTrue(m.external_position); self.assertEqual((m.pose_ttl, m.pose_table_ttl), (.3, .3))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'mission.json'; save_mission(path, m); back = load_mission(path)
        self.assertEqual(back.external_calib, m.external_calib)
        self.assertEqual((back.external_vendor, back.vehicles[0].external_name), ('Nokov', '0001'))

    def test_invalid_external_settings_are_rejected(self):
        for attr, bad, words in (('position_source', 'gps', '定位来源'), ('external_ttl', 0., '有效期'), ('external_ttl', 6., '有效期'),
                                 ('external_agree', -1., '核对'), ('external_agree', 11., '核对'),
                                 ('external_vendor', ' ', '名称'), ('external_vendor', 'x' * 41, '名称')):
            m = demo_mission(); setattr(m, attr, bad)
            with self.assertRaisesRegex(ValueError, words): m.validate()
        good = {'p00': [0, 0, 0], 'px': [4000, 0, 0], 'py': [0, 6000, 0], 'dx': 4., 'dy': 6.}
        for broken in ({'p00': [0, 0], **{k: good[k] for k in ('px', 'py', 'dx', 'dy')}}, {**good, 'dx': 0.},
                       {**good, 'zero': 'abc'}, [1, 2, 3]):
            m = demo_mission(); m.external_calib = broken
            with self.assertRaisesRegex(ValueError, '标定'): m.validate()
        m = demo_mission(); m.vehicles[0].external_name = m.vehicles[1].external_name = 'a'
        with self.assertRaisesRegex(ValueError, '刚体名'): m.validate()
        m = demo_mission(); m.vehicles[0].external_name = 'x' * 41
        with self.assertRaisesRegex(ValueError, '刚体名'): m.validate()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv_mac/bin/python -m unittest test_external -v`
Expected: 3 个 `AttributeError` / `TypeError`（没有 `external_name`、`position_source` 等字段）。

- [ ] **Step 3: 实现 `model.py`**

- `Vehicle` 末尾加 `external_name: str = ''`；`Mission` 在 `min_separation` 之后加上述五个字段（都带默认值）和三个只读属性。
- `validate()`：在 `min_separation` 的有限正数检查之后加——`position_source not in ('onboard', 'external')` → `'定位来源只能是机载或外部定位'`；
  `external_ttl` 非有限或不在 0.1..5 → `'外部定位有效期应为 0.1..5 秒'`；`external_agree` 非有限或不在 0..10 → `'外部定位起飞前核对上限应为 0..10 米'`；
  `external_vendor` 不是字符串或去空格后长度不在 1..40 → `'动捕系统名称长度应为 1..40'`；
  `external_calib` 非空时：必须是 dict，`p00` / `px` / `py` 各为 3 个有限数，`dx` / `dy` 有限且为正，`zero`（缺省 0）有限 → 文案都含 `'外部定位标定'`。
- 蝴蝶循环里：`external_name` 不是字符串或超过 40 字 → `'动捕刚体名最多 40 字'`；循环后非空名称去重 → `'蝴蝶的动捕刚体名不可重复'`。

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv_mac/bin/python -m unittest test_external test_station -v`
Expected: 新 3 项通过，原有 `test_station` 全部通过。

---

### Task 2: `external.py`——标定换算与报文校验

**Files:**
- Create: `external.py`
- Test: `test_external.py`（追加 `CalibrationTests`、`PositionPacketTests`）

**Interfaces:**
- Produces:
  - `POSITION_PORT = 19104`、`JUMP_SPEED = 5.0`
  - `fit_calibration(calib: dict) -> dict`：键 `origin` / `x` / `y` / `z`（三个单位向量，列表）、`sx` / `sy` / `sz`（输入单位每米）、`angle_error_deg`、`scale_error`、`zero`；不合格抛 `ValueError`。
  - `to_field(calib: dict, raw) -> (float, float, float)`：原始读数 → 场地米制坐标（已减地面零点）。
  - `accept_position(value, mission, wall: float, demo: bool) -> (name, raw_or_None, timestamp, valid, frame, info)`；`info` 是只含 `frame_id` / `quality` / `axis` 三个键的字典。不合格抛 `ValueError`。
  - `field_position(mission, frame: str, raw) -> (float, float, float)`：`room` 直接返回，`vicon` 走标定；越界抛 `ValueError`。

- [ ] **Step 1: 写失败测试**（追加到 `test_external.py`；文件顶部的 import 加上 `from external import POSITION_PORT, fit_calibration, to_field, accept_position, field_position`）

```python
class CalibrationTests(unittest.TestCase):
    """Field +X runs along raw (0.6, 0.8, 0), field +Y along raw (-0.8, 0.6, 0); raw +Z is up, 1000 mm per metre."""
    CAL = {'p00': [1000., 2000., 100.], 'px': [3400., 5200., 100.], 'py': [-3800., 5600., 100.], 'dx': 4., 'dy': 6.}

    def test_three_points_recover_field_metres_under_rotation(self):
        fit = fit_calibration(self.CAL)
        self.assertLess(fit['angle_error_deg'], 1e-6); self.assertLess(fit['scale_error'], 1e-9)
        for got, want in zip(to_field(self.CAL, (1000., 2000., 100.)), (0., 0., 0.)): self.assertAlmostEqual(got, want)
        raw = (1000. + 2000 * .6 - 3000 * .8, 2000. + 2000 * .8 + 3000 * .6, 1600.)      # field (2, 3, 1.5) m
        for got, want in zip(to_field(self.CAL, raw), (2., 3., 1.5)): self.assertAlmostEqual(got, want)

    def test_ground_zero_shifts_height_only(self):
        for got, want in zip(to_field({**self.CAL, 'zero': .07}, (1000., 2000., 170.)), (0., 0., 0.)): self.assertAlmostEqual(got, want)

    def test_bad_corner_readings_are_refused_with_a_reason(self):
        with self.assertRaisesRegex(ValueError, '90°'): fit_calibration({**self.CAL, 'py': [-5000., 2000., 100.]})   # corners 36.9° apart
        with self.assertRaisesRegex(ValueError, '比例'): fit_calibration({**self.CAL, 'dx': 5.})                        # 20% off 1000 mm/m
        with self.assertRaisesRegex(ValueError, '比例'): fit_calibration({**self.CAL, 'dy': 5.5})                       # the two axes disagree
        with self.assertRaisesRegex(ValueError, '直线'): fit_calibration({**self.CAL, 'py': [1600., 2800., 100.]})      # on the p00-px line
        with self.assertRaisesRegex(ValueError, '距离'): fit_calibration({**self.CAL, 'dx': 0.})


class PositionPacketTests(unittest.TestCase):
    def packet(self, **over):
        p = dict(type='position', name='0001', frame='room', unit='m', x=1., y=2., z=.5, timestamp=1000., valid=True, frame_id=7)
        p.update(over); return p

    def test_a_valid_room_packet_is_accepted(self):
        name, raw, stamp, valid, frame, info = accept_position(self.packet(), demo_mission(), 1000.2, False)
        self.assertEqual((name, raw, stamp, valid, frame, info), ('0001', (1., 2., .5), 1000., True, 'room', {'frame_id': 7, 'quality': None, 'axis': None}))
        self.assertEqual(field_position(demo_mission(), 'room', raw), (1., 2., .5))

    def test_bad_packets_are_rejected_with_a_reason(self):
        for key, bad, words in (('type', 'height', '类型'), ('name', '', '刚体名'), ('frame', 'utm', '坐标系'), ('demo', True, '仿真'),
                                ('timestamp', float('nan'), '时间戳'), ('timestamp', 999., '过期'), ('timestamp', 1001., '过期'),
                                ('x', float('nan'), '坐标'), ('valid', 'yes', '坐标')):
            with self.assertRaisesRegex(ValueError, words):
                accept_position(self.packet(**{key: bad}), demo_mission(), 1000.2, False)

    def test_an_invalid_flag_needs_no_coordinates(self):
        name, raw, stamp, valid, frame, info = accept_position(self.packet(valid=False, x=None, y=None, z=None), demo_mission(), 1000.2, False)
        self.assertEqual((raw, valid), (None, False))

    def test_vicon_frame_needs_calibration_and_respects_bounds(self):
        m = demo_mission()
        name, raw, stamp, valid, frame, info = accept_position(self.packet(frame='vicon', unit='mm', x=0., y=0., z=0.), m, 1000.2, False)
        with self.assertRaisesRegex(ValueError, '标定'): field_position(m, frame, raw)
        m.external_calib = {'p00': [0, 0, 0], 'px': [10000, 0, 0], 'py': [0, 8000, 0], 'dx': 10., 'dy': 8.}
        self.assertEqual(field_position(m, 'vicon', (1000, 2000, 500)), (1., 2., .5))
        with self.assertRaisesRegex(ValueError, '场地'): field_position(m, 'vicon', (-400, 0, 0))
        self.assertEqual(field_position(m, 'vicon', (-200, 0, 0)), (-.2, 0., 0.))          # a small excursion outside is tolerated
        with self.assertRaisesRegex(ValueError, '高度'): field_position(m, 'vicon', (0, 0, -300))
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv_mac/bin/python -m unittest test_external -v`
Expected: `ModuleNotFoundError: No module named 'external'`。

- [ ] **Step 3: 实现 `external.py`**（只用标准库；`finite` 从 `protocol` 导入）

- `fit_calibration`：`ex = (px-p00)/dx`，`ey = (py-p00)/dy`；`x̂ = normalize(ex)`；`ey` 去掉沿 `x̂` 的分量后归一化得 `ŷ`；`ẑ = x̂ × ŷ`；`sx = |ex|`、`sy = |ey 去分量后|`、`sz` 取两者平均。
  校验顺序：`dx` / `dy` 有限且为正（`'实测距离必须是正数'`）→ 两个向量长度 > 1e-9、去分量后长度 > 1e-9（`'三个读数在一条直线上，请重新读取'`）→
  `ex` 与 `ey` 夹角偏离 90° 不超过 5°（文案含 `90°`）→ `sx` / `sy` 各自偏离 1000 不超过 5%、两者相差不超过 5%（文案含 `比例`）。
- `to_field`：`d = raw - origin`，返回 `(d·x̂)/sx, (d·ŷ)/sy, (d·ẑ)/sz - zero`。
- `accept_position`：按 Interfaces 的顺序校验（类型 → 名称 1..40 字 → 坐标系与单位 → 仿真标记 → 时间戳有限 → `0 <= wall-stamp <= mission.external_ttl` → 坐标）；
  文案依次含 `'类型'`、`'刚体名'`、`'坐标系或单位'`、`'仿真标记'`、`'时间戳'`、`'报文已过期或来自未来'`、`'坐标无效'`。
- `field_position`：`vicon` 且 `mission.external_calib` 为空 → `'尚未完成三点标定'`；换算后平面越界 → `'外部定位超出场地范围'`，高度越界 → `'外部定位超出高度范围'`。

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv_mac/bin/python -m unittest test_external -v`
Expected: 全部通过（共 10 项）。

---

### Task 3: `Fleet` 的外部定位

**Files:**
- Modify: `flight.py`（`Runtime`、`Fleet.__init__`、`locate`、`preflight`、`tick` 的机间距离段）
- Test: `test_external.py`（追加 `ExternalFleetTests`）

**Interfaces:**
- Consumes: Task 1 的 `Mission.external_position` / `pose_ttl` / `external_ttl` / `external_agree` / `external_vendor`、`Vehicle.external_name`；Task 2 的 `accept_position`、`field_position`、`JUMP_SPEED`。
- Produces:
  - `Runtime.external: dict | None = None`（最近一次通过报文校验的样本：`name`、`raw`、`stamp`=接收的单调秒、`wall`=报文时间戳、`frame`、`field`（三元组或 None）、`reason`、`info`）；`Runtime.external_used_stamp: float = -1e9`；`Runtime.external_dropped: int = 0`。
  - `Fleet.external_seen: dict`（刚体名 → `(raw, 接收的单调秒)`，只留最近 5 秒，最多 100 个）。
  - `Fleet.ingest_position(value, now, wall) -> bool`（报文点名了某只蝴蝶时为 True，任何模式下都记录）。
  - `Fleet._locate_external(number, now) -> bool`；外部模式下 `Pose.mode = f'{external_vendor} 外部定位'`、`rms = 0`。
  - `Fleet._course_from(r, pose, now, source='测距')`：从现有 `locate` 里原样抽出的航迹方向段落；跳变文案为 `f'定位跳变超过 5 m/s，请检查{source}'`。
  - `Fleet.external_disagreement(number, now) -> str | None`：机载 UWB 可用且与外部位置相差超过 `external_agree` 时返回 `f'{name}：外部定位与机载 UWB 位置相差 {gap:.2f} m，请确认刚体对应与坐标标定'`。

- [ ] **Step 1: 写失败测试**（追加到 `test_external.py`）

```python
def external_fleet(**settings):
    m = demo_mission(); m.position_source, m.external_vendor = 'external', 'Vicon'
    for v in m.vehicles: v.external_name = f'rb{v.number}'
    for key, value in settings.items(): setattr(m, key, value)
    return Fleet(m, demo=True)


def sample(number, x, y, z, stamp, **over):
    """One external sample in field metres; `stamp` is the packet's Unix time."""
    p = dict(type='position', name=f'rb{number}', frame='room', unit='m', x=x, y=y, z=z, timestamp=stamp, valid=True, demo=True)
    p.update(over); return p


class ExternalFleetTests(unittest.TestCase):
    def test_external_position_locates_without_uwb_or_barometer(self):
        f = external_fleet()
        self.assertFalse(f.locate(1, 100.)); self.assertEqual(f.runtime[1].reason, '等待外部定位数据')
        f.ingest_position(sample(1, 2., 3., .8, 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.))
        p = f.runtime[1].pose
        self.assertEqual((p.x, p.y, p.z, p.stamp, p.mode, p.rms), (2., 3., .8, 100., 'Vicon 外部定位', 0.))
        f.ingest_position(sample(1, 2.1, 3., .8, 1000.1), 100.1, 1000.1)
        self.assertTrue(f.locate(1, 100.1))
        self.assertAlmostEqual(f.runtime[1].pose.vx, 1.)
        self.assertFalse(f.locate(2, 100.1))                       # the other butterflies have no data yet
        f.mission.vehicles[2].external_name = ''
        self.assertFalse(f.locate(3, 100.1)); self.assertEqual(f.runtime[3].reason, '未填写动捕刚体名')

    def test_stale_invalid_and_out_of_bounds_samples_fail_the_fix(self):
        f = external_fleet(external_ttl=.4)
        f.ingest_position(sample(1, 2., 3., 0., 1000.), 100., 1000.)
        self.assertTrue(f.locate(1, 100.3))                            # 0.3 s after arrival, inside external_ttl = 0.4 s
        self.assertFalse(f.locate(1, 100.6)); self.assertEqual(f.runtime[1].reason, '外部定位数据过期')
        f.ingest_position(sample(1, None, None, None, 1001., valid=False), 101., 1001.)
        self.assertFalse(f.locate(1, 101.)); self.assertEqual(f.runtime[1].reason, '动捕报告位置无效')
        f.ingest_position(sample(1, 9., 9., 0., 1002.), 102., 1002.)            # the demo field is 10 x 8 m
        self.assertFalse(f.locate(1, 102.)); self.assertIn('场地范围', f.runtime[1].reason)
        f.ingest_position(sample(1, 2., 3., 0., 1003., frame='vicon', unit='mm'), 103., 1003.)   # no calibration yet
        self.assertFalse(f.locate(1, 103.)); self.assertEqual(f.runtime[1].reason, '尚未完成三点标定')

    def test_packets_from_other_modes_replays_and_unknown_names_are_ignored(self):
        f = external_fleet()
        f.ingest_position(sample(1, 2., 3., 0., 1000.), 100., 1000.)
        self.assertFalse(f.ingest_position(sample(1, 5., 5., 0., 1000.5, demo=False), 100.5, 1000.5))   # a real-mode packet in a demo
        self.assertFalse(f.ingest_position(sample(1, 5., 5., 0., 1000.), 100.4, 1000.4))                 # replay of the last packet
        self.assertFalse(f.ingest_position(sample(1, 5., 5., 0., 1002.), 100.6, 1000.6))                 # from the future
        self.assertFalse(f.ingest_position(sample(7, 5., 5., 0., 1000.7), 100.7, 1000.7))                # nobody's rigid body
        f.locate(1, 100.8)
        self.assertEqual(f.runtime[1].pose.x, 2.)
        self.assertEqual(sorted(f.external_seen), ['rb1', 'rb7'])            # unknown names stay visible for calibration

    def test_one_frame_jump_is_discarded_and_the_next_good_sample_is_used(self):
        f = external_fleet(external_ttl=.4)
        f.ingest_position(sample(1, 2., 3., 1., 1000.), 100., 1000.); self.assertTrue(f.locate(1, 100.))
        f.ingest_position(sample(1, 3.5, 3., 1., 1000.01), 100.01, 1000.01)          # 150 m/s for one frame
        for now in (100.01, 100.02, 100.03):
            self.assertTrue(f.locate(1, now))
            self.assertEqual((f.runtime[1].pose.x, f.runtime[1].pose.stamp), (2., 100.))
        self.assertEqual(f.runtime[1].external_dropped, 1)                            # counted once, not once per tick
        f.ingest_position(sample(1, 2.01, 3., 1., 1000.04), 100.04, 1000.04)
        self.assertTrue(f.locate(1, 100.04)); self.assertAlmostEqual(f.runtime[1].pose.x, 2.01)

    def test_a_sustained_jump_expires_and_only_compatible_samples_recover(self):
        f = external_fleet(external_ttl=.4)
        f.ingest_position(sample(1, 2., 3., 1., 1000.), 100., 1000.); self.assertTrue(f.locate(1, 100.))
        t, valid = 100., True
        while valid and t < 101.:                                   # the track has swapped to an object 4.5 m away
            t = round(t + .01, 2)
            f.ingest_position(sample(1, 6.5, 3., 1., 1000. + t - 100.), t, 1000. + t - 100.))
            valid = f.locate(1, t)
        self.assertEqual((t, f.runtime[1].reason, f.runtime[1].pose.x, f.runtime[1].external_dropped), (100.41, '外部定位数据过期', 2., 41))
        f.ingest_position(sample(1, 6.5, 3., 1., 1000.42), 100.42, 1000.42)         # still incompatible after the expiry
        self.assertFalse(f.locate(1, 100.42)); self.assertEqual(f.runtime[1].external_dropped, 42)
        f.ingest_position(sample(1, 2., 3., 1., 1000.43), 100.43, 1000.43)          # back where it was: accepted at once
        self.assertTrue(f.locate(1, 100.43))
        self.assertIs(f.runtime[1].course_reference, f.runtime[1].pose)              # the course restarts after the gap

    def test_a_small_sustained_shift_is_eventually_accepted(self):
        f = external_fleet()                                         # documents the known limit: 1.4 m is within 5 m/s x 0.5 s
        f.ingest_position(sample(1, 2., 3., 1., 1000.), 100., 1000.)
        for i in range(1, 41):
            t = round(100. + .01 * i, 3)
            f.ingest_position(sample(1, 3.4, 3., 1., 1000. + .01 * i), t, 1000. + .01 * i)
            self.assertTrue(f.locate(1, t))                           # never a moment without a usable position
        self.assertEqual(f.runtime[1].pose.x, 3.4); self.assertGreaterEqual(f.runtime[1].external_dropped, 27)

    def test_course_comes_from_displacement_and_the_gyro_keeps_it_turning(self):
        f = external_fleet(); v = f.mission.vehicles[0]
        for i in range(3):
            f.ingest_position(sample(1, 2. + .08 * i, 3., 1., 1000. + .1 * i), 100. + .1 * i, 1000. + .1 * i)
            f.locate(1, 100. + .1 * i)
        r = f.runtime[1]
        self.assertAlmostEqual(r.course, 0.); self.assertEqual(r.course_stamp, 100.2)
        frame = lambda seq: raw_imu_frame(v.mac, seq=seq, gyro_dps=(0., 0., 90.), mag_uT=(25., 0., -40.), acc_mg=(0, 0, 1000),
                                          alt_rel_m=0., alt_abs_m=45., temp_c=31.5, mount_deg=180.,
                                          armed=False, flying=True, mag_valid=True, baro_valid=True, imu_valid=True)
        f.ingest_radio(v.mac, frame(1), -45, 100.3, 1000.3)
        f.ingest_radio(v.mac, frame(2), -45, 100.35, 1000.35)
        self.assertAlmostEqual(r.course, math.radians(90.) * .05)        # 90°/s for the 50 ms between the two IMU frames
        self.assertEqual(r.course_stamp, 100.2)                         # the gyro turns the course, it does not refresh it

    def parked_external(self, **settings):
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
        with self.assertRaisesRegex(ValueError, '相差'): f.launch([1], 100.)
        self.assertFalse(r.launching or r.stick.takeoff)
        f.mission.external_agree = 0.
        self.assertEqual(f.preflight([1], 100.), [])                  # the operator switched the cross-check off
        f.mission.external_agree = 1.
        f.runtime[1].ranges.clear()
        self.assertEqual(f.preflight([1], 100.), [])                  # no UWB at all: external alone may fly

    def test_onboard_mode_is_untouched_by_external_packets(self):
        f = Fleet(demo_mission(), demo=True)
        self.assertTrue(f.ingest_position(sample(1, 2., 3., 0., 1000.), 100., 1000.))      # recorded (for calibration) but...
        self.assertFalse(f.locate(1, 100.)); self.assertEqual(f.runtime[1].reason, '等待新鲜气压计高度')
        self.assertIsNone(f.runtime[1].pose)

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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv_mac/bin/python -m unittest test_external -v`
Expected: 新 10 项 `AttributeError`（`ingest_position` 不存在，且外部模式下 `locate` 报「等待新鲜气压计高度」）。

- [ ] **Step 3: 实现 `flight.py`**

- import：`from external import JUMP_SPEED, accept_position, field_position`。
- `Runtime` 加三个字段；`Fleet.__init__` 加 `self.external_seen = {}`。
- `ingest_position`：先 `accept_position`（任何 `ValueError` → 返回 False）；有坐标时写入 `external_seen`（裁掉 5 秒前的名字，超过 100 个时删最旧的）；
  再找 `external_name == name` 的蝴蝶：`stamp <= r.external_wall` → 返回 False；否则记录样本（`valid` 为假 → `reason='动捕报告位置无效'`；
  否则 `field_position` 的 `ValueError` 写进 `reason`），返回 True。
- `locate`：`self.mission.position_source == 'external'` 时 `return self._locate_external(number, now)`，其余一行不动；
  原有航迹方向段落（从 `ref = r.course_reference` 到 `r.course = r.fusion.course`）抽成 `_course_from`，`locate` 里改为调用它。
- `_locate_external`，顺序固定：
  1. 未填刚体名 → `'未填写动捕刚体名'`；无样本或样本年龄不在 `0..external_ttl` → `'等待外部定位数据'` / `'外部定位数据过期'`；`field is None` → 样本的 `reason`。
  2. 样本还没评估过（`stamp != r.external_used_stamp`）才评估：记下 `external_used_stamp`；有上一个位置时算 `dt` 与三维位移，
     `dt <= 0` 或 `位移/dt > JUMP_SPEED` → `external_dropped += 1`、位置不动；否则 `dt > external_ttl` 时先把 `r.course_reference` 置空，再生成新 `Pose`
     （`z` 取 `max(0., z)`；上一个位置存在且 `0 < dt <= .5` 时速度取差分，否则为 0），`r.pose = pose`，调用 `self._course_from(r, pose, now, '外部定位')`，
     追加轨迹（与机载相同的 0.04 m 规则）。
  3. `r.pose` 为空或年龄不在 `0..external_ttl` → `'外部定位数据过期'`、返回 False；否则 `r.reason = ''`、返回 True。
- `external_disagreement`：不足三路新鲜测距、或没有新鲜气压高度、或 `r.pose` 为空 → None；`solve_xy` 抛错 → None；`gap <= external_agree` → None。
  `preflight` 的蝴蝶循环里，在 `inside_xy` 那一支之后加 `elif m.external_position and (gap := self.external_disagreement(n, now)): failures.append(gap)`。
- `tick` 末尾机间距离：两处 `m.range_ttl` 改为 `m.pose_ttl`。

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv_mac/bin/python -m unittest test_external test_station test_workbench -v`
Expected: `test_external` 共 20 项通过；原有 68 项全部通过。

---

### Task 4: `PositionLink` 与服务接线

**Files:**
- Modify: `links.py`（新增 `PositionLink`，不改 `HeightLink`）、`station_service.py`（`__init__`、`position_start`、`tick` 的事件分派、`close`）
- Test: `test_external.py`（追加 `ExternalLinkTests`）

**Interfaces:**
- Consumes: Task 2 的 `POSITION_PORT`；Task 3 的 `Fleet.ingest_position`。
- Produces: `links.PositionLink(port: int, events: queue.Queue)`——线程，属性 `port`（实际绑定的端口）；事件 `position_ready`（带 `port`）、`position`（带 `value` / `stamp` / `wall`）、`position_error`（带 `text`）。
  `StationService.position_link`（初始 None）、`StationService.position_start(port=POSITION_PORT) -> None`。

- [ ] **Step 1: 写失败测试**（追加到 `test_external.py`；import 加 `from station_service import StationService`）

```python
class ExternalLinkTests(unittest.TestCase):
    def wait(self, service, done, timeout=3.):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            service.tick(time.monotonic(), time.time())
            if done(): return
            time.sleep(.01)
        self.fail('timed out')

    def test_udp_positions_reach_the_fleet_through_the_service(self):
        m = demo_mission(); m.vehicles[0].external_name = '0001'
        s = StationService(mission=m, save_path=None)
        self.assertEqual(POSITION_PORT, 19104); self.assertIsNone(s.position_link)
        s.position_start(port=0); link = s.position_link
        s.position_start(port=0); self.assertIs(s.position_link, link)                 # starting twice is harmless
        self.wait(s, lambda: any('已监听' in e['text'] and e['source'] == '外部定位' for e in s.logs))
        self.assertTrue(1024 < link.port < 65536)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(json.dumps(dict(type='position', name='0001', frame='room', unit='m', x=2., y=3., z=.5,
                                        timestamp=time.time(), valid=True)).encode(), ('127.0.0.1', link.port))
            sock.sendto(b'not json', ('127.0.0.1', link.port))                          # junk is dropped
            sock.sendto(b'x' * 9000, ('127.0.0.1', link.port))                          # larger than the read buffer
        self.wait(s, lambda: s.fleet.runtime[1].external is not None)
        self.assertEqual(s.fleet.runtime[1].external['field'], (2., 3., .5))
        self.assertTrue(link.is_alive())
        s.close(); self.assertFalse(link.is_alive())

    def test_a_busy_port_is_reported_and_the_console_carries_on(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
            blocker.bind(('127.0.0.1', 0))
            s = StationService(save_path=None)
            s.position_start(port=blocker.getsockname()[1])
            self.wait(s, lambda: s.position_link is None)
        self.assertTrue(any(e['level'] == 'error' and e['source'] == '外部定位' for e in s.logs))
        s.tick(time.monotonic(), time.time())
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv_mac/bin/python -m unittest test_external ExternalLinkTests -v`
Expected: `AttributeError: 'StationService' object has no attribute 'position_start'`。

- [ ] **Step 3: 实现**

- `links.PositionLink(threading.Thread)`：`daemon=True`，名字 `'External position interface'`；绑定 `('127.0.0.1', port)` 后先发 `position_ready`（`port` 用 `sock.getsockname()[1]`），
  `recvfrom(8192)`，`json.loads` 失败或队列满则丢弃；`OSError` → `position_error`。与 `HeightLink` 平行，不改它。
- `station_service`：`import` 处加上 `PositionLink` 与 `POSITION_PORT`；`__init__` 里 `self.position_link = None`；
  `position_start`（已有在跑则直接返回）；`tick` 事件分派加三支——`position` → `self.fleet.ingest_position(e['value'], e['stamp'], e['wall'])`，
  `position_error` → `self.position_link = None` 并 `self.log(e['text'], 'error', '外部定位')`，
  `position_ready` → `self.log(f'外部定位接口已监听 127.0.0.1:{e["port"]}。', source='外部定位')`；`close` 里停掉它。

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv_mac/bin/python -m unittest test_external test_station test_workbench -v`
Expected: `test_external` 共 22 项通过；原有 68 项通过。

---

### Task 5: 界面——「外部定位」区、顶栏名称、过期判断

**Files:**
- Modify: `desktop.py`（顶栏、`_settings_page` 右栏、`refresh_settings`、`refresh`、新方法）、`qt_map.py`（三处 `min(m.range_ttl, m.height_ttl)`）、`distance_view.py:103`
- Test: `verify_workbench.py`（真实模式段加断言）

**Interfaces:**
- Consumes: Task 1 的任务字段；Task 2 的 `fit_calibration`、`POSITION_PORT`；Task 3 的 `Runtime.external` / `external_dropped`、`Fleet.external_seen`；Task 4 的 `StationService.position_link` / `position_start`。
- Produces（`Workbench` 的属性与方法）：
  - 顶栏：`self.position_badge`（外部模式显示 `f'定位：{external_vendor} 动捕 · 数据正常'`，任一只已填刚体名的蝴蝶没有新鲜外部位置时末尾为 `等待数据`；机载模式隐藏）。
  - 设置区控件：`position_source`（下拉，data 为 `'onboard'` / `'external'`）、`external_vendor`（`QLineEdit`，最长 40）、`external_ttl`（0.1..5，1 位小数）、`external_agree`（0..10，1 位小数）、
    `position_button`、`position_state`、`external_name_rows`（蝴蝶编号 → `QLineEdit`）、`ext_subject`（最近 5 秒见到的刚体名下拉）、
    `ext_points`（`'p00'` / `'px'` / `'py'` → `QLineEdit`，文本 `"x, y, z"`）、`ext_dx`、`ext_dy`、`ext_quality`、`ext_zero_vehicle`、`ext_zero_label`、`external_live`。
  - 方法：`position_help()`、`ext_capture(point: str)`、`ext_fit()`（只计算并显示质量，文案含 `直角偏差` 与 `比例偏差`）、`ext_swap()`、`ext_zero()`、`save_external()`。
  - `save_external()`：网关连接着 → `ValueError('请先断开网关，再修改外部定位设置。')`；刚体名去首尾空格后写入；三个读数全空 → `external_calib = {}`，
    否则必须都非空并过 `fit_calibration`；地面零点取「读取为地面」记下的值，没有则沿用原值，三个读数变了则为 0；校验通过才替换 `service.mission` / `service.fleet.mission` 并落盘。

- [ ] **Step 1: 写失败断言**

在 `verify_workbench.py` 第 38 行（`assert s.mission.arrival_height==.6 and ...`）之后、`s.register(...)` 之前插入（真实任务里至少有一只蝴蝶，断言都用第一只）：

```python
# 外部定位：设置区、三点标定、顶栏上的动捕名称
window.navigate(5);window.refresh()
assert window.position_source.currentData()=='onboard' and window.external_vendor.text()=='Vicon'
assert window.position_badge.isHidden()
number=s.mission.vehicles[0].number
window.position_source.setCurrentIndex(window.position_source.findData('external'));window.external_vendor.setText('Vicon 演示')
window.external_ttl.setValue(.3);window.external_agree.setValue(1.5);window.external_name_rows[number].setText('  rb-demo  ')
for key,text in (('p00','0, 0, 0'),('px','10000, 0, 0'),('py','0, 8000, 0')):window.ext_points[key].setText(text)
window.ext_dx.setValue(10.);window.ext_dy.setValue(8.)
window.ext_fit();assert '直角偏差' in window.ext_quality.text() and '比例偏差' in window.ext_quality.text()
window.save_external()
assert s.mission.position_source=='external' and s.mission.external_vendor=='Vicon 演示' and s.fleet.mission is s.mission
assert s.mission.vehicles[0].external_name=='rb-demo' and s.mission.external_ttl==.3 and s.mission.external_agree==1.5
assert s.mission.external_calib=={'p00':[0.,0.,0.],'px':[10000.,0.,0.],'py':[0.,8000.,0.],'dx':10.,'dy':8.,'zero':0.}
s.fleet.ingest_position(dict(type='position',name='rb-demo',frame='vicon',unit='mm',x=1500.,y=2400.,z=50.,timestamp=time.time(),valid=True),time.monotonic(),time.time())
pump(.1);window.refresh()
assert window.position_badge.text()=='定位：Vicon 演示 动捕 · 数据正常',window.position_badge.text()
assert 'X 1.50  Y 2.40  Z 0.05' in window.external_live.text(),window.external_live.text()
v=s.mission.vehicles[0]
assert window.map.parked(v) is not None and window.map.parked(v,time.monotonic()+.5) is None   # beyond external_ttl (0.3 s) the map stops trusting the pose
window.ext_zero_vehicle.setCurrentIndex(window.ext_zero_vehicle.findData(number));window.ext_zero()
assert '0.050' in window.ext_zero_label.text(),window.ext_zero_label.text()
window.save_external();assert abs(s.mission.external_calib['zero']-.05)<1e-9        # ground zero saved with the same three points
capture('settings-external.png')
window.ext_points['p00'].setText('');window.ext_points['px'].setText('');window.ext_points['py'].setText('')
window.position_source.setCurrentIndex(window.position_source.findData('onboard'));window.save_external()
assert s.mission.position_source=='onboard' and s.mission.external_calib=={} and s.mission.vehicles[0].external_name==''
window.refresh();assert window.position_badge.isHidden()
```

并在第 42 行（`f.link_ready=True;...;s.connected=True`）之后加：

```python
window.external_vendor.setText('不该保存');window.save_external()            # gateway connected: the section is read-only in effect
assert '断开网关' in window.banner.text() and s.mission.external_vendor=='Vicon'
```

- [ ] **Step 2: 跑确认失败**

Run: `.venv_mac/bin/python verify_workbench.py`
Expected: `AttributeError: 'Workbench' object has no attribute 'position_source'`。

- [ ] **Step 3: 实现**

- `qt_map.py`：三处 `min(m.range_ttl,m.height_ttl)` → `m.pose_ttl`；`distance_view.py:103` → `m.pose_table_ttl * 2.0`；`desktop.refresh` 的 `pose_ttl` → `s.mission.pose_table_ttl`。
- 顶栏：`self.top_status` 之后加 `self.position_badge`（`'status'` 样式，初始隐藏）。
- `_settings_page` 右栏气压计那一段之后加「外部定位」区：标题 `f'外部定位 · {vendor}'`（标题存为 `self.external_title`，`refresh` 里更新文字）；
  第一行来源 / 名称，第二行有效期 / 核对上限，第三行 UDP 按钮与状态，蝴蝶刚体名表格（车辆名单变化时重建，见 `refresh` 里机队下拉的写法），
  三点标定（提示文字写明「把被跟踪的物体**贴地**放到场地的三个角」）、地面归零一行、实时回传标签、主按钮「保存外部定位设置」。
- `refresh_settings` 末尾把任务里的值填进这些控件（读数文本用 `', '.join(f'{v:g}' for v in xyz)`；未标定则清空）。
- `refresh` 每轮更新：`position_state`（线程在跑 → `f'已监听 127.0.0.1:{link.port}'`，否则 `'未开启'`）、`external_title`、`position_badge`、`external_live`
  （每只蝴蝶一行：`名称（刚体名或"未填刚体名"） X .. Y .. Z .. m  N.NN s 前`，有原因或剔除计数时接在后面）、`ext_subject` 的选项。
- `ext_capture`：取 `fleet.external_seen[当前下拉名]` 的最新读数填进对应输入框（没有则提示「还没有读到这个刚体，请确认桥接程序在运行」）。
- `ext_fit`：三个文本按逗号解析成三个数，连同 `ext_dx` / `ext_dy` 交给 `fit_calibration`，显示 `f'直角偏差 {a:.2f}°   比例偏差 {b*100:.2f}%'`。
- `ext_swap`：交换 `px` / `py` 的文本与 `ext_dx` / `ext_dy` 的数值。`ext_zero`：所选蝴蝶有新鲜且有效的 `external['field']` 时记下它的 Z，显示 `f'地面零点 {z:.3f} m（保存后生效）'`。
- `position_help`：`QMessageBox.information` 列出报文格式和 `python vicon_bridge.py` 用法。

- [ ] **Step 4: 跑确认通过**

Run: `.venv_mac/bin/python verify_workbench.py && .venv_mac/bin/python -m unittest test_external test_station test_workbench`
Expected: 脚本无断言失败并生成 `artifacts/v2/settings-external.png`；90 项测试通过。

---

### Task 6: `vicon_bridge.py`——CGStream 桥接程序

**Files:**
- Create: `vicon_bridge.py`
- Test: `test_vicon_bridge.py`（新建）

**Interfaces:**
- Produces:
  - `read_packet(sock) -> list[tuple[int, bytes]]`（`[0x1a2b0001][u32 长度]` + 若干 `[对象ID][u32 长度][数据]`，小端；包头不对抛 `ValueError`，对端关闭抛 `ConnectionError`）。
  - `class Reader`（`u32()`、`i64()`、`f64(n)`、`char()`、`string()`）。
  - `object_enums(payload: bytes) -> list[int]`；`parse_subject_info(payload: bytes) -> (subject_id, name, [(parent_id, segment_id, segment_name)])`。
  - `class ViconClient(host, port=801)`：`connect()`（握手：读服务器类型清单 → 回需要的类型交集 → 发 `RequestFrame(streaming=true)`）、
    属性 `axis`（`'Z-up'` / `'Y-up'` / None）、`next_frame(timeout) -> list[dict]`（每项 `name` / `xyz` / `frame_id` / `quality`，超时返回 `[]`，断线抛 `ConnectionError`）、`close()`。
  - `make_packet(name, xyz, frame_id, demo, quality=None, axis=None, now=None) -> dict`；`send_packet(sock, target, packet)`。
  - `main(argv=None) -> int`，参数 `--host`（默认 `192.168.10.1`）、`--port`（801）、`--udp`（`127.0.0.1:19104`）、`--subjects`、`--demo`、`--seconds`（默认一直运行）、`--list`（列出刚体后退出）。

- [ ] **Step 1: 写失败测试**（`test_vicon_bridge.py`；此时模块不存在，import 即失败）

```python
import io, json, contextlib, socket, struct, threading, time, unittest
from vicon_bridge import ViconClient, make_packet, main, object_enums, read_packet, send_packet

OBJECTS = 0x1A2B0001


def enc_str(text): data = text.encode('utf-8'); return struct.pack('<I', len(data)) + data
def enc_obj(oid, data): return struct.pack('<II', oid, len(data)) + data
def enc_packet(*objects): body = b''.join(objects); return struct.pack('<II', OBJECTS, len(body)) + body


class FakeVicon(threading.Thread):
    """One-connection CGStream server: type list, then records what the client asks for, then N frames."""

    def __init__(self, frames):
        super().__init__(daemon=True); self.frames, self.received, self.port = frames, [], None

    def run(self):
        listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(1); listener.settimeout(5)
        self.port = listener.getsockname()[1]
        conn, _ = listener.accept()
        with conn, listener:
            conn.sendall(enc_packet(enc_obj(100001, struct.pack('<I', 5) + struct.pack('<5I', 1, 2, 5, 9, 40))))
            while True:
                head = self.read(conn, 8)
                if not head: return
                tag, length = struct.unpack('<II', head); body = self.read(conn, length)
                self.received.append((tag, body))
                if struct.unpack_from('<I', body, 0)[0] == 100002: break          # streaming requested
            for frame in range(1, self.frames + 1):
                segment = struct.pack('<I', 1) + struct.pack('<I', 1) + struct.pack('<3d', 10. * frame, 20., 30.)
                subject = (struct.pack('<I', 7) + enc_str('0001') + struct.pack('<I', 1)
                           + struct.pack('<II', 0, 1) + struct.pack('<6f', 0., 0., 0., 0., 0., 0.) + enc_str('0001')
                           + struct.pack('<I', 0) + struct.pack('<I', 0))
                conn.sendall(enc_packet(enc_obj(5, struct.pack('<I', frame)), enc_obj(2, subject), enc_obj(9, struct.pack('<I', 7) + segment),
                                        enc_obj(40, struct.pack('<I', 7) + struct.pack('<d', .98)), enc_obj(37, b'\x00')))

    @staticmethod
    def read(conn, n):
        data = b''
        while len(data) < n:
            chunk = conn.recv(n - len(data))
            if not chunk: return None
            data += chunk
        return data


class FakeSocket:
    def __init__(self, data): self.data = data
    def recv(self, n): chunk, self.data = self.data[:n], self.data[n:]; return chunk


# The 208 bytes the Vicon server at the hackathon pushed on connect, 2026-12-06.
GREETING = b'\x01\x00+\x1a\xc8\x00\x00\x00\xa1\x86\x01\x00\xc0\x00\x00\x00/\x00\x00\x00\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00\x00\x04\x00\x00\x00\x05\x00\x00\x00\x06\x00\x00\x00\x07\x00\x00\x00\x08\x00\x00\x00\t\x00\x00\x00\n\x00\x00\x00\x0b\x00\x00\x00\x0c\x00\x00\x00\r\x00\x00\x00\x0e\x00\x00\x00\x0f\x00\x00\x00\x10\x00\x00\x00\x11\x00\x00\x00\x12\x00\x00\x00\x13\x00\x00\x00\x14\x00\x00\x00\x16\x00\x00\x00\x17\x00\x00\x00\x19\x00\x00\x00\x1a\x00\x00\x00\x1b\x00\x00\x00\x1c\x00\x00\x00\x1d\x00\x00\x00\x1e\x00\x00\x00\x1f\x00\x00\x00 \x00\x00\x00!\x00\x00\x00"\x00\x00\x00$\x00\x00\x00%\x00\x00\x00&\x00\x00\x00\'\x00\x00\x00(\x00\x00\x00)\x00\x00\x00*\x00\x00\x00+\x00\x00\x00\x85\x03\x00\x00y\x05\x00\x00\xa5\x06\x00\x00am\x00\x00\xa3\x86\x01\x00\xa4\x86\x01\x00\xa7\x86\x01\x00'


class ViconBridgeTests(unittest.TestCase):
    def test_the_captured_server_greeting_decodes(self):
        objects = read_packet(FakeSocket(GREETING))
        self.assertEqual([oid for oid, _ in objects], [100001])
        types = object_enums(objects[0][1])
        self.assertEqual(len(types), 47)
        self.assertTrue({1, 2, 5, 9, 37, 40, 100004, 100007} <= set(types) and 100002 not in types)

    def test_handshake_and_frame_decoding_follow_the_wire_format(self):
        server = FakeVicon(frames=3); server.start()
        while server.port is None: time.sleep(.01)
        client = ViconClient('127.0.0.1', server.port); client.connect()
        self.assertEqual([struct.unpack_from('<I', body, 0)[0] for _, body in server.received], [100001, 100002])
        self.assertEqual(struct.unpack_from('<I', server.received[0][1], 8)[0], 5)      # the five types this server offers
        self.assertEqual(server.received[1][1][8:], b'\x01')                            # streaming = true
        frames = [client.next_frame(2.) for _ in range(3)]
        self.assertEqual(frames[0], [dict(name='0001', xyz=(10., 20., 30.), frame_id=1, quality=.98)])
        self.assertEqual(frames[2][0]['xyz'], (30., 20., 30.))
        self.assertEqual(client.axis, 'Z-up')
        with self.assertRaises(ConnectionError): client.next_frame(2.)
        client.close()

    def test_make_packet_round_trips_over_udp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(('127.0.0.1', 0))
            send_packet(sock, sock.getsockname(), make_packet('0001', (174.4, 2035.7, 323.6), 99, False, quality=.97, axis='Z-up', now=1234.5))
            got = json.loads(sock.recv(4096))
        self.assertEqual(got, dict(type='position', name='0001', frame='vicon', unit='mm', x=174.4, y=2035.7, z=323.6, timestamp=1234.5,
                                   valid=True, frame_id=99, demo=False, quality=.97, axis='Z-up'))

    def test_main_forwards_frames_to_udp_then_exits(self):
        server = FakeVicon(frames=4); server.start()
        while server.port is None: time.sleep(.01)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(('127.0.0.1', 0)); sock.settimeout(3.)
            code = main(['--host', '127.0.0.1', '--port', str(server.port), '--udp', f'127.0.0.1:{sock.getsockname()[1]}', '--seconds', '.3'])
            self.assertEqual(code, 0)
            got = [json.loads(sock.recv(4096)) for _ in range(4)]
        self.assertEqual([g['frame_id'] for g in got], [1, 2, 3, 4])

    def test_list_prints_the_subjects(self):
        server = FakeVicon(frames=1); server.start()
        while server.port is None: time.sleep(.01)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(['--host', '127.0.0.1', '--port', str(server.port), '--list']), 0)
        self.assertIn('0001', out.getvalue())
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv_mac/bin/python -m unittest test_vicon_bridge -v`
Expected: `ModuleNotFoundError: No module named 'vicon_bridge'`。

- [ ] **Step 3: 实现 `vicon_bridge.py`**（只用标准库；模块顶部用一段文档字符串写明协议出处：Vicon CGStream，MIT）

- 常量：`OBJECTS = 0x1A2B0001`、`OBJECT_ENUMS = 100001`、`REQUEST_FRAME = 100002`、`STREAM_INFO = 1`、`SUBJECT_INFO = 2`、`FRAME_INFO = 5`、`GLOBAL_SEGMENTS = 9`、`APPLICATION_INFO = 37`、`FRAME_RATE_INFO = 39`、`OBJECT_QUALITY = 40`；`WANTED = {SUBJECT_INFO, FRAME_INFO, GLOBAL_SEGMENTS, APPLICATION_INFO, OBJECT_QUALITY}`。
- 握手按 `ViconCGStreamClient` 的顺序：读一个包取 `ObjectEnums`；发 `ObjectEnums(服务器清单 ∩ WANTED)`（升序）；再单独发一个只含 `RequestFrame`、数据为 `b'\x01'` 的包。
- `SubjectInfo`：`u32 SubjectID`、字符串名、段向量（每项 `u32 父段`、`u32 段号`、6 个 float32 包围盒、字符串名）、标记点向量（`u32` + 字符串）、附着向量（两个 `u32`）。根段 = 父段为 0 的段，找不到取段号最小的。
- `GlobalSegments`：`u32 SubjectID` + 段向量（每项 `u32 段号`、3 个 double 平移、9 个 double 旋转）；只取根段的平移。
- `ObjectQuality`：`u32 SubjectID` + 1 个 double；`ApplicationInfo`：1 个字节，0 = Z 向上，1 = Y 向上；`FrameInfo`：`u32 FrameID`。
- `next_frame`：循环读包，攒齐一个 `FrameInfo` 周期内各刚体的 `(name, xyz, frame_id, quality)` 后返回；`socket.timeout` 返回 `[]`，对端关闭抛 `ConnectionError`。
- `main`：循环「连接 → 逐帧 `make_packet` + `send_packet`」，断线后等 0.5 秒重连直到 `--seconds` 到期；`--subjects` 之外的刚体不转发；`Ctrl+C` 返回 0。
  启动时打印一行服务器信息：帧率、坐标轴朝向、刚体名单。

- [ ] **Step 4: 跑测试确认通过，并对真实服务器做一次只读核对**

Run: `.venv_mac/bin/python -m unittest test_vicon_bridge -v`
Expected: 5 项通过。

Run: `.venv_mac/bin/python vicon_bridge.py --list`
Expected: 打印出 Vicon 服务器的帧率、`Z-up` 和刚体名单（例如 `AeroCopilot`、`0001`）。这是标准客户端的只读行为，与 `tmp/vicon_cgstream_probe.py` 相同。

---

### Task 7: 文档与全量回归

**Files:**
- Modify: `README.md`（新节「外部定位：动捕 XYZ 直接回传」、文件表两行）、`PRODUCT.md`（能力与约束各一条）

- [ ] **Step 1: 写文档**

- `README.md` 在「气压计高度接口」之后加一节，内容依次：这是什么（Vicon 动捕坐标直接当位置，控制台显示动捕公司名称）；怎么开（运行 `python vicon_bridge.py` → 控制台「场地与校准 → 外部定位」里开启 UDP 19104、填刚体名、三点标定、地面归零、选「外部 XYZ」、保存）；
  报文格式；规则四条（位置 / 航迹全用回传坐标；过期 / 无效 / 越界退出航线且不退回 UWB；起飞前与 UWB 核对；改参数要先断开网关）；已知局限（标记布局必须不同；位移 ≤ 5 m/s × 有效期的串位可能被接受；不是融合）。
  明确写「2026-12-06 只做了软件验证和与 Vicon 服务器的连通核对，还没有用外部定位飞过实机」。
- 文件表加 `external.py` / `vicon_bridge.py` 两行；`PRODUCT.md` 的 Capabilities 加「外部定位：动捕 XYZ 经本机 UDP 直接作为位置」和反目标各一条。

- [ ] **Step 2: 全量回归**

Run: `.venv_mac/bin/python -m unittest test_external test_vicon_bridge test_station test_workbench && .venv_mac/bin/python verify_workbench.py`
Expected: 全部通过（`test_station` + `test_workbench` 68 项不变）。

- [ ] **Step 3: 确认没有影响正在运行的控制台**

Run: `ls -la mission.local.json; lsof -c Python 2>/dev/null | grep -c "cu.usbserial"`（在 `butterfly_station/` 下）
Expected: `mission.local.json` 的修改时间不是本次改动期间（除了控制台自己保存的）；网关串口仍只被原来那个 `desktop.py` 进程占用。
