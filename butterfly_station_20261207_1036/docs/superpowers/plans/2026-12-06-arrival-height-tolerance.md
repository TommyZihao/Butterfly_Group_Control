# 到点高度容差可调 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把写死的到点高度容差 0.25 m 改成任务级参数 `arrival_height`，默认 1.0 m，可在“场地与校准”页修改并保存。

**Architecture:** 与“到点半径”同级的 `Mission` 字段；界面和持久化复用 `desktop.py` 里 `scene_fields` 的按名统一处理；引导处只替换比较的右值。

**Tech Stack:** Python 3.9（CLT）、PySide6 6.10.3、`unittest`、offscreen Qt 验证脚本 `verify_workbench.py`。

**Spec:** `docs/superpowers/specs/2026-12-06-arrival-height-tolerance-design.md`

## Global Constraints

- 默认值 `1.0`；参数必须是有限正数。
- 降落点判定不变：只看水平距离。
- 高度舵量算法不变（0.1 m 死区、爬升增益）。
- 界面输入范围 0.1–5 m。
- 项目没有 git：不提交；每个任务以“测试通过”收尾。所有路径相对 `butterfly_station/`。

## Review Focus

1. 手改任务文件把容差写成 0、负数或 NaN → `validate()` 拒绝（Task 1 的测试）。
2. 旧任务文件没有这个字段 → 按 1.0 加载（Task 1 的测试）。
3. 容差很大（如 5 m）→ 中途点只看水平位置，属预期；最后一点仍按水平距离开始降落（Task 2 的测试）。
4. 文件里的容差小于界面下限 0.1 → 输入框显示并被钳到 0.1，再次保存时写回 0.1（可接受，不另测）。
5. 容差被改成非法值后点起飞 → `preflight()` 开头的 `mission.validate()` 已拦截（Task 1 的校验覆盖，不另测）。

---

### Task 1: `Mission.arrival_height`

**Files:**
- Modify: `model.py`（`Mission` 数据类字段 + `validate()` 的“有限正数”键列表）
- Test: `test_station.py`（`MissionTests`）

**Interfaces:**
- Produces: `Mission.arrival_height: float = 1.0`；`Mission.validate()` 对它做有限正数检查。

- [x] **Step 1: 写失败测试**（加到 `MissionTests`）

```python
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
```

- [x] **Step 2: 确认失败**：`.venv_mac/bin/python -m unittest test_station.MissionTests.test_arrival_height_tolerance_defaults_to_one_metre_and_survives_old_files` → `AttributeError: no attribute 'arrival_height'`
- [x] **Step 3: 实现**：`Mission` 加字段 `arrival_height: float = 1.0`（紧跟 `arrival_radius`）；`validate()` 的键元组加入 `'arrival_height'`
- [x] **Step 4: 确认通过**，并跑 `test_station test_workbench` 全套

### Task 2: 引导使用 `m.arrival_height`

**Files:**
- Modify: `flight.py`（`Fleet._guidance` 里的 `<= 0.25`）
- Test: `test_station.py`（`FlightTests`，用现有 `parked()` 辅助函数）

**Interfaces:**
- Consumes: `Mission.arrival_height`（Task 1）

- [x] **Step 1: 写失败测试**（加到 `FlightTests`）

```python
    def test_waypoint_counts_as_reached_within_the_arrival_height_tolerance(self):
        route = [Waypoint(2., 1., 1.5), Waypoint(2., 3., 1.5), Waypoint(2., 5., 1.5)]
        f, r = self.parked(route)
        f.launch([1], 100.)
        r.flying, r.course, r.course_stamp = True, 0., 100.
        f.tick(100.05)
        r.pose = Pose(2., 1., .9, 100.1)                # right over waypoint 1, 0.6 m under its height
        f.tick(100.11)
        self.assertEqual(r.waypoint, 1)                 # default 1.0 m: within reach, move on
        f, r = self.parked(route)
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
```

- [x] **Step 2: 确认失败**：同上命令运行该用例 → 第一个断言失败（`waypoint` 仍是 0）
- [x] **Step 3: 实现**：`_guidance` 中 `if near and abs(target.z-p.z) <= 0.25:` → `<= m.arrival_height`
- [x] **Step 4: 确认通过**，并跑全套

### Task 3: “场地与校准”页输入框 + README

**Files:**
- Modify: `desktop.py`（`_settings_page` 的 `specs` 列表）
- Modify: `README.md`（场地输入清单、航线执行说明）
- Test: `verify_workbench.py`（开头真实模式段）

**Interfaces:**
- Consumes: `Mission.arrival_height`；现有 `scene_fields` / `apply_scene()` / `refresh_settings()` 的按名处理

- [x] **Step 1: 写失败断言**（加在真实模式段 `s.save_path=None` 之后、`s.register(...)` 之前）

```python
window.navigate(5);window.refresh()
assert window.scene_fields['arrival_height'].value()==1.0,window.scene_fields['arrival_height'].value()   # new scene field, mission default
window.scene_fields['arrival_height'].setValue(.6);window.apply_scene()
assert s.mission.arrival_height==.6 and s.fleet.mission.arrival_height==.6
```

- [x] **Step 2: 确认失败**：`.venv_mac/bin/python verify_workbench.py` → 退出码 1，`errors` 里是 `KeyError: 'arrival_height'`
- [x] **Step 3: 实现**：`specs` 追加 `('arrival_height','到点高度容差 / m',5,3,0)`；README 两处各补一句
- [x] **Step 4: 确认通过**：`verify_workbench.py` 输出 `passed: true`
- [x] **Step 5: 全量回归**：`test_station test_workbench`、`test_mac_launcher`、`py_compile`
