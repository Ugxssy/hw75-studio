# -*- coding: utf-8 -*-
"""并发 USB 回归测试：自动刷新真机推送 × Dynamic 页 USB 活动（历史崩溃场景）。

复刻 16:14 用户点击 Dynamic 页触发的并发：dashboard 调度推送（worker）
与 dynamic 页连接检查/数据加载（get_client 健康检查 + request）同时跑 15s。

背景：健康检查方法名写错（get_manufacturer 不存在）导致每次 get_client
都误判句柄失效、关了重开，且异常路径裸 close 与在途 request() 并发关
同一 HID 句柄 → 进程级堆损坏（0xC0000374/0xC0000005，延迟暴露）。
本测试在真机连接下运行，连续多次通过方为有效。

用法：python3.9 test_concurrent_usb.py
"""
import faulthandler
import sys
import time

import tkinter as tk

faulthandler.enable(file=sys.stderr, all_threads=True)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = tk.Tk()
    root.geometry("1180x760")

    from ui.app import App
    app = App(root)
    app.pack(fill="both", expand=True)

    # 等设备就绪（最多 8s）
    page = None
    for _ in range(80):
        root.update()
        time.sleep(0.1)
        p = app.pages.get("dashboard")
        if p is not None and p._require_device(silent=True):
            page = p
            break
    print("device:", "OK" if page else "NOT-READY", flush=True)
    if page is None:
        print("ABORT: device not ready", flush=True)
        app.shutdown()
        root.destroy()
        return 2

    # 打开 Dynamic 页（触发 _check_connection/_load_all 一连串 USB request）
    app.show("dynamic")
    print("dynamic page shown", flush=True)

    # 两页并发活动 15s：dashboard 自动刷新推送 × dynamic 页 2s 自动检查
    t0 = time.time()
    n = 0
    while time.time() - t0 < 15.0:
        root.update()
        time.sleep(0.05)
        n += 1
    print("alive after 15s, updates=%d" % n, flush=True)
    print("push counts:", dict(page._push_counts), flush=True)

    app.shutdown()
    root.destroy()
    print("CONCURRENT USB VERIFY: PASS", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
