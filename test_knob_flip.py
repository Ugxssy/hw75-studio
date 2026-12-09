# -*- coding: utf-8 -*-
"""旋钮翻页（电脑侧）测试。

  · 纯逻辑：RotationTracker 的累计 / 反转 / 抖动 / ±2π 跳变
  · 假客户端：KnobFlipper 的启停、静默模式校验、暂停恢复、还原配置
  · 真机（可选）：demo 静默模式往返 + 电机角度可读

用法：
    python test_knob_flip.py            # 逻辑 + 假客户端
    python test_knob_flip.py --device   # 追加真机往返（会短暂让旋钮停止发按键）
"""
import math
import sys
import time

sys.path.insert(0, ".")

from core.console import setup_console
from core import knob_flip as KF

setup_console()

FAILED = []


def check(name, fn):
    try:
        fn()
        print("  ✓ %s" % name)
    except Exception as e:  # noqa: BLE001
        FAILED.append((name, e))
        print("  ✗ %s -> %s: %s" % (name, type(e).__name__, e))


# ------------------------------------------------------------------ 纯逻辑
def t_tracker_basic():
    t = KF.RotationTracker(step_deg=30.0)
    t.reset(0.0)
    got = [t.feed(math.radians(a)) for a in (10, 20, 31, 40)]
    assert got == [0, 0, 1, 0], got


def t_tracker_jitter():
    t = KF.RotationTracker(step_deg=30.0)
    t.reset(0.0)
    for a in (10, 5, 12, 6, 14, 7, 15, 8, 20, 11):
        assert t.feed(math.radians(a)) == 0


def t_tracker_reverse():
    t = KF.RotationTracker(step_deg=30.0)
    t.reset(0.0)
    assert t.feed(math.radians(-35)) == -1
    t = KF.RotationTracker(step_deg=30.0, invert=True)
    t.reset(0.0)
    assert t.feed(math.radians(-35)) == 1


def t_tracker_wrap():
    t = KF.RotationTracker(step_deg=30.0)
    t.reset(0.0)
    assert t.feed(KF.TWO_PI) == 0
    assert t.feed(KF.TWO_PI + math.radians(5)) == 0
    assert t.feed(KF.TWO_PI + math.radians(35)) == 1


def t_tracker_no_burst():
    t = KF.RotationTracker(step_deg=30.0)
    t.reset(0.0)
    assert t.feed(math.radians(150)) == 1
    assert abs(t.accumulated) <= t.step + 1e-9


def t_tracker_deadband():
    t = KF.RotationTracker(step_deg=1.0)
    t.reset(0.0)
    for _ in range(200):
        assert t.feed(0.0001) == 0


# ------------------------------------------------------------------ 假客户端
class FakeClient:
    """模拟 usb_comm：记录调用，按脚本吐出角度。"""

    def __init__(self, demo_ok=True, angles=None):
        self.demo_ok = demo_ok
        self.angles = list(angles or [])
        self.calls = []
        self._demo = False
        self._mode = 2
        self._i = 0
        self.prefs = [
            {"layer_id": 0, "layer_name": "音量", "active": True, "mode": 2,
             "ppr": 35, "torque_limit": 2.0},
            {"layer_id": 2, "layer_name": "窗口", "active": True, "mode": 3,
             "ppr": 24, "torque_limit": 1.5},
            {"layer_id": 4, "layer_name": "左右", "active": False, "mode": 2,
             "ppr": 24, "torque_limit": 0.3},
        ]

    def get_knob_config(self):
        self.calls.append("get_cfg")
        return {"demo": self._demo, "mode": self._mode,
                "prefs": [dict(p) for p in self.prefs]}

    def set_knob_config(self, demo, mode):
        self.calls.append(("set_cfg", demo, mode))
        self._demo = bool(demo) and self.demo_ok
        if demo:
            self._mode = mode
        else:
            self._mode = KF.KNOB_ENCODER
        return {"demo": self._demo, "mode": self._mode}

    def update_knob_pref(self, layer_id, active, mode=None, ppr=None,
                         torque=None):
        self.calls.append(("pref", layer_id, active, mode, ppr, torque))
        return {"layer_id": layer_id, "active": active}

    def get_motor_state(self):
        self.calls.append("motor")
        if self._i < len(self.angles):
            a = self.angles[self._i]
            self._i += 1
        else:
            a = self.angles[-1] if self.angles else 0.0
        return {"current_angle": a, "current_velocity": 0.0}


def t_flipper_start_stop():
    steps = []
    c = FakeClient(angles=[0.0])
    f = KF.KnobFlipper(lambda d: steps.append(d), client_factory=lambda: c)
    f.start(step_deg=30.0, poll_hz=200.0)
    assert f.running
    time.sleep(0.15)
    f.stop()
    assert not f.running
    # 启动必须先开静默模式；停止必须还原
    assert ("set_cfg", True, 2) in c.calls, c.calls
    assert ("set_cfg", False, 0) in c.calls, c.calls
    # 只回写 active 的层
    pref_layers = [x[1] for x in c.calls if isinstance(x, tuple)
                   and x[0] == "pref"]
    assert pref_layers == [0, 2], pref_layers


def t_flipper_steps():
    steps = []
    # 每次轮询 +40°：第一格在第 1 个样本触发
    angles = [math.radians(a) for a in (0, 40, 80, 120, 160)]
    c = FakeClient(angles=angles)
    f = KF.KnobFlipper(lambda d: steps.append(d), client_factory=lambda: c)
    f.start(step_deg=30.0, poll_hz=400.0)
    time.sleep(0.25)
    f.stop()
    assert steps and all(s == 1 for s in steps), steps
    assert f.steps == len(steps)


def t_flipper_demo_rejected():
    c = FakeClient(demo_ok=False, angles=[0.0])
    f = KF.KnobFlipper(lambda d: None, client_factory=lambda: c)
    try:
        f.start()
    except KF.KnobFlipError as e:
        assert "静默模式" in str(e)
    else:
        raise AssertionError("未拒绝未进入静默模式的设备")
    assert not f.running


def t_flipper_pause_resume():
    steps = []
    # 前 30 个样本保持不动，避免与 start() 后的首次轮询竞态
    angles = [0.0] * 30 + [math.radians(40)]
    c = FakeClient(angles=angles)
    f = KF.KnobFlipper(lambda d: steps.append(d), client_factory=lambda: c)
    f.start(step_deg=30.0, poll_hz=400.0)
    f.pause()
    time.sleep(0.15)
    assert not steps, steps
    f.resume()
    time.sleep(0.15)
    f.stop()
    # 恢复后首样本只做基线，不应凭空产生步进
    assert not steps, steps


def t_flipper_error_retry():
    errs = []

    class Flaky(FakeClient):
        def __init__(self):
            super().__init__(angles=[0.0])
            self.n = 0

        def get_motor_state(self):
            self.n += 1
            if self.n > 1 and self.n <= 3:   # 基线读完之后再开始失败
                raise RuntimeError("HID 读取失败")
            return super().get_motor_state()

    c = Flaky()
    f = KF.KnobFlipper(lambda d: None, on_error=errs.append,
                       client_factory=lambda: c)
    f.start(poll_hz=200.0)
    time.sleep(1.2)
    assert f.running
    assert errs and "HID" in errs[0], errs
    assert c.n > 3, c.n
    f.stop()


# ------------------------------------------------------------------ 真机
def t_device_roundtrip():
    from core.usbcomm import get_client

    c = get_client()
    before = c.get_knob_config()
    f = KF.KnobFlipper(lambda d: None)
    try:
        f.start(step_deg=30.0, poll_hz=40.0)
        assert f.running
        cfg = c.get_knob_config()
        assert cfg["demo"] is True, cfg
        # 静默模式下电机角度仍可读
        a0 = c.get_motor_state()["current_angle"]
        time.sleep(0.4)
        a1 = c.get_motor_state()["current_angle"]
        assert isinstance(a0, float) and isinstance(a1, float)
        print("      静默模式 demo=%s mode=%s  角度 %.3f → %.3f rad"
              % (cfg["demo"], cfg["mode"], a0, a1))
    finally:
        f.stop()

    after = get_client().get_knob_config()
    assert after["demo"] is False, after
    for p0, p1 in zip(before["prefs"], after["prefs"]):
        assert p0["mode"] == p1["mode"], (p0, p1)
        assert p0["ppr"] == p1["ppr"], (p0, p1)
        assert abs(p0["torque_limit"] - p1["torque_limit"]) < 1e-3, (p0, p1)
    print("      已还原：demo=%s，各层 mode/ppr/torque 与启动前一致"
          % after["demo"])


def main():
    print("旋钮翻页 · 纯逻辑")
    for n, f in (("累计满一格触发一次", t_tracker_basic),
                 ("来回抖动不误触发", t_tracker_jitter),
                 ("逆时针 / invert 对调", t_tracker_reverse),
                 ("±2π 跳变被归一化", t_tracker_wrap),
                 ("单次采样最多一格", t_tracker_no_burst),
                 ("死区内噪声忽略", t_tracker_deadband)):
        check(n, f)

    print("旋钮翻页 · 假客户端")
    for n, f in (("启动开静默、停止还原各层", t_flipper_start_stop),
                 ("角度累计产生方向步进", t_flipper_steps),
                 ("未进静默模式时拒绝启动", t_flipper_demo_rejected),
                 ("暂停期间不累计、恢复重置基线", t_flipper_pause_resume),
                 ("读取失败自动重试", t_flipper_error_retry)):
        check(n, f)

    if "--device" in sys.argv:
        print("旋钮翻页 · 真机")
        check("静默模式往返 + 配置还原", t_device_roundtrip)

    if FAILED:
        print("\n%d 项失败" % len(FAILED))
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
