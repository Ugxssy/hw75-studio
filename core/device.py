# -*- coding: utf-8 -*-
"""设备探测中心 —— 识别瀚文75 键盘主体、Dynamic 扩展模块、Bootloader U 盘。

识别依据（本机实测）：
  键盘主体 : VID=0xFEED PID=0x2275  产品名 "HW75 Keyboard (USB_DN2M)"  USB_D 前缀 = YDKB 固件
  Dynamic  : VID=0x1D50 PID=0x615E  产品名 "HW-75 Dynamic"             usage_page=0xFF14 usage=0x01 = ZMK usb_comm
  Bootloader: 按住 Fn 插线后出现的可移动磁盘（U 盘）
"""
import string
import threading
import time

try:
    import hid
except Exception:  # hidapi 缺失时仍可启动界面，探测页给出提示
    hid = None

from core.hidlock import HID_LOCK

# 键盘主体
KB_VID = 0xFEED
KB_PID = 0x2275
# Dynamic 扩展模块
DYN_VID = 0x1D50
DYN_PID = 0x615E
# ZMK usb_comm vendor 接口
USB_COMM_USAGE_PAGE = 0xFF14
USB_COMM_USAGE = 0x01

FIRMWARE_YDKB = "YDKB"
FIRMWARE_VIAL = "Vial"
FIRMWARE_ZMK = "ZMK"
FIRMWARE_UNKNOWN = "未知"


def _safe_str(v):
    if v is None:
        return ""
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8", "replace")
        except Exception:
            return ""
    return str(v)


class HidPort:
    """一个 HID 接口的快照。"""

    __slots__ = ("path", "vid", "pid", "usage_page", "usage", "interface",
                 "product", "manufacturer", "serial", "release")

    def __init__(self, d):
        self.path = d.get("path", b"")
        self.vid = d.get("vendor_id", 0)
        self.pid = d.get("product_id", 0)
        self.usage_page = d.get("usage_page", 0)
        self.usage = d.get("usage", 0)
        self.interface = d.get("interface_number", -1)
        self.product = _safe_str(d.get("product_string"))
        self.manufacturer = _safe_str(d.get("manufacturer_string"))
        self.serial = _safe_str(d.get("serial_number"))
        self.release = d.get("release_number", 0)

    @property
    def comm(self):
        return self.usage_page == USB_COMM_USAGE_PAGE and self.usage == USB_COMM_USAGE

    def describe(self):
        return ("%04X:%04X  iface=%d  up=%04X u=%02X  %s"
                % (self.vid, self.pid, self.interface,
                   self.usage_page, self.usage, self.product))


class KeyboardInfo:
    """键盘主体识别结果。"""

    def __init__(self):
        self.connected = False
        self.firmware = FIRMWARE_UNKNOWN   # YDKB / Vial / ZMK / 未知
        self.product = ""
        self.manufacturer = ""
        self.serial = ""
        self.ports = []          # list[HidPort]
        self.bootloader = False  # 当前是否处于 U 盘刷写模式

    @property
    def comm_port(self):
        return None  # YDKB/Vial 固件无 vendor 通信接口


class DynamicInfo:
    """Dynamic 扩展模块识别结果。"""

    def __init__(self):
        self.connected = False
        self.product = ""
        self.ports = []
        self.comm = None  # HidPort: usb_comm 接口

    @property
    def available(self):
        return self.connected and self.comm is not None


class BootloaderInfo:
    """U 盘 Bootloader（按住 Fn 插线）。"""

    def __init__(self):
        self.connected = False
        self.drives = []  # list[dict] {root, label, files}

    @property
    def first_root(self):
        return self.drives[0]["root"] if self.drives else None


def detect_firmware(product_name, ports):
    """根据产品名/接口特征判断固件类型。"""
    p = (product_name or "").upper()
    if "VIAL" in p:
        return FIRMWARE_VIAL
    if "USB_D" in p:
        return FIRMWARE_YDKB
    if "ZMK" in p:
        return FIRMWARE_ZMK
    # 接口特征兜底：存在 0xFF14 vendor 接口的键盘主体 => ZMK
    for pt in ports:
        if pt.usage_page == USB_COMM_USAGE_PAGE:
            return FIRMWARE_ZMK
    return FIRMWARE_UNKNOWN


def _detect_removable_drives():
    """枚举 Windows 可移动磁盘（Bootloader U 盘）。"""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    GetDriveTypeW = kernel32.GetDriveTypeW
    GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    GetDriveTypeW.restype = wintypes.UINT
    GetVolumeInformationW = kernel32.GetVolumeInformationW
    GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR,
                                      wintypes.DWORD, wintypes.LPDWORD,
                                      wintypes.LPDWORD, wintypes.LPDWORD,
                                      wintypes.LPWSTR, wintypes.DWORD]
    GetVolumeInformationW.restype = wintypes.BOOL

    DRIVE_REMOVABLE = 2
    drives = []
    for letter in string.ascii_uppercase:
        root = letter + ":\\"
        if GetDriveTypeW(root) != DRIVE_REMOVABLE:
            continue
        label_buf = ctypes.create_unicode_buffer(64)
        label = ""
        if GetVolumeInformationW(root, label_buf, 64, None, None, None, label_buf, 64):
            label = label_buf.value
        files = []
        try:
            import os
            for name in sorted(os.listdir(root))[:40]:
                full = os.path.join(root, name)
                size = os.path.getsize(full) if os.path.isfile(full) else -1
                files.append({"name": name, "size": size})
        except Exception:
            pass
        drives.append({"root": root, "label": label, "files": files})
    return drives


class DeviceCenter:
    """设备探测中心：线程定期刷新，UI 轮询结果。"""

    POLL_INTERVAL = 2.0  # 秒

    def __init__(self):
        self._lock = threading.Lock()
        self.keyboard = KeyboardInfo()
        self.dynamic = DynamicInfo()
        self.bootloader = BootloaderInfo()
        self.hid_available = hid is not None
        self.last_error = ""
        self._stop = threading.Event()
        self._thread = None
        self._listeners = []

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="devpoll", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def add_listener(self, fn):
        """fn(kb, dyn, boot) —— 探测结果变化时回调（在轮询线程中执行）。"""
        self._listeners.append(fn)

    # ---------- 探测 ----------
    def refresh(self):
        kb, dyn, boot = KeyboardInfo(), DynamicInfo(), BootloaderInfo()
        err = ""

        if hid is None:
            err = "hidapi 不可用（python -m pip install hidapi）"
        else:
            try:
                # 枚举与 UsbComm 设备 I/O 互斥（hidapi Windows 实现
                # enumerate 期间会打开设备读字符串，并发 I/O 会崩进程）
                with HID_LOCK:
                    devs = hid.enumerate()
            except Exception as e:
                devs = []
                err = "HID 枚举失败: %s" % e

            for d in devs:
                vid = d.get("vendor_id", 0)
                pid = d.get("product_id", 0)
                if vid == KB_VID and pid == KB_PID:
                    port = HidPort(d)
                    kb.connected = True
                    kb.ports.append(port)
                    if not kb.product:
                        kb.product = port.product
                        kb.manufacturer = port.manufacturer
                        kb.serial = port.serial
                elif vid == DYN_VID and pid == DYN_PID:
                    port = HidPort(d)
                    dyn.connected = True
                    dyn.ports.append(port)
                    if not dyn.product:
                        dyn.product = port.product
                    if port.comm and dyn.comm is None:
                        dyn.comm = port

            if kb.connected:
                kb.firmware = detect_firmware(kb.product, kb.ports)

        # Bootloader：仅当键盘 HID 消失或显式处于刷写模式时检测 U 盘
        # ⚠ 必须与 UsbComm 设备 I/O 互斥：GetDriveTypeW 遍历到网络盘
        #   （WebDAV/rclone 挂载）时会触发网络提供程序调用，它与 HID
        #   write 并发会导致进程级堆损坏（0xC0000374 崩溃）。
        try:
            with HID_LOCK:
                boot.drives = _detect_removable_drives()
        except Exception as e:
            if not err:
                err = "U 盘检测失败: %s" % e
        # 瀚文75 bootloader 卷标通常含 HW/YDKB/UF2 等关键字；无关键字也保留列表供用户判断
        boot.connected = bool(boot.drives)

        # 状态变化检测
        changed = False
        with self._lock:
            old = (self.keyboard.connected, self.dynamic.connected,
                   self.dynamic.comm is not None if self.dynamic.comm else False,
                   self.bootloader.connected, self.keyboard.firmware)
            new = (kb.connected, dyn.connected,
                   dyn.comm is not None if dyn.comm else False,
                   boot.connected, kb.firmware)
            changed = old != new
            self.keyboard, self.dynamic, self.bootloader = kb, dyn, boot
            self.last_error = err

        if changed:
            for fn in list(self._listeners):
                try:
                    fn(kb, dyn, boot)
                except Exception:
                    pass
        return kb, dyn, boot

    def snapshot(self):
        with self._lock:
            return self.keyboard, self.dynamic, self.bootloader

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception as e:
                self.last_error = str(e)
            self._stop.wait(self.POLL_INTERVAL)


# ---------- 全局单例 ----------
_center = None


def get_center():
    global _center
    if _center is None:
        _center = DeviceCenter()
    return _center


if __name__ == "__main__":
    # 冒烟测试
    c = get_center()
    kb, dyn, boot = c.refresh()
    print("hidapi :", c.hid_available, c.last_error)
    print("键盘   :", kb.connected, kb.firmware, kb.product)
    for p in kb.ports:
        print("         ", p.describe())
    print("Dynamic:", dyn.connected, dyn.product,
          "comm=", dyn.comm.describe() if dyn.comm else None)
    for p in dyn.ports:
        print("         ", p.describe())
    print("U盘    :", boot.connected, [(d["root"], d["label"]) for d in boot.drives])
