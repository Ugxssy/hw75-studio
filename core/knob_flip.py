# -*- coding: utf-8 -*-
"""旋钮翻页（电脑侧代翻）。

为什么需要它
------------
Dynamic 模块固件里：
  · 墨水屏没有页缓存（``eink_app.c`` 收到图直接 ``display_write``），
    ``EinkImage.id`` 只被原样回显，设备端同一时刻只有一张图；
  · 旋钮是 ZMK sensor，各层 ``sensor-bindings`` 只会向电脑发按键
    （音量 / 滚轮 / Alt+Tab / 方向键），固件里没有 knob → eink 的通路；
  · 模块上的两个按键绑定 ``&lvkp LV_KEY_PREV/NEXT``，只喂 OLED 小屏上的
    LVGL 菜单，电脑完全看不到。
所以「用旋钮翻页」只能由电脑代劳：

实现方式
--------
1. 打开固件的 **demo 模式**（``KNOB_SET_CONFIG`` 且 ``demo=true``）——
   ``knob_app_set_demo(true)`` 内部调用 ``knob_set_encoder_report(false)``，
   旋钮线程不再提交 sensor 事件，**旋钮不再向电脑发任何按键**，
   但电机与手感 profile 照常工作（``knob_set_mode`` 仍按请求设置）。
2. 本模块以 ~40Hz 轮询 ``MOTOR_GET_STATE`` 的 ``current_angle``，
   累计角度满「每格角度」就回调一次方向（+1 / -1）。
3. 调用方据此把上一页 / 下一页整屏推送到墨水屏。

关闭时恢复 ``demo=false``，并按启动时快照回写各层手感配置
（只有当前激活层会真正生效，见 ``knob_app_set_pref``）。

角度说明：``motor_inspect`` 返回的 ``current_angle`` 来自
``encoder_get_full_angle``（圈数累加，不回绕），但 ``knob_set_mode`` 会调用
``motor_reset_rotation_count``，切换模式瞬间可能出现 ±2π 跳变，
因此累计前统一做 (−π, π] 回绕归一化。
"""
import math
import threading
import time

from core.usbcomm import get_client

# KnobConfig.Mode
KNOB_DISABLE = 0
KNOB_ENCODER = 2

# 低于该弧度（约 0.23°）的抖动视为噪声，不计入累计
DEFAULT_DEADBAND = 0.004

TWO_PI = 2.0 * math.pi


def wrap_delta(d):
    """把角度差归一化到 (−π, π]，消除 ±2π 跳变。"""
    while d > math.pi:
        d -= TWO_PI
    while d < -math.pi:
        d += TWO_PI
    return d


class RotationTracker:
    """纯逻辑：喂入角度样本，输出方向步进（不碰设备，便于单测）。

    · 方向反转时清零累计（防止来回抖动被算成两格）；
    · 满一格即触发一次，并把余量留在累计里；
    · ``invert=True`` 时顺/逆时针对调。
    """

    def __init__(self, step_deg=30.0, invert=False, deadband=DEFAULT_DEADBAND):
        self.step = max(math.radians(1.0), math.radians(float(step_deg)))
        self.invert = bool(invert)
        self.deadband = float(deadband)
        self._last = None
        self._acc = 0.0

    def reset(self, angle=None):
        """重置基线（angle=None 表示下一个样本只做基线、不产生步进）。"""
        self._last = angle
        self._acc = 0.0

    @property
    def accumulated(self):
        return self._acc

    def feed(self, angle):
        """喂入一个角度样本，返回 +1 / -1 / 0。"""
        if self._last is None:
            self._last = angle
            return 0
        d = wrap_delta(angle - self._last)
        self._last = angle
        if abs(d) < self.deadband:
            return 0
        if self._acc and (d > 0) != (self._acc > 0):
            self._acc = 0.0
        self._acc += d
        if abs(self._acc) < self.step:
            return 0
        direction = 1 if self._acc > 0 else -1
        self._acc -= direction * self.step
        # 余量钳制：一次采样最多触发一格，避免连发
        self._acc = max(-self.step, min(self.step, self._acc))
        return -direction if self.invert else direction


class KnobFlipError(Exception):
    """旋钮翻页不可用（设备未连接 / 固件未进入静默模式等）。"""


class KnobFlipper:
    """轮询电机角度 → 回调方向步进。

    on_step(direction) 在**轮询线程**里调用，调用方需自行切回 UI 线程。
    on_error(msg) 同样在轮询线程里调用（做了限流，不会刷屏）。
    """

    def __init__(self, on_step, on_error=None, client_factory=get_client):
        self._on_step = on_step
        self._on_error = on_error
        self._factory = client_factory

        self._thread = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._need_resync = False
        self._client = None
        self._tracker = RotationTracker()
        self._prefs = []
        self._poll_hz = 40.0
        self._err_count = 0
        self._last_err = ""
        self.steps = 0

    # ---------------------------------------------------------------- 状态
    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive())

    @property
    def last_error(self):
        return self._last_err

    def configure(self, step_deg=None, invert=None):
        """运行中调整每格角度 / 方向（下一格生效）。"""
        if step_deg is not None:
            self._tracker.step = max(math.radians(1.0),
                                     math.radians(float(step_deg)))
        if invert is not None:
            self._tracker.invert = bool(invert)

    def pause(self):
        """推送期间暂停轮询（避免抢 USB，也避免推送期间继续累计）。"""
        self._paused.set()

    def resume(self):
        """恢复轮询并重置角度基线（丢弃暂停期间的位移）。"""
        self._need_resync = True
        self._paused.clear()

    # ---------------------------------------------------------------- 启停
    def start(self, step_deg=30.0, invert=False, poll_hz=40.0):
        if self.running:
            return
        try:
            client = self._factory()
        except Exception as e:
            raise KnobFlipError("Dynamic 模块未连接：%s" % e)

        snap = client.get_knob_config()
        self._prefs = [dict(p) for p in snap.get("prefs") or []]
        # DISABLE 下电机不工作、旋钮自由空转；翻页需要手感，统一用编码器模式
        mode = snap.get("mode") or KNOB_ENCODER
        if mode == KNOB_DISABLE:
            mode = KNOB_ENCODER
        client.set_knob_config(True, mode)
        chk = client.get_knob_config()
        if not chk.get("demo"):
            raise KnobFlipError("模块未进入静默模式（电机可能尚未校准），"
                                "旋钮翻页暂不可用")
        self._client = client

        self._tracker = RotationTracker(step_deg=step_deg, invert=invert)
        st = client.get_motor_state()
        self._tracker.reset(st.get("current_angle"))

        self._poll_hz = max(5.0, min(120.0, float(poll_hz)))
        self._err_count = 0
        self._last_err = ""
        self.steps = 0
        self._stop.clear()
        self._paused.clear()
        self._need_resync = False
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="KnobFlipper")
        self._thread.start()

    def stop(self):
        """停止轮询并把旋钮还原成正常发按键的状态。"""
        self._stop.set()
        t = self._thread
        self._thread = None
        if t and t.is_alive():
            t.join(timeout=2.0)
        self._restore()

    def _restore(self):
        client, self._client = self._client, None
        if client is None:
            try:
                client = self._factory()
            except Exception:
                return
        try:
            client.set_knob_config(False, 0)
        except Exception:
            pass
        # demo=false 会把模式强制成 ENCODER；按快照回写各层配置，
        # 只有当前激活层真正生效（knob_app_set_pref 内部判断）
        for p in self._prefs:
            if not p.get("active"):
                continue
            try:
                client.update_knob_pref(p.get("layer_id", 0), True,
                                        mode=p.get("mode"),
                                        ppr=p.get("ppr"),
                                        torque=p.get("torque_limit"))
            except Exception:
                pass

    # ---------------------------------------------------------------- 轮询
    def _emit_error(self, msg):
        self._err_count += 1
        self._last_err = msg
        if self._on_error and (self._err_count == 1 or self._err_count % 20 == 0):
            try:
                self._on_error(msg)
            except Exception:
                pass

    def _loop(self):
        interval = 1.0 / self._poll_hz
        while not self._stop.is_set():
            if self._paused.is_set():
                self._need_resync = True
                self._stop.wait(0.05)
                continue
            try:
                if self._client is None:
                    self._client = self._factory()
                st = self._client.get_motor_state()
            except Exception as e:  # noqa: BLE001 — 断线/句柄失效都重试
                self._client = None
                self._emit_error("%s: %s" % (type(e).__name__, e))
                self._stop.wait(0.5)
                continue

            angle = st.get("current_angle")
            if angle is None:
                self._stop.wait(interval)
                continue
            if self._need_resync:
                self._tracker.reset(angle)
                self._need_resync = False
            else:
                d = self._tracker.feed(angle)
                if d:
                    self.steps += 1
                    try:
                        self._on_step(d)
                    except Exception:
                        pass
            self._stop.wait(interval)


# ---------------------------------------------------------------- 自检
def _selftest():
    import math as _m

    # 1) 归一化
    assert abs(wrap_delta(_m.pi * 3) - _m.pi) < 1e-9
    assert abs(wrap_delta(-_m.pi * 3) + _m.pi) < 1e-9
    assert abs(wrap_delta(0.2) - 0.2) < 1e-12

    # 2) 顺时针满一格触发一次，余量保留
    t = RotationTracker(step_deg=30.0)
    t.reset(0.0)
    got = [t.feed(_m.radians(a)) for a in (10, 20, 31, 40)]
    assert got == [0, 0, 1, 0], got

    # 3) 抖动不误触发（方向反转清零）
    t = RotationTracker(step_deg=30.0)
    t.reset(0.0)
    seq = [10, 5, 12, 6, 14, 7, 15, 8]
    assert not any(t.feed(_m.radians(a)) for a in seq)

    # 4) 逆时针触发 -1；invert 对调
    t = RotationTracker(step_deg=30.0)
    t.reset(0.0)
    assert t.feed(_m.radians(-35)) == -1
    t = RotationTracker(step_deg=30.0, invert=True)
    t.reset(0.0)
    assert t.feed(_m.radians(-35)) == 1

    # 5) ±2π 跳变不产生步进
    t = RotationTracker(step_deg=30.0)
    t.reset(0.0)
    assert t.feed(TWO_PI) == 0
    assert t.feed(TWO_PI + _m.radians(5)) == 0

    # 6) 单次采样最多一格（快速甩动不连发）
    t = RotationTracker(step_deg=30.0)
    t.reset(0.0)
    assert t.feed(_m.radians(150)) == 1
    assert abs(t.accumulated) <= t.step + 1e-9

    print("knob_flip selftest OK")


if __name__ == "__main__":
    from core.console import setup_console

    setup_console()
    _selftest()
