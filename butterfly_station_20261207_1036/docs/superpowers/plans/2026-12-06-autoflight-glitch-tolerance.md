# 自动飞行容错（短暂异常不中止）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 自动飞行中，链路/状态回传、下行回执、定位（含航迹方向）短暂变坏时不再立刻转“人工接管”，恢复后接着飞原航线。

**Architecture:** 只改 `flight.py`：三个自动阶段共用的两道检查和各阶段开头的“定位无效”分支，从“一拍即退”改成“先记下变坏时刻，超过时限才退”。`Runtime` 增加一个记录各项变坏时刻的字典，恢复或退出时清空。

**Tech Stack:** Python 3.9，标准库 `unittest`；界面验证脚本 `verify_workbench.py`。

**Spec:** `docs/superpowers/specs/2026-12-06-autoflight-glitch-tolerance-design.md`

## Global Constraints

- `LINK_GRACE = 3.0` 秒、`DELIVERY_GRACE = 3.0` 秒、`POSITION_GRACE = 2.0` 秒（`flight.py` 模块常量）。
- 定位类容忍期间摇杆为 `2048 / 2048`；链路、回执类容忍期间阶段照常执行。
- 越界、机间距离过近、起飞 20 秒超时、降落 30 秒超时保持立即退出。
- 解锁、“连接所选蝴蝶”、起飞前检查用到的 `online()` 不改。
- 超时退出的原因文字必须包含“超过 N 秒”。
- 项目没有 git：改动前已把 `flight.py`、`README.md`、`test_station.py` 备份到 `artifacts/20261206_before_glitch_tolerance/`。

## Review Focus

- 容忍计时在条件恢复后必须清零，下一次变坏重新计时（测试：两次各 1 秒的中断之间恢复 1 秒，航线不退出）。
- 容忍不能跨阶段沿用：退出（`pause`）时清空计时（测试：退出后再次启动，计时不残留）。
- 仿真模式同样走链路容忍（测试：`test_launch_exits_when_the_radio_beacon_goes_stale` 改写后覆盖）。
- 降落阶段定位短暂无效时摇杆回中、不继续给下降舵（测试：降落中定位坏 1 秒，`ry == 2048`，恢复后继续下降）。
- 起飞阶段的 20 秒计时不因容忍而延长（测试：起飞中定位坏 1 秒后恢复，超过 20 秒仍按超时退出）。

---

### Task 1: 测试先行——把旧行为的断言改成新行为，并补齐新场景

**Files:**
- Modify: `test_station.py`（`FlightTests`）

**Interfaces:**
- Produces: 测试里用到的只有 `Fleet`、`demo_mission`、`Simulator`、`Stick`、`Pose`，以及新常量 `flight.LINK_GRACE` / `DELIVERY_GRACE` / `POSITION_GRACE`。

- [ ] **Step 1: 改写 `test_launch_exits_when_the_radio_beacon_goes_stale`**
  信标过期后 2 秒内 `running` 仍为真；持续超过 `LINK_GRACE` 后 `running` 为假、摇杆回中、`armed` 保持、原因含“状态回传”和“超过”。
- [ ] **Step 2: 改写 `test_real_guidance_exits_when_radio_downlink_fails`**
  连续失败后 2.9 秒内 `running` 仍为真；超过 `DELIVERY_GRACE` 后退出，原因含“下行”和“超过”。
- [ ] **Step 3: 新增 `test_route_holds_through_a_short_position_dropout_and_resumes`**
  航线中定位坏 1 秒：`running` 保持、`rx == ry == 2048`；恢复后 `rx != 2048`（朝目标转向）、航点不变。
- [ ] **Step 4: 新增 `test_route_exits_after_position_stays_invalid`**
  定位坏超过 `POSITION_GRACE`：退出，原因含“超过 2 秒”。
- [ ] **Step 5: 新增 `test_grace_timer_resets_when_the_condition_recovers`**
  坏 1 秒、好 1 秒、再坏 1 秒：始终不退出。
- [ ] **Step 6: 新增 `test_short_gateway_link_loss_does_not_end_the_route`**
  `link_ready` 为假 2 秒：不退出；超过 `LINK_GRACE`：退出，原因含“控制链路”和“超过”。
- [ ] **Step 7: 新增 `test_boundary_and_separation_still_exit_immediately`**
  坐标出界当拍退出；两只飞行中距离小于 `min_separation` 当拍都退出。
- [ ] **Step 8: 新增 `test_landing_holds_level_through_a_short_position_dropout`**
  降落中定位坏 1 秒：`ry == 2048`、`landing` 保持；恢复后继续给下降舵。
- [ ] **Step 9: 运行 `python -m unittest test_station -v`，确认新测试失败、其余通过**

### Task 2: 实现

**Files:**
- Modify: `flight.py`

**Interfaces:**
- Produces: `Fleet._ride_out(v, r, key, bad, now, limit, what) -> bool`（True = 阶段可以继续）；`Fleet._blind(v, r, now, reason) -> bool`（True = 回中直飞等待中）；`Runtime.grace_since: dict`。

- [ ] **Step 1: 加三个常量**（与 `LAUNCH_TIMEOUT` 并列）
- [ ] **Step 2: `Runtime` 增加 `grace_since`；`pause()` 里清空它**
- [ ] **Step 3: 实现 `_ride_out()`**：条件好则清计时返回 True；变坏则记下首次时刻并写一条 `note`，在时限内返回 True。
- [ ] **Step 4: 实现 `_blind()`**：调用 `_ride_out`，期间摇杆回中。
- [ ] **Step 5: `tick()` 的两道共用检查改用 `_ride_out`，超时原因文字带时限**
- [ ] **Step 6: `_launching` / `_guidance` / `_landing` 开头的无效分支改为“先 `_blind`，超时才退出”；有效路径清掉定位计时**
- [ ] **Step 7: 运行 `python -m unittest test_station test_workbench -v`，全部通过**

### Task 3: 文档与整体验证

**Files:**
- Modify: `README.md`（“航线执行”一节末尾关于退出条件的那条）

- [ ] **Step 1: 更新 README 那一条说明**
- [ ] **Step 2: 运行 `verify_workbench.py`，输出 `passed: true`、退出码 0**
- [ ] **Step 3: 重跑单元测试与 `py_compile`**
