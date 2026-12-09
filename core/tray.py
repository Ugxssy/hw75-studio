# -*- coding: utf-8 -*-
"""系统托盘图标（纯 ctypes 实现，不依赖 pystray）。

实现方式：
  · 专用线程创建一个 message-only 窗口（HWND_MESSAGE）并跑自己的消息循环，
    避免干扰 Tk 的主循环。
  · `Shell_NotifyIconW(NIM_ADD)` 挂图标，回调消息 WM_TRAYICON 送到该窗口。
  · 左键显示主窗口；右键用 `TrackPopupMenu(TPM_RETURNCMD)` 在托盘线程里
    同步弹菜单并直接拿到命令，无需转发 WM_COMMAND。
  · 回调通过 queue 交给 Tk 线程消费（Tk 控件只能在主线程操作），
    由调用方用 `root.after()` 轮询 `poll()`。

用法：
    tray = TrayIcon("HW-75 Studio", on_show=..., on_exit=...)
    tray.show()
    ...
    def tick():
        tray.poll()          # 把托盘事件转给 Tk 线程
        root.after(80, tick)
    ...
    tray.remove()            # 真正退出前调用
"""
import ctypes
import os
import queue
import threading

from ctypes import wintypes

from . import paths

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

# ---- 常量 ----
WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x00000002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

NIIF_INFO = 0x00000001
IDI_APPLICATION = 32512
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
HWND_MESSAGE = ctypes.c_void_p(-3)   # message-only 窗口的父句柄
ERROR_CLASS_ALREADY_EXISTS = 1410

CMD_SHOW = 1
CMD_EXIT = 2


# --------------------------------------------------------------------------
# 结构体（必须先定义，后面 ctypes 声明要用）
# --------------------------------------------------------------------------
class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, ctypes.c_uint,
                             wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", ctypes.c_uint32),
        ("dwStateMask", ctypes.c_uint32),
        ("szInfo", ctypes.c_wchar * 256),
        ("uTimeoutOrVersion", ctypes.c_uint32),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", ctypes.c_uint32),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", ctypes.c_uint),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", ctypes.c_uint32),
        ("pt", POINT),
    ]


# --------------------------------------------------------------------------
# 64 位句柄返回值必须显式声明 restype，否则会被截断成 32 位
# --------------------------------------------------------------------------
_PTR = ctypes.c_void_p

user32.DefWindowProcW.restype = ctypes.c_longlong
user32.DefWindowProcW.argtypes = [wintypes.HWND, ctypes.c_uint,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [
    ctypes.c_uint32, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_uint32,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, _PTR]
user32.LoadIconW.restype = wintypes.HICON
user32.LoadIconW.argtypes = [wintypes.HINSTANCE, _PTR]
user32.LoadImageW.restype = wintypes.HICON
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR,
                              ctypes.c_uint, ctypes.c_int, ctypes.c_int,
                              ctypes.c_uint]
user32.DestroyIcon.restype = wintypes.BOOL
user32.DestroyIcon.argtypes = [wintypes.HICON]
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.CreatePopupMenu.argtypes = []
user32.DestroyMenu.restype = wintypes.BOOL
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.AppendMenuW.restype = wintypes.BOOL
user32.AppendMenuW.argtypes = [wintypes.HMENU, ctypes.c_uint,
                               ctypes.c_size_t, wintypes.LPCWSTR]
user32.TrackPopupMenu.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, ctypes.c_uint, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                  ctypes.c_void_p]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.RegisterClassW.restype = wintypes.ATOM
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint32,
                                      ctypes.POINTER(NOTIFYICONDATAW)]


class TrayIcon:
    """系统托盘图标。回调只入队，由 Tk 线程经 poll() 消费。"""

    def __init__(self, tip, on_show=None, on_exit=None):
        self.tip = tip or "HW-75 Studio"
        self.on_show = on_show
        self.on_exit = on_exit
        self._events = queue.Queue()
        self._hwnd = None
        self._thread = None
        self._ready = threading.Event()
        self._failed = None
        self._wndproc_ref = None      # 防止 ctypes 回调被 GC
        self._class_ref = None
        self._icon = None
        self._icon_owned = False      # True = 从 .ico 加载，退出时需 DestroyIcon
        self._added = False
        self._alive = False

    # ---------------------------------------------------------- 生命周期
    def show(self):
        """启动托盘线程（幂等）。返回 True 表示图标已挂上。"""
        if self._added:
            return True
        if self._thread is not None:
            return self._ready.is_set() and self._added
        self._alive = True
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="TrayIcon")
        self._thread.start()
        self._ready.wait(timeout=5.0)
        if self._failed:
            raise RuntimeError("托盘图标创建失败：%s" % self._failed)
        return self._added

    def remove(self):
        """删除托盘图标并结束托盘线程。"""
        self._alive = False
        hwnd = self._hwnd
        if hwnd:
            try:
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        t = self._thread
        self._thread = None
        if t and t.is_alive():
            t.join(timeout=2.0)
        self._added = False
        self._hwnd = None

    # ---------------------------------------------------------- 事件消费
    def poll(self):
        """在 Tk 线程调用：取出托盘事件并触发回调。返回事件名或 None。"""
        try:
            ev = self._events.get_nowait()
        except queue.Empty:
            return None
        if ev == "show" and self.on_show:
            try:
                self.on_show()
            except Exception:
                pass
        elif ev == "exit" and self.on_exit:
            try:
                self.on_exit()
            except Exception:
                pass
        return ev

    def balloon(self, title, text):
        """弹一条气泡提示（可选，失败静默）。"""
        if not (self._hwnd and self._added):
            return
        nid = self._nid()
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title
        nid.szInfo = text
        nid.dwInfoFlags = NIIF_INFO
        try:
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    # ---------------------------------------------------------- 内部
    def _nid(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._icon
        nid.szTip = self.tip
        return nid

    def _run(self):
        try:
            self._setup()
        except Exception as e:        # noqa: BLE001 — 让主线程拿到失败原因
            self._failed = e
            self._ready.set()
            return
        self._ready.set()
        msg = MSG()
        while self._alive:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:              # 0 = WM_QUIT, -1 = 错误
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        try:
            if self._added and self._hwnd:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid()))
                self._added = False
        except Exception:
            pass
        # 从 .ico 加载的图标句柄归本进程所有，用完释放
        if self._icon_owned and self._icon:
            try:
                user32.DestroyIcon(self._icon)
            except Exception:
                pass
            self._icon = None
            self._icon_owned = False

    @staticmethod
    def _icon_path():
        """键盘图样图标 assets/app_icon.ico（源码 / 打包环境均有效）。"""
        return paths.resource(os.path.join("assets", "app_icon.ico"))

    def _setup(self):
        # 托盘图标：键盘图样（加载失败则退回系统默认图标）
        icon_path = self._icon_path()
        h = None
        if os.path.isfile(icon_path):
            h = user32.LoadImageW(None, icon_path, IMAGE_ICON, 0, 0,
                                  LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if h:
            self._icon = h
            self._icon_owned = True
        else:
            self._icon = user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
            self._icon_owned = False

        @WNDPROC
        def wndproc(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_TRAYICON:
                    mouse = lparam & 0xFFFFFFFF
                    if mouse in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                        self._events.put("show")
                    elif mouse in (WM_RBUTTONUP, WM_CONTEXTMENU):
                        self._show_menu(hwnd)
                    return 0
                if msg == WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = wndproc      # 必须持有引用，否则回调可能被 GC

        cls = WNDCLASSW()
        cls.lpfnWndProc = wndproc
        cls.hInstance = kernel32.GetModuleHandleW(None)
        cls.lpszClassName = "HW75StudioTrayClass"
        user32.RegisterClassW(ctypes.byref(cls))   # 已注册时返回 0，可忽略

        hwnd = user32.CreateWindowExW(
            0, "HW75StudioTrayClass", "HW75StudioTray", 0,
            0, 0, 0, 0, HWND_MESSAGE, None, cls.hInstance, None)
        if not hwnd:
            raise ctypes.WinError()
        self._hwnd = hwnd

        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid())):
            raise ctypes.WinError()
        self._added = True

    def _show_menu(self, hwnd):
        """右键菜单（在托盘线程里同步执行）。"""
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            user32.AppendMenuW(hmenu, MF_STRING, CMD_SHOW,
                               "打开 HW-75 Studio")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, CMD_EXIT, "退出程序")
            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            # 必须先设前台窗口，否则菜单点外面不会自动关闭
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                pt.x, pt.y, 0, hwnd, None)
            if cmd == CMD_SHOW:
                self._events.put("show")
            elif cmd == CMD_EXIT:
                self._events.put("exit")
            # 消除「菜单不自动关闭」的已知系统问题
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        finally:
            user32.DestroyMenu(hmenu)
