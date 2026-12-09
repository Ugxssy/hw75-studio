# -*- coding: utf-8 -*-
"""「打开软件即自动刷新」回归测试（不需要真机）。

场景：
  1. App 启动 ~400ms 后自动预建仪表盘页并尝试静默启动；
     无设备时不弹任何对话框（warn/confirm 计数=0），转入 _auto_pending 等待
  2. 设备就绪回调 on_device_ready → 自动开始调度
  3. on_hide 不停止调度（自动刷新跨页面常驻）
  4. silent 启动且天气未配置 → 不弹 confirm，weather 被剔除出启用快照
  5. 用户手动停止 → 清除 pending，设备回调不再拉起
  6. 连续 3 次失败 → 自动停止但保留 pending，设备重连可自动恢复

用法：python3.9 test_auto_refresh.py
"""
import sys
import time
import traceback

import tkinter as tk

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

errors = []


def check(name, fn):
    try:
        fn()
        print("[OK]", name)
    except Exception:
        errors.append((name, traceback.format_exc()))
        print("[FAIL]", name)


def make_fake_push(page):
    """把推送任务换成假 job，避免调度线程 due 后真的访问设备。"""
    page._make_push_job = lambda regions=None, t=None: (
        lambda: {"pushed": [], "errors": []})


def main():
    import ui.page_dashboard as PD
    from ui.app import App

    # ---------- patch：无设备 + 对话框计数 ----------
    orig = {
        "get_client": PD.get_client,
        "warn": PD.WUI.warn,
        "confirm": PD.WUI.confirm,
        "error": PD.WUI.error,
        "read_config": PD.W.read_config,
    }
    dialogs = {"warn": 0, "confirm": 0, "error": 0}
    state = {"device": False, "weather_cfg": False}

    def fake_get_client():
        if not state["device"]:
            raise PD.UsbCommError("模拟：设备未连接")
        return object()

    def fake_read_config(path=None):
        if state["weather_cfg"]:
            return {"key": "k", "location": "101010100", "city_name": "北京",
                    "exists": True}
        return {"key": "", "location": "", "city_name": "", "exists": False}

    PD.get_client = fake_get_client
    PD.WUI.warn = lambda *a, **k: dialogs.__setitem__("warn", dialogs["warn"] + 1)
    PD.WUI.confirm = lambda *a, **k: (dialogs.__setitem__(
        "confirm", dialogs["confirm"] + 1), False)[1]
    PD.WUI.error = lambda *a, **k: dialogs.__setitem__(
        "error", dialogs["error"] + 1)
    PD.W.read_config = fake_read_config

    root = tk.Tk()
    root.geometry("1180x760")
    app = None
    try:
        app = App(root)
        app.pack(fill="both", expand=True)

        # ---- 场景 1：App 启动后自动预建仪表盘页并静默启动 ----
        def t_app_auto_pending():
            # 等待 App.__init__ 里 after(400) 触发
            end = time.time() + 1.5
            while time.time() < end and "dashboard" not in app.pages:
                root.update()
                time.sleep(0.02)
            assert "dashboard" in app.pages, "仪表盘页未被自动预建"
            page = app.pages["dashboard"]
            assert page._auto_pending is True, "无设备应转入等待"
            assert page._sched_running is False, "无设备不应启动调度"
            assert dialogs["warn"] == 0, "silent 路径不得弹 warn（%d）" % dialogs["warn"]
            assert dialogs["confirm"] == 0, "silent 路径不得弹 confirm"
            assert dialogs["error"] == 0, "silent 路径不得弹 error"

        check("1. 启动自动预建 + 无设备静默等待（零弹窗）", t_app_auto_pending)

        page = app.pages["dashboard"]

        # ---- 场景 2：设备就绪回调 → 自动启动 ----
        def t_device_ready_starts():
            state["device"] = True
            make_fake_push(page)
            page.on_device_ready()
            assert page._sched_running is True, "设备就绪应自动启动调度"
            assert page._auto_pending is False, "启动后应清除等待标记"
            page.stop_scheduler()

        check("2. 设备就绪回调自动启动", t_device_ready_starts)

        # ---- 场景 3：on_hide 不停止调度 ----
        def t_on_hide_keeps_running():
            state["device"] = True
            make_fake_push(page)
            assert page.start_scheduler(silent=True), "启动失败"
            assert page._sched_running
            page.on_hide()                       # 离开页面
            assert page._sched_running, "on_hide 不得停止调度"
            app.show("dashboard")                # 真实切页路径
            app.show("home")
            assert page._sched_running, "真实切页后调度应仍在运行"
            page.stop_scheduler()

        check("3. 离开页面/切页后调度保持运行", t_on_hide_keeps_running)

        # ---- 场景 4：silent + 天气未配置 → 不弹窗且剔除天气区 ----
        def t_silent_weather_skipped():
            state["device"] = True
            state["weather_cfg"] = False
            make_fake_push(page)
            before = dialogs["confirm"]
            # 上一场景手动停过：清掉「用户已停」标记，本场景只验证 silent 路径
            page._user_stopped = False
            assert page.try_auto_start() is True, "silent 启动应成功"
            assert dialogs["confirm"] == before, "silent 不得弹天气 confirm"
            # 启动线程的 enabled 快照里 weather 应被剔除
            t = page._sched_thread
            # 参数：(intervals, enabled[, pages_iv])——第 2/3 屏刷新间隔为新增项
            assert t is not None and len(t._args) >= 2, "调度线程参数异常"
            enabled = t._args[1]
            assert enabled.get("weather") is False, \
                "天气未配置时应从快照剔除: %r" % enabled.get("weather")
            assert enabled.get("clock") is True, "时钟区应保持启用"
            page.stop_scheduler()

        check("4. silent 天气未配置：零弹窗 + 剔除天气区", t_silent_weather_skipped)

        # ---- 场景 5：手动停止清除 pending ----
        def t_manual_stop_clears_pending():
            page._auto_pending = True
            page.stop_scheduler()                # 用户手动停止
            assert page._auto_pending is False, "手动停止应清除等待标记"
            state["device"] = True
            page.on_device_ready()               # 设备回调
            assert page._sched_running is False, "手动停止后不得被设备回调拉起"
            page.stop_scheduler()

        check("5. 手动停止后不再自动拉起", t_manual_stop_clears_pending)

        # ---- 场景 6：连续 3 次失败 → 停止但保留 pending，可自动恢复 ----
        def t_fail_keeps_pending_and_recovers():
            state["device"] = True
            make_fake_push(page)
            assert page.start_scheduler(silent=True)
            page._fail_count = 0
            page._sched_error("模拟失败 1", ["clock"])
            page._sched_error("模拟失败 2", ["clock"])
            assert page._sched_running, "2 次失败不应停止"
            page._sched_error("模拟失败 3", ["clock"])
            assert page._sched_running is False, "3 次失败应自动停止"
            assert page._auto_pending is True, "失败停止应保留自动恢复标记"
            # 设备（重新）就绪 → 自动恢复
            page.on_device_ready()
            assert page._sched_running is True, "设备恢复后应自动重启调度"
            page.stop_scheduler()

        check("6. 三连败自动停止 + 设备恢复自动重启", t_fail_keeps_pending_and_recovers)

    finally:
        try:
            if app is not None:
                app.shutdown()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
        # 还原 patch
        PD.get_client = orig["get_client"]
        PD.WUI.warn = orig["warn"]
        PD.WUI.confirm = orig["confirm"]
        PD.WUI.error = orig["error"]
        PD.W.read_config = orig["read_config"]

    print("-" * 50)
    if errors:
        for name, tb in errors:
            print("FAIL:", name)
            print(tb)
        print("auto refresh tests: FAIL (%d)" % len(errors))
        return 1
    print("auto refresh tests: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
