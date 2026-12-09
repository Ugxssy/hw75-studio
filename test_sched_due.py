# -*- coding: utf-8 -*-
"""调度 due 路径回归：验证 page_dashboard NameError 修复。

复现原故障：调度到期 → _poll 消费 "due" → _submit 参数求值时
"自动刷新 %s…" % ", ".join(r) 抛 NameError → 任务未入队但 _pushing 已置 True
→ 推送按钮永久禁用 + 轮询链断裂 → 整页死锁。

断言修复后：
  1. _poll 消费 due 不抛异常，任务入队并启动 worker
  2. worker 成功结果被消费，_sched_done 执行，状态全部归位
  3. worker 失败结果被消费，_sched_error 执行，状态全部归位
  4. 全程轮询链走到底（_polling 归 False，无异常截断）
"""
import sys
import time
import traceback

sys.path.insert(0, ".")

from core.console import setup_console

setup_console()

import tkinter as tk

errors = []


def check(cond, msg):
    if cond:
        print("[OK]", msg)
    else:
        errors.append(msg)
        print("[FAIL]", msg)


def main():
    root = tk.Tk()
    root.geometry("1180x760")
    root.title("sched due regression")

    from ui.app import App
    app = App(root)
    app.pack(fill="both", expand=True)
    app.show("dashboard")
    page = app.pages["dashboard"]

    # —— mock：不依赖真机的假推送任务 ——
    mode = {"fail": False}

    def fake_job(regions=None, t=None):
        regs = list(regions or ["hw", "clock"])

        def job():
            time.sleep(0.3)  # 拉开两阶段，让中间态可断言
            if mode["fail"]:
                raise RuntimeError("simulated usb error")
            return {"pushed": regs, "errors": [], "sysinfo": None}

        return job

    page._make_push_job = fake_job

    # —— 第 1 轮：成功路径 ——
    page._q.put(("due", ["hw", "clock"], None, None))
    try:
        page._poll()
        check(True, "_poll 消费 due 未抛异常（原 NameError 复现点）")
    except Exception:
        traceback.print_exc()
        errors.append("_poll 抛出异常")
        root.destroy()
        sys.exit(1)

    check(page._pushing is True, "due 后 _pushing=True")
    check(page._busy is True, "任务已启动（_busy=True）")
    check(len(page._jobs) == 0, "jobs 已被消费")

    # 等 worker 把结果投回队列
    for _ in range(50):
        time.sleep(0.1)
        if not page._q.empty():
            break
    check(not page._q.empty(), "worker 结果已回到队列")

    try:
        page._poll()
        check(True, "_poll 消费 ok 结果未抛异常")
    except Exception:
        traceback.print_exc()
        errors.append("_poll(ok) 抛出异常")

    check(page._pushing is False, "成功后 _pushing 归位 False")
    check(page._busy is False, "成功后 _busy 归位 False")
    check(page.btn_push["state"] == "normal", "推送按钮恢复可用")
    check(page._push_counts.get("hw", 0) == 1 and
          page._push_counts.get("clock", 0) == 1,
          "push_counts 统计 hw/clock 各 1 次")
    check(page._polling is False, "轮询链走到底（_polling=False，未被截断）")

    # —— 第 2 轮：失败路径（worker 抛异常 → _sched_error 归位）——
    mode["fail"] = True
    page._q.put(("due", ["hw"], None, None))
    try:
        page._poll()
        check(True, "_poll 消费 due（失败场景）未抛异常")
    except Exception:
        traceback.print_exc()
        errors.append("_poll(fail due) 抛出异常")

    for _ in range(50):
        time.sleep(0.1)
        if not page._q.empty():
            break

    try:
        page._poll()
        check(True, "_poll 消费 err 结果未抛异常")
    except Exception:
        traceback.print_exc()
        errors.append("_poll(err) 抛出异常")

    check(page._pushing is False, "失败后 _pushing 归位 False")
    check(page.btn_push["state"] == "normal", "失败后推送按钮恢复可用")
    check(page._fail_count == 1, "失败计数 _fail_count=1")

    # —— 收尾 ——
    try:
        app.shutdown()
    except Exception:
        traceback.print_exc()
        errors.append("shutdown 异常")
    root.destroy()

    if errors:
        print("\n===== FAILURES =====")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print("\nSCHED DUE REGRESSION: PASS")


if __name__ == "__main__":
    main()
