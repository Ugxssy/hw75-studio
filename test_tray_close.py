# -*- coding: utf-8 -*-
"""关闭转后台行为测试：启动程序 → 发 WM_CLOSE → 验证窗口隐藏但进程仍存活。

用法：
  python3.9 test_tray_close.py                # 源码模式（启动 main.py）
  python3.9 test_tray_close.py <exe路径>       # 打包模式（启动 exe）
退出码 0 = 通过。
"""
import ctypes
import os
import subprocess
import sys
import time

sys.path.insert(0, ".")

from core.console import setup_console

setup_console()

from ctypes import wintypes

user32 = ctypes.windll.user32
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint,
                                wintypes.WPARAM, wintypes.LPARAM]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.FindWindowExW.restype = wintypes.HWND
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND,
                                 wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.SendMessageW.argtypes = [wintypes.HWND, ctypes.c_uint,
                                wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = ctypes.c_longlong
user32.LoadIconW.restype = wintypes.HICON
user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
if hasattr(user32, "GetClassLongPtrW"):
    user32.GetClassLongPtrW.restype = ctypes.c_size_t
    user32.GetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]

HWND_MESSAGE = ctypes.c_void_p(-3)

TITLE = "HW-75 Studio v1.10.2 · 瀚文75 控制中心"
WM_GETICON = 0x007F
ICON_BIG = 1
GCLP_HICON = -14
IDI_APPLICATION = 32512


def window_uses_custom_icon(hwnd):
    """窗口图标是否已换成自定义图（与系统默认应用图标句柄不同）。"""
    h = user32.SendMessageW(hwnd, WM_GETICON, ICON_BIG, 0)
    if not h and hasattr(user32, "GetClassLongPtrW"):
        h = user32.GetClassLongPtrW(hwnd, GCLP_HICON)
    default = user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
    return bool(h) and h != default


def stop_process(proc):
    """结束被测进程（打包运行时是「引导父进程 + 实际子进程」两层）。"""
    try:
        import psutil
        procs = [psutil.Process(proc.pid)]
        for p in list(procs):
            try:
                procs += p.children(recursive=True)
            except Exception:
                pass
        # 先子后父，避免引导进程先死留下孤儿
        for p in reversed(procs):
            try:
                p.terminate()
            except Exception:
                pass
        _, alive = psutil.wait_procs(procs, timeout=5)
        for p in alive:
            try:
                p.kill()
            except Exception:
                pass
        return
    except Exception:
        pass
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()


def main():
    if len(sys.argv) > 1:
        target = os.path.abspath(sys.argv[1])
        proc = subprocess.Popen([target], cwd=os.path.dirname(target))
    else:
        proc = subprocess.Popen([sys.executable, "main.py"], cwd=".")
    print("started pid", proc.pid)
    ok = True
    hwnd = None
    try:
        # 1) 等窗口出现（打包首启需解包，多等一会）
        for _ in range(80):
            time.sleep(0.5)
            hwnd = user32.FindWindowW(None, TITLE)
            if hwnd:
                break
        if not hwnd:
            print("FAIL: 主窗口未出现（标题应为 %r）" % TITLE)
            return 1
        print("[OK] 窗口出现: hwnd=0x%X visible=%d"
              % (hwnd, user32.IsWindowVisible(hwnd)))

        # 2) 窗口图标应为键盘图样（非系统默认图标）
        if window_uses_custom_icon(hwnd):
            print("[OK] 窗口图标 = 自定义键盘图样")
        else:
            print("FAIL: 窗口图标仍是系统默认图标")
            ok = False

        # 2) 发 WM_CLOSE → 应触发 WM_DELETE_WINDOW 协议（隐藏而非销毁）
        user32.PostMessageW(hwnd, 0x0010, 0, 0)
        time.sleep(1.5)

        # 3) 窗口应已不可见，但进程仍存活
        still_window = user32.IsWindow(hwnd)
        visible = user32.IsWindowVisible(hwnd)
        alive = proc.poll() is None
        print("after WM_CLOSE: IsWindow=%d IsWindowVisible=%d proc_alive=%d"
              % (still_window, visible, alive))
        if visible:
            print("FAIL: 关闭后窗口仍可见")
            ok = False
        if not alive:
            print("FAIL: 关闭后进程已退出（应保持后台运行）")
            ok = False
        else:
            print("[OK] 窗口已隐藏，进程仍在后台运行")

        # 4) 隐藏后窗口句柄仍在（withdraw 不销毁 HWND）
        if still_window:
            print("[OK] HWND 保留（withdraw，非 destroy），可再次显示")

        # 5) 模拟托盘左键 → 应把窗口恢复显示
        time.sleep(0.5)
        tray_hwnd = user32.FindWindowExW(HWND_MESSAGE, None,
                                         "HW75StudioTrayClass",
                                         "HW75StudioTray")
        if not tray_hwnd:
            print("FAIL: 未找到托盘消息窗口（图标可能没挂上）")
            ok = False
        else:
            print("[OK] 托盘消息窗口 hwnd=0x%X" % tray_hwnd)
            # WM_TRAYICON + lParam = WM_LBUTTONUP → 托盘线程入队 show
            user32.PostMessageW(tray_hwnd, 0x8001, 1, 0x0202)
            restored = False
            for _ in range(30):
                time.sleep(0.2)
                if user32.IsWindowVisible(hwnd):
                    restored = True
                    break
            if restored:
                print("[OK] 托盘左键后窗口已恢复显示")
            else:
                print("FAIL: 托盘左键后窗口未恢复")
                ok = False
    finally:
        stop_process(proc)
    print("TRAY CLOSE TEST:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
