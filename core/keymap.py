# -*- coding: utf-8 -*-
"""
配列（keymap）编辑高层 API。

矩阵结构（editor.min.js 实测常量）
    KEYMAP_LAYERS = 8, KEYMAP_ROW = 8, KEYMAP_COL = 16, KEYMAP_SIZE = 2048
    线性索引 i  ->  row = i >> 4, col = i & 15
    JS 侧访问：keymaps[layer][row][col]
    DOM 键位 class：k{row.toString(32)}{col.toString(32)}，如 row1/col15 -> "k1f"

action 编码（uint16，高 4 位为 kind）
    kind=0  普通键 / Mods+Key：低 8 位 HID keycode，bits[11:8] 修饰键
    kind=2  Mods Tap Key（单击为键、长按为修饰）
    kind=4  Usage（Consumer/System 控制，如静音 0x40E2）
    kind=5  鼠标键
    kind=8  层操作（TO/TG/默认层）
    kind=10 层切换（MO/LT，如 0xA1F1 = LT(1, 0xF1)）
    kind=12 宏
    kind=15 用户 Fn / 特殊（如 0xFF00 = NO）

⚠ 视觉键位 ↔ 矩阵坐标（M=HID 映射，2026-11-25 已用真实固件校验）
   物理键的矩阵索引 M 由该键的 HID keycode 决定：
     普通键     M = HID             （0x04..0xDF）
     修饰键/Fn  M = HID - 0x68       （0xE0..0xE7 -> 120..127）
   校验依据（用户提供 ydkb 下载的 hw75 (1).uf2 + ydkb 官方 LAYER 0/1 截图）：
     1) 86 个物理键按此映射取 layer0 值，逐键与固件完全一致
        （0 失配；identity 基底 + Esc/Fn/F13-F16 六处刻意修改）
     2) 修饰键槽位 120..126 恰存 0xE0..0xE6、127 存 MO(1)=0xA1F1
     3) layer1 在此映射下的鼠标/RGB/HUE-SAT-LUM/Win Lock/媒体键分布
        与官方 LAYER 1 截图逐键吻合
   因此本模块提供两种视图：
     - 矩阵视图（权威，与固件一一对应）
     - 视觉布局（ydkb 外观，经 M=HID 换算到矩阵坐标）
"""

import json
import os

from . import firmware as FW

# 数据文件在项目根目录 data/（本模块位于 core/）
DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

LAYERS, ROWS, COLS = FW.LAYERS, FW.ROWS, FW.COLS
ENTRIES_PER_LAYER = ROWS * COLS          # 128
NO = 0xFF00
TRNS = 0x0001
TRANSPARENT = 1

# 修饰键位（bits[11:8]，kind=0 时）
MOD_CTRL = 0x1
MOD_SHIFT = 0x2
MOD_ALT = 0x4
MOD_GUI = 0x8
MOD_RIGHT = 0x10
MOD_NAMES = [(MOD_CTRL, "Ctrl"), (MOD_SHIFT, "Shift"),
             (MOD_ALT, "Alt"), (MOD_GUI, "Win"), (MOD_RIGHT, "Right")]

# kind 名称
KIND_NAMES = {
    0: "普通键/修饰组合", 2: "Mods-Tap-Key", 3: "Usage Page",
    4: "Consumer/System", 5: "鼠标键", 6: "Mods-Tap-KFT",
    7: "Mods-Tap-KFT", 8: "层操作", 10: "层切换(MO/LT)",
    11: "层 Tap", 12: "宏", 15: "用户Fn/特殊",
}

# 特殊 action 的显示名（均 ≤5 字符，供矩阵/视觉格子直接显示）。
# kind=15 用户功能来自 HW-75 默认配列，与 ydkb 官方 LAYER 1 截图逐一核对；
# kind=4 为标准 USB Consumer Page usage（方向键区媒体键，同截图核对）。
EXTRA_NAMES = {
    0xF00A: "RGB", 0xF20A: "RGB", 0xF40A: "HUE", 0xF60A: "SAT",
    0xF80A: "LUM", 0xFD0A: "SRGB", 0xF003: "WinLK", 0xA1F1: "Fn L1",
    0x40B5: "Next", 0x40B6: "Prev", 0x40E9: "Vol+", 0x40EA: "Vol-",
    0x40CD: "Play", 0x40E2: "Mute", 0x4192: "Calc",
    0xF700: "智能Esc", 0x2139: "CapsC", 0x429D: "地球键",
}


class KeymapError(Exception):
    pass


# --------------------------------------------------------------------------
# action 解析
# --------------------------------------------------------------------------
def action_kind(value):
    return (int(value) >> 12) & 0xF


def action_kind_name(value):
    return KIND_NAMES.get(action_kind(value), "未知(0x%X)" % action_kind(value))


def action_hid(value):
    """kind=0 时的 HID keycode。"""
    return int(value) & 0xFF


def action_mods(value):
    """kind=0 时的修饰键位掩码。"""
    return (int(value) >> 8) & 0xF


def describe_action(value, keycodes=None):
    """返回人类可读描述，如 'Ctrl+Shift+A' / 'LT(1, 0xF1)' / 'NO'。"""
    v = int(value) & 0xFFFF
    if v == 0:
        return "NO(未设置)"
    if v == NO:
        return "NO"
    if v == TRNS:
        return "TRNS(透传下层)"

    kind = action_kind(v)
    low = v & 0xFF
    name = EXTRA_NAMES.get(v)
    if not name and keycodes:
        name = keycodes.get(str(v))
        # 低 8 位仅在 kind=0(HID) / kind=5(鼠标码) 时有独立语义；
        # 其他 kind 直接回退低 8 位会撞上 HID 表（如 0xF00A -> "G"）。
        if not name and kind in (0, 5):
            name = keycodes.get(str(low))

    if kind == 0:
        mods = action_mods(v)
        parts = [n for bit, n in MOD_NAMES if mods & bit]
        base = name or ("HID 0x%02X" % low)
        return "+".join(parts + [base]) if parts else base

    if kind in (8, 10, 11):
        return "%s (0x%04X)" % (action_kind_name(v), v)

    return "%s 0x%02X%s" % (action_kind_name(v), low,
                            " (%s)" % name if name else "")


def make_action_key(hid_code, mods=0):
    """构造普通键/修饰组合 action。"""
    hid_code = int(hid_code) & 0xFF
    mods = int(mods) & 0xF
    if not (0 <= hid_code <= 0xFF):
        raise KeymapError("HID 码越界: %r" % hid_code)
    return (mods << 8) | hid_code


def make_action_lt(layer, key=0xF1):
    """构造 LT(layer, key)：kind=10。"""
    if not (0 <= layer <= 7):
        raise KeymapError("层号须在 0..7: %r" % layer)
    return 0xA000 | ((layer & 0xF) << 8) | (int(key) & 0xFF)


def make_action_mo(layer):
    """构造 MO(layer) 瞬时层切换。"""
    if not (0 <= layer <= 7):
        raise KeymapError("层号须在 0..7: %r" % layer)
    return 0xA000 | ((layer & 0xF) << 8) | 0xF1


# --------------------------------------------------------------------------
# 配列容器
# --------------------------------------------------------------------------
class Keymap:
    """8 x 8 x 16 的 uint16 三维配列。"""

    def __init__(self, data=None):
        if data is None:
            data = self.new_transparent()
        self.data = self._validate(data)

    # ---- 构造 ----
    @staticmethod
    def new_empty(value=0):
        return [[[int(value) & 0xFFFF for _ in range(COLS)]
                 for _ in range(ROWS)] for _ in range(LAYERS)]

    @staticmethod
    def new_transparent():
        return Keymap.new_empty(TRNS)

    @classmethod
    def new_identity(cls):
        """
        合成测试夹具：每层内线性 keymap[i]=i（i=0..127，跨层重复）。
        仅用于验证索引换算，**不代表真实固件**——ydkb 真实默认固件层0
        row0 是 [136,65280,2,16610,4,5,...]（大部分是 identity，少数为特殊键）。
        """
        data = cls.new_empty(0)
        for l in range(LAYERS):
            for i in range(ENTRIES_PER_LAYER):
                data[l][i >> 4][i & 15] = i
        return cls(data)

    def copy(self):
        return Keymap([[[c for c in row] for row in layer] for layer in self.data])

    @staticmethod
    def _validate(data):
        if len(data) != LAYERS:
            raise KeymapError("层数应为 %d，实得 %d" % (LAYERS, len(data)))
        out = []
        for l, layer in enumerate(data):
            if len(layer) != ROWS:
                raise KeymapError("第 %d 层行数应为 %d，实得 %d" % (l, ROWS, len(layer)))
            rows = []
            for r, row in enumerate(layer):
                if len(row) != COLS:
                    raise KeymapError("第 %d 层第 %d 行列数应为 %d，实得 %d"
                                      % (l, r, COLS, len(row)))
                rows.append([int(v) & 0xFFFF for v in row])
            out.append(rows)
        return out

    # ---- 访问 ----
    def get(self, layer, row, col):
        return self.data[layer][row][col]

    def set(self, layer, row, col, value):
        iv = int(value) & 0xFFFF
        if not (0 <= iv <= 0xFFFF):
            raise KeymapError("值越界: %r" % value)
        self.data[layer][row][col] = iv

    def get_linear(self, layer, index):
        """按线性索引访问（i -> row=i>>4, col=i&15），与固件/JDK 一致。"""
        if not (0 <= index < ENTRIES_PER_LAYER):
            raise KeymapError("线性索引越界: %d" % index)
        return self.data[layer][index >> 4][index & 15]

    def set_linear(self, layer, index, value):
        if not (0 <= index < ENTRIES_PER_LAYER):
            raise KeymapError("线性索引越界: %d" % index)
        self.data[layer][index >> 4][index & 15] = int(value) & 0xFFFF

    # ---- 批量操作 ----
    def clear_layer(self, layer, value=TRNS):
        for r in range(ROWS):
            for c in range(COLS):
                self.data[layer][r][c] = int(value) & 0xFFFF

    def copy_layer(self, src, dst):
        if src == dst:
            return
        for r in range(ROWS):
            self.data[dst][r] = list(self.data[src][r])

    def swap_layers(self, a, b):
        if a == b:
            return
        self.data[a], self.data[b] = self.data[b], self.data[a]

    def layer_stats(self, layer):
        """统计一层的非透传键数，用于判断该层是否被使用。"""
        n = 0
        for r in range(ROWS):
            for c in range(COLS):
                v = self.data[layer][r][c]
                if v not in (TRNS, 0):
                    n += 1
        return n

    def used_layers(self):
        return [l for l in range(LAYERS) if self.layer_stats(l) > 0]

    def diff(self, other):
        """返回与另一份配列不同的位置 [(layer,row,col,old,new), ...]。"""
        out = []
        for l in range(LAYERS):
            for r in range(ROWS):
                for c in range(COLS):
                    a, b = self.data[l][r][c], other.data[l][r][c]
                    if a != b:
                        out.append((l, r, c, a, b))
        return out

    # ---- 序列化 ----
    def to_flat(self):
        """展平为 1024 个 uint16 的列表（固件顺序）。"""
        return [self.data[l][r][c] for l in range(LAYERS)
                for r in range(ROWS) for c in range(COLS)]

    @classmethod
    def from_flat(cls, flat):
        flat = list(flat)
        if len(flat) != LAYERS * ENTRIES_PER_LAYER:
            raise KeymapError("展平长度应为 %d，实得 %d"
                              % (LAYERS * ENTRIES_PER_LAYER, len(flat)))
        data = []
        i = 0
        for _ in range(LAYERS):
            layer = []
            for _ in range(ROWS):
                layer.append(flat[i:i + COLS])
                i += COLS
            data.append(layer)
        return cls(data)

    def to_json(self):
        return {"layers": LAYERS, "rows": ROWS, "cols": COLS,
                "data": self.data}

    @classmethod
    def from_json(cls, obj):
        if isinstance(obj, str):
            obj = json.loads(obj)
        if isinstance(obj, dict) and "data" in obj:
            return cls(obj["data"])
        return cls(obj)


# --------------------------------------------------------------------------
# 固件 <-> 配列
# --------------------------------------------------------------------------
def load_from_firmware(path):
    """从固件文件读出配列，返回 (FirmwareImage, Keymap)。"""
    img = FW.FirmwareImage.load(path)
    return img, Keymap(img.read_keymap())


def save_to_firmware(img, keymap, path=None, fmt=None):
    """把配列写回固件镜像并（可选）保存。"""
    img.write_keymap(keymap.data)
    if path:
        img.save(path, fmt)
    return img


# --------------------------------------------------------------------------
# ydkb 预设（gzip+base64 JSON）
# --------------------------------------------------------------------------
def load_preset(b64text):
    return Keymap(FW.decode_preset(b64text))


def dump_preset(keymap):
    return FW.encode_preset(keymap.data)


# --------------------------------------------------------------------------
# 键码表 / 视觉布局
# --------------------------------------------------------------------------
def load_keycodes():
    path = os.path.join(DATA_DIR, "ydkb_keycodes.json")
    if not os.path.exists(path):
        return {"by_value": {}, "by_name": {}, "action_types": []}
    d = json.load(open(path, encoding="utf-8"))
    d.setdefault("by_value", {})
    d.setdefault("by_name", {})
    return d


def load_visual_layout():
    """载入 ydkb 视觉键位（DOM 顺序）。"""
    path = os.path.join(DATA_DIR, "ydkb_hw75.json")
    if not os.path.exists(path):
        return []
    d = json.load(open(path, encoding="utf-8"))
    return d.get("physical_keys") or []


def visual_rows():
    """把视觉键位按 ydkb 的视觉行分组，返回 [(vrow, [key,...]), ...]。"""
    keys = load_visual_layout()
    groups = {}
    for k in keys:
        groups.setdefault(k.get("row", 0), []).append(k)
    return [(r, groups[r]) for r in sorted(groups)]


# --------------------------------------------------------------------------
# 视觉键位 ↔ 矩阵索引（M=HID 映射）
# --------------------------------------------------------------------------
# 物理键 label -> USB HID keycode（与 data/ydkb_hw75.json 的 86 键一一对应）。
LABEL_HID = {
    "`": 0x35, "1": 0x1E, "2": 0x1F, "3": 0x20, "4": 0x21, "5": 0x22,
    "6": 0x23, "7": 0x24, "8": 0x25, "9": 0x26, "0": 0x27,
    "-": 0x2D, "=": 0x2E, "BS": 0x2A, "Tab": 0x2B,
    "Q": 0x14, "W": 0x1A, "E": 0x08, "R": 0x15, "T": 0x17, "Y": 0x1C,
    "U": 0x18, "I": 0x0C, "O": 0x12, "P": 0x13, "[": 0x2F, "]": 0x30,
    "\\": 0x31, "Capslock": 0x39,
    "A": 0x04, "S": 0x16, "D": 0x07, "F": 0x09, "G": 0x0A, "H": 0x0B,
    "J": 0x0D, "K": 0x0E, "L": 0x0F, ";": 0x33, "'": 0x34, "Enter": 0x28,
    "Shift": 0xE1, "Z": 0x1D, "X": 0x1B, "C": 0x06, "V": 0x19, "B": 0x05,
    "N": 0x11, "M": 0x10, ",": 0x36, ".": 0x37, "/": 0x38, "RShift": 0xE5,
    "Ctrl": 0xE0, "Win": 0xE3, "Alt": 0xE2, "Space": 0x2C,
    "RAlt": 0xE6, "RWin": 0xE7, "RCtrl": 0xE4, "Esc": 0x29,
    "F1": 0x3A, "F2": 0x3B, "F3": 0x3C, "F4": 0x3D, "F5": 0x3E, "F6": 0x3F,
    "F7": 0x40, "F8": 0x41, "F9": 0x42, "F10": 0x43, "F11": 0x44, "F12": 0x45,
    "Delete": 0x4C, "Home": 0x4A, "PgUp": 0x4B, "PgDn": 0x4E, "End": 0x4D,
    "Up": 0x52, "Left": 0x50, "Down": 0x51, "Right": 0x4F,
    "F13": 0x68, "F14": 0x69, "F15": 0x6A, "F16": 0x6B,
}

# 注：label "RWin" 是 hw75 底行右起第二键，实际功能为 Fn（HID 0xE7 -> 索引 127）。


def matrix_index_of_label(label):
    """视觉键位 label -> 矩阵线性索引（M=HID 映射）。未知 label 返回 None。"""
    hid = LABEL_HID.get(label)
    if hid is None:
        return None
    # 0xE0..0xE7 修饰键/Fn 槽位在矩阵 120..127
    return hid if hid < 0xE0 else hid - 0x68


def visual_key_index(key):
    """视觉键位 dict -> 矩阵线性索引；无法映射返回 None。

    优先用 key 自带的 "index" 字段（若有），否则按 label 走 M=HID 映射。
    """
    if not isinstance(key, dict):
        return None
    idx = key.get("index")
    if idx is not None:
        idx = int(idx)
        return idx if 0 <= idx < ENTRIES_PER_LAYER else None
    idx = matrix_index_of_label(key.get("label"))
    if idx is None or not (0 <= idx < ENTRIES_PER_LAYER):
        return None
    return idx


# --------------------------------------------------------------------------
# 自检
# --------------------------------------------------------------------------
def selftest():
    ok = True
    notes = []

    def fail(m):
        nonlocal ok
        ok = False
        notes.append("FAIL: " + m)

    # identity 配列应与 ydkb 默认固件一致：每层内 keymap[i]=i（i=0..127）
    km = Keymap.new_identity()
    flat = km.to_flat()
    if len(flat) != 1024:
        fail("展平长度 %d" % len(flat))
    # 层内线性索引 0..127，跨层重复（不是全局递增）
    for i in (0, 1, 15, 16, 17, 127):
        if flat[i] != i:
            fail("identity 层0[%d]=%d" % (i, flat[i]))
    for i in (0, 1, 15, 16, 17, 127):
        if flat[128 + i] != i:
            fail("identity 层1[%d]=%d（应重复层内 0..127）" % (i, flat[128 + i]))
    if flat[1023] != 127:
        fail("identity 末位=%d，应为 127" % flat[1023])

    # 线性索引换算
    if km.get_linear(0, 0) != 0 or km.get_linear(0, 17) != 17:
        fail("get_linear 错误")
    if km.get(0, 1, 1) != km.get_linear(0, 17):
        fail("get/get_linear 不一致")

    # 往返
    km2 = Keymap.from_flat(flat)
    if km2.data != km.data:
        fail("flat 往返不一致")

    # 读写单格
    km2.set(3, 5, 7, 0xA1F1)
    if km2.get(3, 5, 7) != 0xA1F1:
        fail("set/get 单格失败")
    km2.set_linear(3, 5 * COLS + 7, 0x1234)
    if km2.get(3, 5, 7) != 0x1234:
        fail("set_linear 失败")

    # action 解析
    if action_kind(0xA1F1) != 10:
        fail("LT kind 解析错误")
    if describe_action(NO) != "NO":
        fail("NO 描述错误: %r" % describe_action(NO))
    if describe_action(TRNS) != "TRNS(透传下层)":
        fail("TRNS 描述错误")
    if describe_action(make_action_key(4, MOD_CTRL | MOD_SHIFT)) != "Ctrl+Shift+HID 0x04":
        fail("修饰组合描述错误: %r" % describe_action(make_action_key(4, MOD_CTRL | MOD_SHIFT)))
    notes.append("action 编解码与描述正确（NO/TRNS/修饰组合/LT）")

    # 层操作
    if make_action_mo(1) != 0xA1F1:
        fail("make_action_mo(1)=0x%04X 应为 0xA1F1" % make_action_mo(1))
    if make_action_lt(2) != 0xA2F1:
        fail("make_action_lt(2) 错误")
    notes.append("MO(1)=0xA1F1 与固件实测值一致")

    # copy/clear/diff
    a = Keymap.new_identity()
    b = a.copy()
    b.set(0, 0, 0, 0x9999)
    d = a.diff(b)
    # identity 下 [0][0][0] == 0
    if len(d) != 1 or d[0] != (0, 0, 0, 0, 0x9999):
        fail("diff 结果异常: %r" % (d,))
    a.clear_layer(7, 0)
    if a.layer_stats(7) != 0:
        fail("clear_layer 失败")
    a.copy_layer(0, 7)
    if a.layer_stats(7) == 0:
        fail("copy_layer 失败")
    notes.append("层复制/清空/差异比对正常")

    # 预设往返
    p = dump_preset(km2)
    if load_preset(p).data != km2.data:
        fail("ydkb 预设往返不一致")
    notes.append("ydkb 预设 gzip+base64 往返一致（%d 字符）" % len(p))

    # 数据文件
    kc = load_keycodes()
    vl = load_visual_layout()
    if not kc.get("by_value"):
        fail("键码表为空")
    else:
        notes.append("键码表 %d 条（by_value）/ %d 条（by_name）"
                     % (len(kc["by_value"]), len(kc["by_name"])))
    if len(vl) != 86:
        notes.append("⚠ 视觉键位 %d 个（预期 86）" % len(vl))
    else:
        notes.append("视觉布局 %d 个键位" % len(vl))

    # 视觉 ↔ 矩阵 M=HID 映射
    anchors = {
        "Esc": 41, "F1": 58, "F12": 69, "`": 53, "1": 30, "0": 39,
        "Q": 20, "A": 4, "Z": 29, "Space": 44, "Enter": 40, "Tab": 43,
        "Shift": 121, "RShift": 125, "Ctrl": 120, "Win": 123, "Alt": 122,
        "RAlt": 126, "RWin": 127, "RCtrl": 124, "F13": 104, "F16": 107,
        "Left": 80, "Right": 79, "Down": 81, "Up": 82, "Home": 74,
        "Delete": 76, "PgUp": 75, "PgDn": 78, "End": 77,
    }
    for lb, want in sorted(anchors.items()):
        got = matrix_index_of_label(lb)
        if got != want:
            fail("M=HID 映射 %s: %s != %d" % (lb, got, want))
    if matrix_index_of_label("NoSuchKey") is not None:
        fail("未知 label 应返回 None")
    mapped = [visual_key_index(k) for k in vl]
    if any(i is None for i in mapped):
        fail("存在无法映射的视觉键位: %r"
             % [k.get("label") for k, i in zip(vl, mapped) if i is None])
    elif len(set(mapped)) != len(mapped):
        fail("视觉映射索引不唯一（%d 键 -> %d 索引）"
             % (len(mapped), len(set(mapped))))
    else:
        expect = set(h if h < 0xE0 else h - 0x68 for h in LABEL_HID.values())
        if set(mapped) != expect:
            fail("映射槽位集合与 LABEL_HID 不符: 多=%r 缺=%r"
                 % (set(mapped) - expect, expect - set(mapped)))
        else:
            notes.append("M=HID 映射：%d 键全部可映射且索引唯一（含 %d 个锚点）"
                         % (len(mapped), len(anchors)))

    # 越界保护
    try:
        Keymap([[[0] * COLS] * ROWS] * 3)
        fail("层数校验未生效")
    except KeymapError:
        notes.append("维度校验生效")

    return ok, notes


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    passed, notes = selftest()
    for n in notes:
        print("  -", n)
    print("keymap selftest:", "PASS" if passed else "FAIL")
