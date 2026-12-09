# -*- coding: utf-8 -*-
"""Dynamic 扩展模块在线控制 —— ZMK usb_comm 协议（HID + nanopb）。

协议要点（源自 ref/usb_comm_hid.c / usb_comm_proto.c / usb_comm.proto）：
  接口   : usage_page=0xFF14 usage=0x01，Report ID=1，Report Count=63（共 64 字节）
  H2D TX : [0x01][payload_len][payload...] 填充至 64 字节；
           payload_len=62 为满包（设备继续等），payload_len<62 视为最后一包；
           消息长度恰为 62 倍数时补发一个空包收尾。
  D2H RX : [0x01][chunk_len][chunk...]；消息体为 nanopb delimited：
           varint(总长)+消息体，主机按长度前缀判断收齐。
  消息   : protobuf proto2，MessageH2D / MessageD2H，Action 枚举见 usb_comm.proto。
"""
import threading
import time

try:
    import hid
except Exception:
    hid = None

from core import pb
from core.device import USB_COMM_USAGE_PAGE, USB_COMM_USAGE, get_center
from core.hidlock import HID_LOCK

# ---- Action 枚举（与 usb_comm.proto 一致）----
ACTION_VERSION = 1
ACTION_MOTOR_GET_STATE = 2
ACTION_KNOB_GET_CONFIG = 3
ACTION_KNOB_SET_CONFIG = 4
ACTION_RGB_CONTROL = 5
ACTION_RGB_GET_STATE = 6
ACTION_EINK_SET_IMAGE = 7
ACTION_RGB_SET_STATE = 8
ACTION_KNOB_UPDATE_PREF = 9
ACTION_RGB_GET_INDICATOR = 10
ACTION_RGB_SET_INDICATOR = 11

# RGB_CONTROL 命令
RGB_ON, RGB_OFF = 1, 2
RGB_HUI, RGB_HUD = 3, 4
RGB_SAI, RGB_SAD = 5, 6
RGB_BRI, RGB_BRD = 7, 8
RGB_SPI, RGB_SPD = 9, 10
RGB_EFF, RGB_EFR = 11, 12

# RgbState.Effect
EFFECT_NAMES = {0: "常亮 SOLID", 1: "呼吸 BREATHE", 2: "光谱 SPECTRUM",
                3: "旋涡 SWIRL"}

# KnobConfig.Mode
KNOB_MODE_NAMES = {
    0: "关闭 DISABLE", 1: "惯性 INERTIA", 2: "编码器 ENCODER",
    3: "弹簧 SPRING", 4: "阻尼 DAMPED", 5: "旋转 SPIN",
    6: "棘轮 RATCHET", 7: "开关 SWITCH",
}

# MessageD2H payload 字段号 → 名称
D2H_PAYLOAD = {2: "nop", 3: "version", 4: "motor_state", 5: "knob_config",
               6: "rgb_state", 7: "eink_image", 8: "knob_pref",
               9: "rgb_indicator"}

REPORT_ID = 1
CHUNK = 62          # H2D 单包最大 payload（63 - 1 长度字节）
REPORT_LEN = 64     # 含 report id


class UsbCommError(Exception):
    pass


# MessageH2D oneof payload 字段号（见 usb_comm.proto）
H2D_PAYLOAD_FIELD = {
    ACTION_KNOB_SET_CONFIG: 3,     # knob_config
    ACTION_RGB_CONTROL: 4,         # rgb_control
    ACTION_EINK_SET_IMAGE: 5,      # eink_image
    ACTION_KNOB_UPDATE_PREF: 6,    # knob_pref
    ACTION_RGB_SET_STATE: 7,       # rgb_state
    ACTION_RGB_SET_INDICATOR: 8,   # rgb_indicator
}


# ---------- H2D 消息构造 ----------
def build_h2d(action, payload=b""):
    body = pb.f_varint_required(1, action)
    if payload:
        # payload 必须包进 oneof 对应的消息字段，否则设备会把
        # 内部字节误解析为第二个 action
        body += pb.f_msg(H2D_PAYLOAD_FIELD[action], payload)
    return pb.delimited(body)


def pay_rgb_control(command):
    return pb.f_varint_required(1, command)


def pay_rgb_state(on, h=None, s=None, b=None, effect=None, speed=None):
    body = pb.f_varint_required(1, 1 if on else 0)
    if h is not None and s is not None and b is not None:
        hsb = (pb.f_varint_required(1, h) + pb.f_varint_required(2, s)
               + pb.f_varint_required(3, b))
        body += pb.f_msg(2, hsb)
    if effect is not None:
        # optional enum，但要允许显式设置 0（SOLID）
        body += pb._key(3, pb.WT_VARINT) + pb.encode_varint(effect)
    if speed is not None:
        body += pb._key(4, pb.WT_VARINT) + pb.encode_varint(speed)
    return body


def pay_rgb_indicator(enable=None, bright_active=None, bright_inactive=None):
    body = b""
    if enable is not None:
        body += pb._key(1, pb.WT_VARINT) + pb.encode_varint(1 if enable else 0)
    if bright_active is not None:
        body += pb._key(2, pb.WT_VARINT) + pb.encode_varint(bright_active)
    if bright_inactive is not None:
        body += pb._key(3, pb.WT_VARINT) + pb.encode_varint(bright_inactive)
    return body


def pay_knob_config(demo, mode):
    return (pb.f_varint_required(1, 1 if demo else 0)
            + pb.f_varint_required(2, mode))


def pay_knob_pref(layer_id, active, mode=None, ppr=None, torque=None):
    body = (pb.f_varint_required(1, layer_id)
            + pb.f_varint_required(3, 1 if active else 0))
    if mode is not None:
        body += pb._key(4, pb.WT_VARINT) + pb.encode_varint(mode)
    if ppr is not None:
        body += pb._key(5, pb.WT_VARINT) + pb.encode_varint(ppr)
    if torque is not None:
        body += pb._key(6, pb.WT_I32) + __import__("struct").pack("<f", torque)
    return body


def pay_eink_image(img_id, bits, x=None, y=None, width=None, height=None,
                   partial=False):
    body = pb.f_varint_required(1, img_id)
    body += pb.f_bytes(3, bits)
    for no, v in ((4, x), (5, y), (6, width), (7, height)):
        if v is not None:
            body += pb._key(no, pb.WT_VARINT) + pb.encode_varint(v)
    if partial:
        body += pb._key(8, pb.WT_VARINT) + pb.encode_varint(1)
    return body


# ---------- D2H 解析 ----------
class Response:
    __slots__ = ("action", "which", "fields")

    def __init__(self, action, which, fields):
        self.action = action
        self.which = which
        self.fields = fields

    def __repr__(self):
        return "<Resp action=%d payload=%s>" % (self.action, self.which)


def parse_d2h(body):
    f = pb.decode_fields(body)
    action = pb.get_varint(f, 1, 0)
    which = ""
    payload = {}
    for no, name in D2H_PAYLOAD.items():
        if no in f:
            which = name
            payload = pb.decode_fields(f[no][-1]) if name != "nop" else {}
            break
    return Response(action, which, payload)


# ---------- 传输 ----------
class UsbComm:
    """对 Dynamic 模块 0xFF14 接口的同步请求-响应客户端。"""

    def __init__(self, path=None, timeout=1.5):
        if hid is None:
            raise UsbCommError("hidapi 不可用")
        if path is None:
            path = self.find_port()
        if not path:
            raise UsbCommError("未找到 Dynamic 通信接口 (0xFF14/0x01)")
        self.path = path
        self.timeout = timeout
        self._lock = threading.Lock()
        self.dev = hid.device()
        self._closed = False
        # 打开句柄与 devpoll 线程的 hid.enumerate() 互斥（防堆损坏崩溃）
        with HID_LOCK:
            self.dev.open_path(path)
            try:
                self.dev.set_nonblocking(0)
            except Exception:
                pass
        self._drain()

    @staticmethod
    def find_port():
        """从设备中心找 usb_comm 接口路径。"""
        center = get_center()
        center.refresh()
        _, dyn, _ = center.snapshot()
        if dyn.comm is not None:
            return dyn.comm.path
        # 兜底：直接枚举（与设备 I/O 互斥）
        if hid is None:
            return None
        with HID_LOCK:
            devs = hid.enumerate()
        for d in devs:
            if (d.get("usage_page") == USB_COMM_USAGE_PAGE
                    and d.get("usage") == USB_COMM_USAGE):
                return d.get("path")
        return None

    def close(self):
        # 无论 dev.close() 是否抛异常，句柄都视为不可再用；
        # request() 依此标志拒绝在已关闭句柄上发起 I/O（防 close-then-use）
        self._closed = True
        try:
            with HID_LOCK:
                self.dev.close()
        except Exception:
            pass

    # ---- 底层 ----
    def _drain(self):
        """清空输入缓冲的陈旧数据。"""
        try:
            while True:
                with HID_LOCK:
                    buf = self.dev.read(REPORT_LEN, timeout_ms=5)
                if not buf:
                    break
        except Exception:
            pass

    def _write_packet(self, payload):
        if len(payload) > CHUNK:
            raise UsbCommError("包超长")
        buf = bytearray(REPORT_LEN)
        buf[0] = REPORT_ID
        buf[1] = len(payload)
        buf[2:2 + len(payload)] = payload
        with HID_LOCK:
            n = self.dev.write(bytes(buf))
        if n and n < REPORT_LEN:
            raise UsbCommError("HID 写入不完整 (%d)" % n)
        time.sleep(0.003)  # 包间延时，对齐 hw75-tools 实现

    def _send_h2d(self, raw):
        """raw = delimited(消息体)；按 62 字节分包，末包 <62 或补空包。"""
        i = 0
        total = len(raw)
        while total - i > CHUNK:
            self._write_packet(raw[i:i + CHUNK])
            i += CHUNK
        last = raw[i:]
        if len(last) == CHUNK:
            self._write_packet(last)
            self._write_packet(b"")      # 满包收尾：空包触发设备完成
        else:
            self._write_packet(last)

    def _read_message(self, timeout=None):
        """读 input report 直到凑齐 delimited 消息。"""
        deadline = time.time() + (timeout or self.timeout)
        acc = bytearray()
        need = None
        while time.time() < deadline:
            remain_ms = max(1, int((deadline - time.time()) * 1000))
            try:
                with HID_LOCK:
                    buf = self.dev.read(REPORT_LEN, timeout_ms=remain_ms)
            except Exception as e:
                raise UsbCommError("HID 读取失败: %s" % e)
            if not buf:
                continue
            data = bytes(buf)
            if data[0] == REPORT_ID:
                ln = data[1]
                chunk = data[2:2 + ln]
            else:
                ln = data[0]
                chunk = data[1:1 + ln]
            acc.extend(chunk)
            if need is None and len(acc) >= 1:
                try:
                    size, _ = pb.decode_varint(acc, 0)
                    # varint 自身长度 + 消息体
                    vlen = len(acc) - len(pb.encode_varint(size)) \
                        if False else None
                except Exception:
                    vlen = None
                # 直接尝试：varint 解析位置即消息体起点
                try:
                    _, body_pos = pb.decode_varint(acc, 0)
                    need = body_pos + size
                except Exception:
                    need = None
            if need is not None and len(acc) >= need:
                body, _ = pb.undelimited(bytes(acc))
                return body
        raise UsbCommError("等待设备响应超时")

    # ---- 公共 API ----
    def request(self, action, payload=b"", timeout=None):
        """发送 H2D 请求并等待 D2H 响应。返回 Response。

        设备端偶发把上一请求的延迟响应排在本响应之前（竞态），
        若读到的 action 不匹配则丢弃该包再读一次，最多重发 2 次。
        """
        last_err = None
        for attempt in range(3):
            with self._lock:
                if self._closed:
                    raise UsbCommError("句柄已关闭")
                self._drain()
                self._send_h2d(build_h2d(action, payload))
                for read_try in range(4):
                    body = self._read_message(timeout)
                    resp = parse_d2h(body)
                    if resp.action == action:
                        return resp
                    # 陈旧包：丢弃后继续读，本请求的响应可能还在后面
                    last_err = UsbCommError(
                        "响应 action 不匹配: %d != %d"
                        % (resp.action, action))
                    self._drain()
        raise last_err or UsbCommError("请求失败")

    # ---- 语义化方法 ----
    def get_version(self):
        r = self.request(ACTION_VERSION)
        f = r.fields
        feat = pb.get_msg(f, 4)
        return {
            "zephyr": pb.get_str(f, 1),
            "zmk": pb.get_str(f, 2),
            "app": pb.get_str(f, 3),
            "features": {
                "rgb": pb.get_bool(feat, 1),
                "eink": pb.get_bool(feat, 2),
                "knob": pb.get_bool(feat, 3),
                "knob_prefs": pb.get_bool(feat, 4),
                "rgb_full_control": pb.get_bool(feat, 5),
                "rgb_indicator": pb.get_bool(feat, 6),
                "knob_profile_switch": pb.get_bool(feat, 7),
                "knob_spring_report": pb.get_bool(feat, 8),
            },
        }

    def get_motor_state(self):
        r = self.request(ACTION_MOTOR_GET_STATE)
        f = r.fields
        return {
            "timestamp": pb.get_varint(f, 1),
            "control_mode": pb.get_varint(f, 2),
            "current_angle": pb.get_float(f, 3),
            "current_velocity": pb.get_float(f, 4),
            "target_angle": pb.get_float(f, 5),
            "target_velocity": pb.get_float(f, 6),
            "target_voltage": pb.get_float(f, 7),
        }

    def get_knob_config(self):
        r = self.request(ACTION_KNOB_GET_CONFIG)
        f = r.fields
        prefs = []
        for p in pb.get_repeated_msg(f, 5):
            prefs.append({
                "layer_id": pb.get_varint(p, 1),
                "layer_name": pb.get_str(p, 2),
                "active": pb.get_bool(p, 3),
                "mode": pb.get_varint(p, 4, 0),
                "ppr": pb.get_varint(p, 5, 0),
                "torque_limit": pb.get_float(p, 6, 0.0),
            })
        return {"demo": pb.get_bool(f, 1),
                "mode": pb.get_varint(f, 2, 0),
                "prefs": prefs}

    def set_knob_config(self, demo, mode):
        r = self.request(ACTION_KNOB_SET_CONFIG, pay_knob_config(demo, mode))
        f = r.fields
        return {"demo": pb.get_bool(f, 1), "mode": pb.get_varint(f, 2, 0)}

    def update_knob_pref(self, layer_id, active, mode=None, ppr=None,
                         torque=None):
        r = self.request(ACTION_KNOB_UPDATE_PREF,
                         pay_knob_pref(layer_id, active, mode, ppr, torque))
        f = r.fields
        return {"layer_id": pb.get_varint(f, 1),
                "active": pb.get_bool(f, 3),
                "mode": pb.get_varint(f, 4, 0),
                "ppr": pb.get_varint(f, 5, 0),
                "torque_limit": pb.get_float(f, 6, 0.0)}

    def rgb_control(self, command):
        r = self.request(ACTION_RGB_CONTROL, pay_rgb_control(command))
        return self._parse_rgb(r.fields)

    def get_rgb_state(self):
        r = self.request(ACTION_RGB_GET_STATE)
        return self._parse_rgb(r.fields)

    def set_rgb_state(self, on, h=None, s=None, b=None, effect=None,
                      speed=None):
        r = self.request(ACTION_RGB_SET_STATE,
                         pay_rgb_state(on, h, s, b, effect, speed))
        return self._parse_rgb(r.fields)

    @staticmethod
    def _parse_rgb(f):
        color = pb.get_msg(f, 2)
        return {
            "on": pb.get_bool(f, 1),
            "h": pb.get_varint(color, 1, 0),
            "s": pb.get_varint(color, 2, 0),
            "b": pb.get_varint(color, 3, 0),
            "effect": pb.get_varint(f, 3, 0),
            "speed": pb.get_varint(f, 4, 0),
        }

    def get_indicator(self):
        r = self.request(ACTION_RGB_GET_INDICATOR)
        f = r.fields
        return {"enable": pb.get_bool(f, 1),
                "brightness_active": pb.get_varint(f, 2, 0),
                "brightness_inactive": pb.get_varint(f, 3, 0)}

    def set_indicator(self, enable=None, bright_active=None,
                      bright_inactive=None):
        r = self.request(ACTION_RGB_SET_INDICATOR,
                         pay_rgb_indicator(enable, bright_active,
                                           bright_inactive))
        f = r.fields
        return {"enable": pb.get_bool(f, 1),
                "brightness_active": pb.get_varint(f, 2, 0),
                "brightness_inactive": pb.get_varint(f, 3, 0)}

    def set_eink_image(self, bits, img_id=1, x=None, y=None, width=None,
                       height=None, partial=False, timeout=6.0):
        r = self.request(ACTION_EINK_SET_IMAGE,
                         pay_eink_image(img_id, bits, x, y, width, height,
                                        partial),
                         timeout=timeout)
        f = r.fields
        return {"id": pb.get_varint(f, 1),
                "bits_len": len(pb.get_bytes(f, 3, b""))}


# ---------- 单例 ----------
_client = None
_client_lock = threading.Lock()


def get_client():
    """获取共享客户端（线程安全的懒初始化）。"""
    global _client
    with _client_lock:
        if _client is not None:
            client = _client
            try:
                # 健康检查：句柄仍有效。
                # ⚠ 方法名必须是 get_manufacturer_string()——cython-hidapi
                #   没有 get_manufacturer()。写错会必然 AttributeError，
                #   导致每次 get_client 都误判失效、关了重开句柄；
                #   且异常会先释放 _lock 再 close，与在途 request() 并发
                #   关同一句柄 → 进程级堆损坏（0xC0000374/0xC0000005）。
                # ⚠ 检查持实例锁（与 request() 互斥）+ HID_LOCK（与
                #   devpoll 的 hid.enumerate() 互斥）。
                with client._lock:
                    with HID_LOCK:
                        client.dev.get_manufacturer_string()
                return client
            except Exception as e:
                # 关句柄必须重新持实例锁：异常已释放 _lock，裸 close 会与
                # 其他线程在途 I/O 并发（close-then-use → 堆损坏）
                try:
                    with client._lock:
                        client.close()
                except Exception:
                    pass
                if _client is client:
                    _client = None
        _client = UsbComm()
        return _client


def reset_client():
    global _client
    with _client_lock:
        if _client is not None:
            try:
                # 关句柄同样要与 request() 的在途 I/O 互斥
                with _client._lock:
                    _client.close()
            except Exception:
                pass
            _client = None
