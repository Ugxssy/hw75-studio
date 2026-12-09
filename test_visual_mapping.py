# -*- coding: utf-8 -*-
"""视觉布局 M=HID 映射校验（对照 ydkb 官方 LAYER 0/1 截图 + 用户提供的固件）。

三层验证：
  A. 纯映射：label->HID->矩阵索引（锚点 / 唯一性 / 覆盖 86 键）
  B. 真实固件：hw75 (1).uf2 逐键校验 layer0（0 失配）与 layer1（官方截图特征）
  C. UI 渲染：配列编辑页视觉视图加载固件后 86 格齐全、文案正确、可点选

用法：python3.9 test_visual_mapping.py [固件路径]
  固件路径可用环境变量 HW75_UF2 指定，或作为第一个命令行参数传入；
  未提供时仅执行 A（纯映射）与 C（UI 渲染）两层校验。
"""
import os
import sys
import traceback

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core import keymap as KM

# 真实固件路径：命令行参数 > 环境变量 > 留空（跳过 B 层校验）
UF2 = (sys.argv[1] if len(sys.argv) > 1
       else os.environ.get("HW75_UF2", ""))

# hw75 (1).uf2 层0 相对 identity 的刻意修改（仅 6 处有物理键）
L0_OVERRIDES = {
    "Esc": 0xF700,     # 索引 41
    "RWin": 0xA1F1,    # Fn，索引 127 = MO(1)
    "F13": 0x50,       # 索引 104，默认输出 Left
    "F14": 0x4F,       # 索引 105，默认输出 Right
    "F15": 0x4192,     # 索引 106 = Calc
    "F16": 0x40E2,     # 索引 107 = Mute
}

# 层1 非透传键（与官方 LAYER 1 截图逐键核对：鼠标/RGB/HUE-SAT-LUM/媒体键…）
L1_EXPECTED = {
    "F4": 0xFD0A,                       # SRGB 开关
    "Q": 0x50F4, "W": 0x50F0, "E": 0x50F5, "R": 0x50F9,   # 鼠标键
    "T": 0xF00A, "Y": 0xF20A,                           # RGB
    "A": 0x50F2, "S": 0x50F1, "D": 0x50F3,
    "F": 0x50FA, "G": 0x50F8, "H": 0x50F7,               # 鼠标键
    "Z": 0x50FB, "X": 0x50F6, "C": 0x50FC,               # 鼠标键
    "V": 0xF40A, "B": 0xF60A, "N": 0xF80A,               # HUE / SAT / LUM
    "Up": 0x40E9, "Down": 0x40EA,                        # Vol+ / Vol-
    "Left": 0x40B6, "Right": 0x40B5,                     # Prev / Next
    "Win": 0xF003,                                       # Win Lock
    "Space": 0x40E2,                                     # 静音
    "RCtrl": 0x40CD,                                     # 播放/暂停
    "RAlt": 0x4183,                                      # 系统键（官方为图标）
}

# 锚点：label -> 矩阵线性索引（M=HID）
ANCHORS = {
    "Esc": 41, "F1": 58, "F12": 69, "`": 53, "1": 30, "0": 39,
    "Q": 20, "A": 4, "Z": 29, "Space": 44, "Enter": 40, "Tab": 43,
    "Shift": 121, "RShift": 125, "Ctrl": 120, "Win": 123, "Alt": 122,
    "RAlt": 126, "RWin": 127, "RCtrl": 124, "F13": 104, "F16": 107,
    "Left": 80, "Right": 79, "Down": 81, "Up": 82, "Home": 74,
    "Delete": 76, "PgUp": 75, "PgDn": 78, "End": 77,
}

errors = []


def check(name, fn):
    try:
        fn()
        print("[OK]", name)
    except Exception:
        errors.append((name, traceback.format_exc()))
        print("[FAIL]", name)


# ---------------------------------------------------------------- A. 纯映射
def t_mapping_basics():
    keys = KM.load_visual_layout()
    labels = [k["label"] for k in keys]
    assert len(labels) == 86, "视觉键位数 %d != 86" % len(labels)
    assert set(labels) == set(KM.LABEL_HID), (
        "LABEL_HID 与 JSON 标签不一致: 缺=%r 多=%r"
        % (set(labels) - set(KM.LABEL_HID),
           set(KM.LABEL_HID) - set(labels)))
    for lb, want in ANCHORS.items():
        got = KM.matrix_index_of_label(lb)
        assert got == want, "映射 %s: %s != %d" % (lb, got, want)
    assert KM.matrix_index_of_label("NoSuchKey") is None
    idxs = [KM.visual_key_index(k) for k in keys]
    assert all(i is not None for i in idxs), "存在无法映射的键位"
    assert len(set(idxs)) == 86, "索引不唯一"
    assert all(0 <= i < 128 for i in idxs), "索引越界"
    # index 字段优先于 label
    assert KM.visual_key_index({"label": "Esc", "index": 7}) == 7
    assert KM.visual_key_index({"label": "Esc"}) == 41
    assert KM.visual_key_index({}) is None


def t_describe_and_short():
    kc = KM.load_keycodes()
    bv = kc["by_value"]
    # 旧 bug：kind15 的低 8 位回退会撞 HID 表（0xF00A -> "G"）
    assert KM.describe_action(0xF00A, bv) == "用户Fn/特殊 0x0A (RGB)", \
        KM.describe_action(0xF00A, bv)
    assert KM.describe_action(0x40E2, bv) == "Consumer/System 0xE2 (Mute)", \
        KM.describe_action(0x40E2, bv)
    # kind0 低 8 位回退仍然有效
    assert KM.describe_action(0x0104, bv) in ("Ctrl+A", "Ctrl+HID 0x04"), \
        KM.describe_action(0x0104, bv)
    # 名称表覆盖官方 LAYER 1 关键键位
    for v in (0xF00A, 0xF40A, 0xF60A, 0xF80A, 0xFD0A, 0xF003, 0xA1F1,
              0x40B5, 0x40B6, 0x40E9, 0x40EA, 0x40CD):
        assert v in KM.EXTRA_NAMES, "EXTRA_NAMES 缺 0x%04X" % v
    assert all(len(n) <= 5 for n in KM.EXTRA_NAMES.values()), \
        "名称超 5 字符: %r" % KM.EXTRA_NAMES


# ------------------------------------------------------------ B. 真实固件
def t_firmware_layer0():
    assert os.path.exists(UF2), "固件不存在: %s" % UF2
    img, km = KM.load_from_firmware(UF2)
    bad = []
    for k in KM.load_visual_layout():
        lb = k["label"]
        idx = KM.visual_key_index(k)
        hid = KM.LABEL_HID[lb]
        want = L0_OVERRIDES.get(lb, hid)
        got = km.get_linear(0, idx)
        if got != want:
            bad.append("%s(idx %d): 0x%04X != 0x%04X" % (lb, idx, got, want))
    assert not bad, "layer0 失配 %d 处: %s" % (len(bad), "; ".join(bad[:8]))


def t_firmware_layer1():
    assert os.path.exists(UF2), "固件不存在: %s" % UF2
    img, km = KM.load_from_firmware(UF2)
    bad = []
    for k in KM.load_visual_layout():
        lb = k["label"]
        idx = KM.visual_key_index(k)
        got = km.get_linear(1, idx)
        want = L1_EXPECTED.get(lb, KM.TRNS)
        if got != want:
            bad.append("%s(idx %d): 0x%04X != 0x%04X" % (lb, idx, got, want))
    assert not bad, "layer1 失配 %d 处: %s" % (len(bad), "; ".join(bad[:8]))
    # 官方 LAYER 1 特征：Q 为鼠标键、T 为 RGB、V 为 HUE、Win 为 Win Lock
    assert KM.action_kind(km.get_linear(1, 20)) == 5, "Q 应为鼠标键"
    assert km.get_linear(1, 23) == 0xF00A, "T 应为 RGB"
    assert km.get_linear(1, 25) == 0xF40A, "V 应为 HUE"
    assert km.get_linear(1, 123) == 0xF003, "Win 应为 Win Lock"


# ------------------------------------------------------------ C. UI 渲染
def t_ui_visual_view():
    import tkinter as tk
    root = tk.Tk()
    root.geometry("1180x760")
    try:
        from ui.app import App
        app = App(root)
        app.pack(fill="both", expand=True)
        app.show("keymap")
        page = app.pages["keymap"]
        page.update_idletasks()
        page.load_file(UF2)
        assert page._km is not None, "固件未载入"

        # 切到视觉视图
        page._view.set("visual")
        page.redraw()
        page.update_idletasks()

        def vcount():
            return sum(1 for k in page._cells
                       if isinstance(k, tuple) and k[0] == "v")

        def text(idx):
            # 每次动态取：切层 redraw 会销毁并重建按钮
            b = page._cells.get(("v", idx))
            assert b is not None, "缺少视觉格子 idx=%d" % idx
            return b.cget("text")

        assert vcount() == 86, "视觉格子数 %d != 86" % vcount()

        # Layer0：identity 基底 -> 格子显示功能名（≈键帽名）
        assert text(20) == "Q", text(20)          # Q 键
        assert text(4) == "A", text(4)            # A 键
        assert text(104) == "←", text(104)        # F13 默认输出 Left（键帽显示符号）
        assert text(106) == "Calc", text(106)     # F15 = Calc
        assert text(127).startswith("Fn"), text(127)  # Fn = MO(1)
        assert text(41) == "智能Esc", text(41)   # Esc 的特殊值 0xF700

        # 点击选中：Esc 按钮 -> 矩阵 (2, 9)
        page._cells[("v", 41)].invoke()
        assert page._selected == (2, 9), page._selected

        # 切 Layer 1：官方 LAYER 1 特征文案
        page.layer_box.current(1)
        page._on_layer_change()
        page.update_idletasks()
        assert text(20) == "BTN1", text(20)       # Q -> 鼠标键
        assert text(23) == "RGB", text(23)        # T -> RGB
        assert text(25) == "HUE", text(25)        # V -> HUE
        assert text(61) == "SRGB", text(61)       # F4 -> SRGB
        assert text(123) == "WinLK", text(123)    # Win -> Win Lock
        assert text(44) == "Mute", text(44)       # Space -> 静音
        assert text(80) == "Prev", text(80)       # Left -> 上一首
        assert text(14) == "▽", text(14)          # ` 键 TRNS

        # 切回矩阵视图：128 格 + 表头仍正常
        page._view.set("matrix")
        page.redraw()
        page.update_idletasks()
        mcells = {k: b for k, b in page._cells.items()
                  if isinstance(k, tuple) and k[0] != "v"}
        assert len(mcells) == 128, "矩阵格子数 %d != 128" % len(mcells)
    finally:
        try:
            app.shutdown()
        except Exception:
            pass
        root.destroy()


def main():
    check("A. M=HID 映射基础（锚点/唯一/覆盖）", t_mapping_basics)
    check("A. 名称表与 describe_action 修正", t_describe_and_short)
    if os.path.exists(UF2):
        check("B. 固件 layer0 逐键 0 失配", t_firmware_layer0)
        check("B. 固件 layer1 官方截图特征", t_firmware_layer1)
        check("C. UI 视觉视图渲染与点选", t_ui_visual_view)
    else:
        print("[SKIP] B/C：固件不存在 %s" % UF2)

    print("-" * 50)
    if errors:
        for name, tb in errors:
            print("FAIL:", name)
            print(tb)
        print("visual mapping tests: FAIL (%d)" % len(errors))
        return 1
    print("visual mapping tests: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
