# -*- coding: utf-8 -*-
"""键盘引擎：WH_KEYBOARD_LL 低级钩子 + SendInput 注入 + 规则（改键/宏）执行。

三个消费方：
  1. 按键测试页   —— add_listener 订阅原始按键事件
  2. 改键引擎     —— set_rules 安装规则，钩子线程内拦截/替换
  3. 宏录制/回放  —— record() 采集序列，replay() 用 SendInput 回放

线程模型：钩子必须活在带消息循环的独立线程；监听回调也在该线程执行，
UI 侧用 after() 转主线程。
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading
import time

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# ---- 64 位句柄类型声明（否则高位截断 → 错误 126 等）----
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wt.DWORD
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p,
                                     wt.HMODULE, wt.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                  wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_long
user32.GetMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.UINT, wt.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
user32.SendInput.argtypes = [wt.UINT, ctypes.c_void_p, ctypes.c_int]
user32.SendInput.restype = wt.UINT
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = wt.BOOL

# ---- 常量 ----
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
LLKHF_EXTENDED = 0x01
LLKHF_INJECTED = 0x10
LLKHF_ALTDOWN = 0x20

INPUT_KEYBOARD = 0
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001

# 需要扩展键标志的 VK（右修饰键/导航键等）
_EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,  # PgUp PgDn End Home 方向
    0x2D, 0x2E,  # Insert Delete
    0x5B, 0x5C,  # LWin RWin
    0xA3, 0xA5,  # RCtrl RAlt
    0x6A, 0x6D, 0x6E, 0x6F,  # 小键盘 * - + /
    0xBA, 0xBB, 0xBC, 0xBD, 0xBE, 0xBF,  # OEM 键在部分布局需扩展（保守不加）
}


class KBDLLSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD),
                ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class INPUT(ctypes.Structure):
    """必须与 Win32 INPUT 布局一致（64 位下 40 字节），否则 SendInput 静默失败。"""
    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT),
                    ("hi", HARDWAREINPUT)]

    _fields_ = [("type", wt.DWORD), ("union", _U)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int, wt.WPARAM, wt.LPARAM)

# ---- VK 显示名 ----
VK_NAMES = {
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x10: "Shift", 0x11: "Ctrl",
    0x12: "Alt", 0x13: "Pause", 0x14: "CapsLk", 0x1B: "Esc", 0x20: "Space",
    0x21: "PgUp", 0x22: "PgDn", 0x23: "End", 0x24: "Home", 0x25: "←",
    0x26: "↑", 0x27: "→", 0x28: "↓", 0x2C: "PrtSc", 0x2D: "Ins", 0x2E: "Del",
    0x5B: "LWin", 0x5C: "RWin", 0x5D: "Menu",
    0x90: "NumLk", 0x91: "ScrLk",
    0xA0: "LShift", 0xA1: "RShift", 0xA2: "LCtrl", 0xA3: "RCtrl",
    0xA4: "LAlt", 0xA5: "RAlt",
    0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/",
    0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'",
    # 媒体键（Fn 组合键经固件转为 Consumer Page → Windows 映射为这些 VK）
    0xAD: "静音", 0xAE: "音量-", 0xAF: "音量+",
    0xB0: "下一曲", 0xB1: "上一曲", 0xB2: "停止", 0xB3: "播放/暂停",
    0xE8: "亮度-", 0xE9: "亮度+",
    0xF1: "F1", 0xF2: "F2", 0xF3: "F3", 0xF4: "F4", 0xF5: "F5", 0xF6: "F6",
    0xF7: "F7", 0xF8: "F8", 0xF9: "F9", 0xFA: "F10", 0xFB: "F11", 0xFC: "F12",
}
for _i, _c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
    VK_NAMES[0x41 + _i] = _c
for _i in range(10):
    VK_NAMES[0x30 + _i] = str(_i)
    VK_NAMES[0x60 + _i] = "Num" + str(_i)


def vk_name(vk):
    if vk in VK_NAMES:
        return VK_NAMES[vk]
    if 0x70 <= vk <= 0x87:
        return "F%d" % (vk - 0x6F)
    return "VK_%02X" % vk


# ---- 进程名（作用域匹配用，带缓存） ----
_proc_cache = {"pid": -1, "name": "", "t": 0.0}


def foreground_process():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    now = time.time()
    if _proc_cache["pid"] == pid.value and now - _proc_cache["t"] < 0.4:
        return _proc_cache["name"]
    name = ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if h:
        buf = ctypes.create_unicode_buffer(260)
        size = wt.DWORD(260)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            name = os.path.basename(buf.value)
        kernel32.CloseHandle(h)
    _proc_cache.update(pid=pid.value, name=name, t=now)
    return name


_inject_mode = None  # None=未探测, "sendinput", "keybd", "none"
_probe_lock = threading.Lock()


def _send_input_raw(events):
    if not events:
        return 0
    arr = (INPUT * len(events))()
    for i, (vk, down) in enumerate(events):
        flags = 0 if down else KEYEVENTF_KEYUP
        if vk in _EXTENDED_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY
        arr[i].type = INPUT_KEYBOARD
        arr[i].union.ki = KEYBDINPUT(vk, 0, flags, 0, 0)
    return user32.SendInput(len(events), ctypes.byref(arr), ctypes.sizeof(INPUT))


def _keybd_raw(events):
    for vk, down in events:
        user32.keybd_event(vk, 0, 0 if down else KEYEVENTF_KEYUP, 0)


def _probe_injection():
    """探测可用的注入通道（幂等，加锁防并发重复探测）。

    某些环境（沙箱/安全软件）下 SendInput 返回成功但输入并未真正进入系统，
    此时回退到 keybd_event（同样会置 LLKHF_INJECTED 标志）。
    """
    global _inject_mode
    if _inject_mode:
        return _inject_mode
    with _probe_lock:
        if _inject_mode:
            return _inject_mode
        VK = 0x5F  # VK_SLEEP，正常不会被按住
        try:
            _send_input_raw([(VK, True)])
            time.sleep(0.06)
            ok = bool(user32.GetAsyncKeyState(VK) & 0x8000)
            _send_input_raw([(VK, False)])
            if ok:
                _inject_mode = "sendinput"
                return _inject_mode
        except Exception:
            pass
        try:
            _keybd_raw([(VK, True)])
            time.sleep(0.06)
            ok = bool(user32.GetAsyncKeyState(VK) & 0x8000)
            _keybd_raw([(VK, False)])
            _inject_mode = "keybd" if ok else "none"
        except Exception:
            _inject_mode = "none"
        time.sleep(0.05)
        return _inject_mode


def send_keys(events):
    """events: [(vk, down_bool), ...] 顺序注入。返回成功注入数量。"""
    if not events:
        return 0
    mode = _probe_injection()
    try:
        if mode == "sendinput":
            return _send_input_raw(events)
        if mode == "keybd":
            _keybd_raw(events)
            return len(events)
    except Exception:
        pass
    return 0


def tap_key(vk, hold_ms=12):
    send_keys([(vk, True), (vk, False)])


# ---- 规则 ----
class Rule:
    """一条改键/宏规则。

    action 类型:
      {"type": "key",  "vk": int}                 替换为另一键
      {"type": "block"}                            禁用该键
      {"type": "seq",  "events": [(vk, down, delay_ms), ...]}  执行宏
    scope: "global" 或 "app:xxx.exe"
    """

    def __init__(self, vk, action, scope="global", enabled=True, name=""):
        self.vk = vk
        self.action = action
        self.scope = scope
        self.enabled = enabled
        self.name = name

    def matches_app(self, proc):
        if self.scope == "global":
            return True
        if self.scope.startswith("app:"):
            return self.scope[4:].lower() == (proc or "").lower()
        return True

    def to_dict(self):
        return {"vk": self.vk, "action": self.action, "scope": self.scope,
                "enabled": self.enabled, "name": self.name}

    @classmethod
    def from_dict(cls, d):
        return cls(d.get("vk", 0), d.get("action", {"type": "block"}),
                   d.get("scope", "global"), bool(d.get("enabled", True)),
                   d.get("name", ""))


class KeyEvent:
    __slots__ = ("vk", "down", "injected", "time", "proc")

    def __init__(self, vk, down, injected, proc=""):
        self.vk = vk
        self.down = down
        self.injected = injected
        self.time = time.time()
        self.proc = proc

    def __repr__(self):
        return "<Key %s %s%s>" % (vk_name(self.vk), "↓" if self.down else "↑",
                                  " (inj)" if self.injected else "")


class KeyboardEngine:
    """全局单例引擎。"""

    def __init__(self):
        self._hook = 0
        self._thread = None
        self._proc = None
        self._stop = threading.Event()
        self._loop_ready = threading.Event()
        self._lock = threading.Lock()
        self._listeners = []       # fn(KeyEvent) —— 所有事件（含 injected）
        self._rules = []           # list[Rule]
        self.rules_enabled = False  # 总开关（默认关，测试页不受影响）
        self._replaying = False     # 宏回放中（跳过规则，防递归）
        self._recording = None      # 录制状态 {"events":[], "t0":...}
        self.last_error = ""

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._loop_ready.clear()
        self._thread = threading.Thread(target=self._run, name="kbhook", daemon=True)
        self._thread.start()
        # 等钩子装上且消息循环就绪（低级钩子回调依赖该线程泵消息）
        for _ in range(100):
            if self._hook or self.last_error:
                break
            time.sleep(0.02)
        self._loop_ready.wait(timeout=2.0)
        if self._hook and _inject_mode is None:
            # 后台预热注入通道探测，避免首次按键/回放时阻塞 ~170ms
            threading.Thread(target=_probe_injection, daemon=True).start()
        return bool(self._hook)

    def stop(self):
        self._stop.set()
        if self._thread:
            # 向钩子线程投递退出消息
            try:
                user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass
            self._thread.join(timeout=3)
        self._hook = 0

    def _run(self):
        self._thread_id = kernel32.GetCurrentThreadId()
        try:
            self._proc = HOOKPROC(self._ll_proc)
            self._hook = user32.SetWindowsHookExW(
                WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
            if not self._hook:
                self.last_error = "SetWindowsHookEx 失败: %d" % ctypes.GetLastError()
                return
        except Exception as e:
            self.last_error = str(e)
            return

        msg = wt.MSG()
        self._loop_ready.set()
        while not self._stop.is_set():
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = 0

    # ---------- 钩子回调 ----------
    def _ll_proc(self, nCode, wParam, lParam):
        try:
            if nCode >= 0:
                kb = KBDLLSTRUCT.from_address(lParam)
                vk = kb.vkCode
                down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                injected = bool(kb.flags & LLKHF_INJECTED)

                # 录制：采集原始（含注入）事件
                rec = self._recording
                if rec is not None:
                    rec["events"].append((vk, down, int((time.time() - rec["t0"]) * 1000)))

                # 规则执行：只处理真实用户按键，回放中跳过
                if (not injected and not self._replaying and self.rules_enabled
                        and self._rules):
                    consumed = self._apply_rules(vk, down)
                    if consumed:
                        # 仍广播"被吞掉"的事件给测试页？不广播——测试页应显示真实硬件键，
                        # 这里广播带标记的事件，由监听者自行决定。
                        self._broadcast(KeyEvent(vk, down, False, foreground_process()))
                        return 1  # 拦截

                self._broadcast(KeyEvent(vk, down, injected, foreground_process()))
        except Exception as e:
            self.last_error = str(e)
        return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

    def _apply_rules(self, vk, down):
        """返回 True 表示拦截。仅在按下沿触发动作，抬起沿连带吞掉原键。"""
        if not down:
            # 抬起：若该键存在启用规则（且作用域匹配），吞掉抬起
            for r in self._rules:
                if r.enabled and r.vk == vk and r.matches_app(foreground_process()):
                    if r.action.get("type") in ("key", "block", "seq"):
                        return True
            return False

        for r in self._rules:
            if not (r.enabled and r.vk == vk):
                continue
            if not r.matches_app(foreground_process()):
                continue
            at = r.action.get("type")
            if at == "key":
                tgt = int(r.action.get("vk", 0))
                if tgt:
                    threading.Thread(target=self._inject_tap, args=(tgt,),
                                     daemon=True).start()
                return True
            if at == "block":
                return True
            if at == "seq":
                events = r.action.get("events") or []
                if events:
                    threading.Thread(target=self._replay_events,
                                     args=(events,), daemon=True).start()
                return True
        return False

    @staticmethod
    def _inject_tap(vk):
        time.sleep(0.01)
        tap_key(vk)

    def _replay_events(self, events):
        """events: [(vk, down, delay_ms)] —— delay 为距上一事件的间隔。"""
        self._replaying = True
        try:
            for vk, down, delay in events:
                if delay:
                    time.sleep(max(0, delay) / 1000.0)
                send_keys([(int(vk), bool(down))])
                time.sleep(0.005)
        finally:
            time.sleep(0.05)
            self._replaying = False

    # ---------- 对外 API ----------
    def add_listener(self, fn):
        if fn not in self._listeners:
            self._listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _broadcast(self, ev):
        for fn in list(self._listeners):
            try:
                fn(ev)
            except Exception:
                pass

    def set_rules(self, rules):
        with self._lock:
            self._rules = list(rules)

    def get_rules(self):
        with self._lock:
            return list(self._rules)

    # ---------- 宏录制 ----------
    def start_record(self):
        if self._recording is not None:
            return False
        self._recording = {"events": [], "t0": time.time()}
        return True

    def stop_record(self):
        rec = self._recording
        self._recording = None
        if not rec:
            return []
        # 压缩：去掉首尾同状态重复、限制事件数
        out = []
        for vk, down, delay in rec["events"]:
            if out and out[-1][0] == vk and out[-1][1] == down:
                continue
            out.append((vk, down, delay))
        return out[:400]

    @property
    def recording(self):
        return self._recording is not None

    def replay(self, events):
        threading.Thread(target=self._replay_events, args=(list(events),),
                         daemon=True).start()


# ---------- 单例 ----------
_engine = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = KeyboardEngine()
    return _engine
