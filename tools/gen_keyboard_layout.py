# -*- coding: utf-8 -*-
"""生成 data/keyboard_layout.json —— 瀚文75（HW-75）图形键盘几何。

为什么需要这个脚本
------------------
本仓库不采用任何第三方网站的 SVG 坐标数据。键盘的**物理配列**（哪个键在第几行、
占几个键宽）属于硬件客观事实，可由标准 75% ANSI 配列 + 实物照片独立确定；
本脚本把它写成「键单位网格」（1u = 一个标准键宽），再用本项目自定的渲染参数
（单位像素、键间隙、外边距）换算成画布坐标。

字段来源
--------
  legend / ux / uy / uw   标准 75% ANSI 配列的物理事实（键单位网格）
  slot                    本项目矩阵线性索引（= USB HID usage；修饰键 120–127），
                          已用真实固件逐键校验，见 core/keymap.py 的 LABEL_HID
  color / ink             取自瀚文75 实物配色（奶油字母键 / 藏蓝修饰键 / 薄荷空格）
  x / y / w / h           由 ux/uy/uw 经本脚本的渲染参数换算（本项目自有）

用法
----
    python tools/gen_keyboard_layout.py

输出 data/keyboard_layout.json（82 个键帽；触摸条 F13–F16 由
ui/page_keymap.py 在空格下方另行绘制，不在此文件中）。
"""
import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "data", "keyboard_layout.json")

# ---- 本项目自定的渲染参数（画布单位）----
UNIT = 18.2        # 1u 对应的画布长度
GAP = 0.8          # 相邻键帽之间的缝隙
MARGIN = 7.15      # 画布原点到第一个键帽的边距
SHELL_PAD = 6.0    # 外壳比键区多出的边距

# ---- 修饰键 / 特殊键的 USB HID usage ----
HID = {
    "Ctrl": 0xE0, "Shift": 0xE1, "Alt": 0xE2, "Win": 0xE3,
    "RCtrl": 0xE4, "RShift": 0xE5, "RAlt": 0xE6, "RWin": 0xE7,
    "Space": 0x2C, "Enter": 0x28, "BS": 0x2A, "Tab": 0x2B,
    "Capslock": 0x39, "Esc": 0x29,
    "Delete": 0x4C, "Home": 0x4A, "PgUp": 0x4B, "PgDn": 0x4E, "End": 0x4D,
    "Up": 0x52, "Left": 0x50, "Down": 0x51, "Right": 0x4F,
}

# 单字符键的 USB HID usage（标准 HID Usage Table，Keyboard/Keypad Page 0x07）
_CHAR_HID = {
    "A": 0x04, "B": 0x05, "C": 0x06, "D": 0x07, "E": 0x08, "F": 0x09,
    "G": 0x0A, "H": 0x0B, "I": 0x0C, "J": 0x0D, "K": 0x0E, "L": 0x0F,
    "M": 0x10, "N": 0x11, "O": 0x12, "P": 0x13, "Q": 0x14, "R": 0x15,
    "S": 0x16, "T": 0x17, "U": 0x18, "V": 0x19, "W": 0x1A, "X": 0x1B,
    "Y": 0x1C, "Z": 0x1D,
    "1": 0x1E, "2": 0x1F, "3": 0x20, "4": 0x21, "5": 0x22, "6": 0x23,
    "7": 0x24, "8": 0x25, "9": 0x26, "0": 0x27,
    "Enter": 0x28, "Esc": 0x29, "BS": 0x2A, "Tab": 0x2B, "Space": 0x2C,
    "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30, "\\": 0x31,
    ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36, ".": 0x37, "/": 0x38,
    "Capslock": 0x39,
}


def slot_of(legend):
    """legend -> 本项目矩阵线性索引。

    普通键：矩阵索引 = HID usage。
    修饰键/Fn：矩阵索引 = HID - 0x68（0xE0..0xE7 -> 120..127），
    与 core/keymap.py 的 matrix_index_of_label 保持一致。
    """
    hid = HID.get(legend) or _CHAR_HID.get(legend)
    if hid is None and legend.startswith("F") and legend[1:].isdigit():
        n = int(legend[1:])
        if 1 <= n <= 12:
            hid = 0x3A + n - 1
    if hid is None:
        raise KeyError("无法确定 HID: %r" % legend)
    return hid if hid < 0xE0 else hid - 0x68


# 键帽配色：按实物（奶油字母键 / 藏蓝修饰键 / 薄荷空格）
CREAM = "cream"
NAVY = "navy"
MINT = "mint"

# (legend, ux, uy, uw) —— 标准 75% ANSI 配列，单位为键宽 u
ROWS = [
    # 第 0 行：功能键行（Esc 与 F1 之间、F4/F5 之间、F8/F9 之间各留 0.5u 间隔）
    [("Esc", 0.0, 0.0, 1.0),
     ("F1", 2.0, 0.0, 1.0), ("F2", 3.0, 0.0, 1.0),
     ("F3", 4.0, 0.0, 1.0), ("F4", 5.0, 0.0, 1.0),
     ("F5", 6.5, 0.0, 1.0), ("F6", 7.5, 0.0, 1.0),
     ("F7", 8.5, 0.0, 1.0), ("F8", 9.5, 0.0, 1.0),
     ("F9", 11.0, 0.0, 1.0), ("F10", 12.0, 0.0, 1.0),
     ("F11", 13.0, 0.0, 1.0), ("F12", 14.0, 0.0, 1.0),
     ("Delete", 15.5, 0.0, 1.0)],

    # 第 1 行：数字行（Backspace 2u，右侧独立导航列）
    [("`", 0.0, 1.25, 1.0), ("1", 1.0, 1.25, 1.0), ("2", 2.0, 1.25, 1.0),
     ("3", 3.0, 1.25, 1.0), ("4", 4.0, 1.25, 1.0), ("5", 5.0, 1.25, 1.0),
     ("6", 6.0, 1.25, 1.0), ("7", 7.0, 1.25, 1.0), ("8", 8.0, 1.25, 1.0),
     ("9", 9.0, 1.25, 1.0), ("0", 10.0, 1.25, 1.0), ("-", 11.0, 1.25, 1.0),
     ("=", 12.0, 1.25, 1.0), ("Backspace", 13.0, 1.25, 2.0),
     ("Home", 15.5, 1.25, 1.0)],

    # 第 2 行：QWERTY 行（Tab 1.5u，反斜杠 1.5u）
    [("Tab", 0.0, 2.25, 1.5), ("Q", 1.5, 2.25, 1.0), ("W", 2.5, 2.25, 1.0),
     ("E", 3.5, 2.25, 1.0), ("R", 4.5, 2.25, 1.0), ("T", 5.5, 2.25, 1.0),
     ("Y", 6.5, 2.25, 1.0), ("U", 7.5, 2.25, 1.0), ("I", 8.5, 2.25, 1.0),
     ("O", 9.5, 2.25, 1.0), ("P", 10.5, 2.25, 1.0), ("[", 11.5, 2.25, 1.0),
     ("]", 12.5, 2.25, 1.0), ("\\", 13.5, 2.25, 1.5),
     ("PgUp", 15.5, 2.25, 1.0)],

    # 第 3 行：ASDF 行（Caps 1.75u，Enter 2.25u）
    [("Caps", 0.0, 3.25, 1.75), ("A", 1.75, 3.25, 1.0), ("S", 2.75, 3.25, 1.0),
     ("D", 3.75, 3.25, 1.0), ("F", 4.75, 3.25, 1.0), ("G", 5.75, 3.25, 1.0),
     ("H", 6.75, 3.25, 1.0), ("J", 7.75, 3.25, 1.0), ("K", 8.75, 3.25, 1.0),
     ("L", 9.75, 3.25, 1.0), (";", 10.75, 3.25, 1.0), ("'", 11.75, 3.25, 1.0),
     ("Enter", 12.75, 3.25, 2.25), ("PgDn", 15.5, 3.25, 1.0)],

    # 第 4 行：ZXCV 行（左 Shift 2.25u，右 Shift 1.75u）
    [("Shift", 0.0, 4.25, 2.25), ("Z", 2.25, 4.25, 1.0),
     ("X", 3.25, 4.25, 1.0), ("C", 4.25, 4.25, 1.0), ("V", 5.25, 4.25, 1.0),
     ("B", 6.25, 4.25, 1.0), ("N", 7.25, 4.25, 1.0), ("M", 8.25, 4.25, 1.0),
     (",", 9.25, 4.25, 1.0), (".", 10.25, 4.25, 1.0),
     ("/", 11.25, 4.25, 1.0), ("Shift", 12.25, 4.25, 1.75),
     ("End", 15.5, 4.25, 1.0)],

    # 第 5 行：底行（Ctrl/Win/Alt 各 1.25u，空格 6.25u）
    [("Ctrl", 0.0, 5.25, 1.25), ("Win", 1.25, 5.25, 1.25),
     ("Alt", 2.5, 5.25, 1.25), ("Space", 3.75, 5.25, 6.25),
     ("RAlt", 10.0, 5.25, 1.0), ("Fn", 11.0, 5.25, 1.0),
     ("RCtrl", 12.0, 5.25, 1.0)],

    # 方向键：↑ 位于右 Shift 与 End 之间下移半行；←↓→ 位于底行右侧下移半行
    [("↑", 14.25, 4.5, 1.0)],
    [("←", 13.25, 5.5, 1.0), ("↓", 14.25, 5.5, 1.0), ("→", 15.25, 5.5, 1.0)],
]

# 藏蓝（修饰键 / 功能键 / 导航键）；薄荷（空格）；其余为奶油
NAVY_LEGENDS = {
    "Esc", "Delete", "Home", "PgUp", "PgDn", "End",
    "Backspace", "Tab", "Caps", "Enter", "Shift", "Ctrl", "Win", "Alt",
    "RAlt", "Fn", "RCtrl", "↑", "←", "↓", "→",
}
NAVY_LEGENDS |= {"F%d" % i for i in range(1, 13)}

# 触摸条（不在本文件中，由 UI 另行绘制）——用于计算 viewBox 高度
STRIP_TOP_U = 6.55
STRIP_H_U = 0.4


def color_of(legend):
    if legend == "Space":
        return MINT
    if legend in NAVY_LEGENDS:
        return NAVY
    return CREAM


def build():
    keys = []
    for row in ROWS:
        for legend, ux, uy, uw in row:
            # 方向键用符号 legend，slot 走 HID 表
            slot_key = {"↑": "Up", "←": "Left", "↓": "Down", "→": "Right",
                        "Caps": "Capslock", "Backspace": "BS",
                        "Fn": "RWin"}.get(legend, legend)
            if slot_key == "Shift":
                # 左右 Shift 图例相同，按 ux 消歧
                slot = slot_of("Shift") if ux < 6 else slot_of("RShift")
            else:
                slot = slot_of(slot_key)
            x = MARGIN + ux * UNIT + GAP / 2
            y = MARGIN + uy * UNIT + GAP / 2
            w = uw * UNIT - GAP
            h = UNIT - GAP
            color = color_of(legend)
            keys.append({
                "slot": slot,
                "legend": legend,
                "ux": ux,
                "uy": uy,
                "uw": uw,
                "x": round(x, 2),
                "y": round(y, 2),
                "w": round(w, 2),
                "h": round(h, 2),
                "color": color,
                "ink": "light" if color in (NAVY, MINT) else "dark",
            })

    max_x = max(k["ux"] + k["uw"] for k in keys)
    max_y = max(k["uy"] for k in keys) + 1.0
    # viewBox 需容纳外壳 + 底部触摸条
    vb_w = MARGIN * 2 + max_x * UNIT + SHELL_PAD
    vb_h = MARGIN * 2 + max_y * UNIT + STRIP_H_U * UNIT + SHELL_PAD
    return {
        "note": ("标准 75% ANSI 配列的键单位网格（ux/uy/uw 为硬件物理事实），"
                 "x/y/w/h 由 tools/gen_keyboard_layout.py 用本项目自定渲染参数换算；"
                 "slot = 本项目矩阵线性索引（= USB HID usage，修饰键 120–127）；"
                 "color/ink 取自瀚文75 实物配色。"
                 "触摸条 F13–F16 不在本文件，由 ui/page_keymap.py 另行绘制。"),
        "viewBox": [0.0, 0.0, round(vb_w, 2), round(vb_h, 2)],
        "keys": keys,
    }


def main():
    data = build()
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    slots = [k["slot"] for k in data["keys"]]
    assert len(slots) == len(set(slots)), "slot 重复"
    print("已生成 %s" % OUT)
    print("  键帽 %d 个，viewBox %s" % (len(data["keys"]), data["viewBox"]))
    print("  slot 唯一：%d 个" % len(set(slots)))


if __name__ == "__main__":
    main()
