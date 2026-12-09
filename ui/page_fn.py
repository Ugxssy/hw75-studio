# -*- coding: utf-8 -*-
"""Fn 速查页：YDKB 固件内置快捷键 + ZMK 固件 Fn 层 + 通用说明。

数据来源：
  - YDKB 官方文档 ydkb.github.io/help（nkro_game / rgblight / device-switching 等）
  - ref/hw75_keyboard.keymap（ZMK 参考固件 Fn 层权威定义）
  - ref/hw75_dynamic.keymap（Dynamic 触摸条/旋钮层）
"""
import tkinter as tk
from tkinter import ttk


# ---------- 数据 ----------
# YDKB 正式固件内置快捷键（无需配置，固件自带）
YDKB_SHORTCUTS = [
    ("全键无冲切换", "左 Shift + 右 Shift + N",
     "USB 下在 NKRO 与 6KRO 之间切换；蓝牙模式恒为 6KRO"),
    ("USB / 蓝牙切换", "左 Shift + 右 Shift + U",
     "BLE 系列：有线与蓝牙输出互切（插 USB 时自动切到 USB）"),
    ("电量显示", "左 Shift + 右 Shift + V",
     "BLE 系列：键盘以按键形式输出当前电量"),
    ("清除蓝牙配对", "左 Shift + 右 Shift + R",
     "BLE 系列：清除已配对设备，用于重新配对（部分固件为 +LCtrl+R）"),
    ("进入刷写模式", "按住 Fn 插入 USB 线",
     "出现 U 盘后把固件拖入即可，拷完自动重启"),
    ("Esc / ~ 增强键", "单按 Esc 输出 Esc，Shift + Esc 输出 ~",
     "需在 ydkb.io 勾选「Esc 与 ~」增强功能"),
]

# YDKB 灯光控制（按键需在 ydkb.io 分配到键盘）
YDKB_LIGHT = [
    ("RGB 开关", "分配「RGB开关」增强键", "单击切换灯效开/关"),
    ("RGB 模式 ±", "分配「RGB模式加」，配合 Shift 反向",
     "Shift + 模式加 = 模式减；模式 1 固定颜色，其余为呼吸/变色/蛇形等"),
    ("色相 / 饱和 / 明度 ±", "分配对应增强键，Shift 反向",
     "色相 Hue 调颜色，饱和 Saturation 调浓淡，明度 Brightness 调亮暗"),
    ("单色背光", "分配背光开/关、亮度 ± 增强键",
     "仅单色背光键盘适用"),
]

# ZMK 参考固件 Fn 层（ref/hw75_keyboard.keymap）
ZMK_FN = [
    ("显示", [
        ("Fn + F1", "亮度减"),
        ("Fn + F2", "亮度加"),
    ]),
    ("媒体", [
        ("Fn + F7", "上一曲"),
        ("Fn + F8", "播放 / 暂停"),
        ("Fn + F9", "下一曲"),
        ("Fn + F10", "静音"),
        ("Fn + F11", "音量减"),
        ("Fn + F12", "音量加"),
    ]),
    ("RGB 灯效", [
        ("Fn + Tab", "灯效开关"),
        ("Fn + Q / A", "切换效果 下一个 / 上一个"),
        ("Fn + W / S", "亮度 加 / 减"),
        ("Fn + E / D", "色相 加 / 减"),
        ("Fn + R / F", "饱和 加 / 减"),
        ("Fn + T / G", "速度 加 / 减"),
    ]),
    ("触摸条（Dynamic）", [
        ("Fn + 触摸条左端", "音量减"),
        ("Fn + 触摸条右端", "音量加"),
    ]),
]

# Dynamic 旋钮（ref/hw75_dynamic.keymap + 真机回读）
DYNAMIC_KNOB = [
    ("音量", "编码器模式 · 35 步/圈", "旋转调音量，按下切上一曲/下一曲"),
    ("滚动", "编码器模式 · 60 步/圈", "旋转滚动页面"),
    ("窗口", "弹簧模式 · 24 步/圈", "旋转切换 Alt+Tab 任务窗口（带弹簧回弹）"),
    ("上下", "编码器模式 · 24 步/圈", "旋转输出 ↑ / ↓ 方向键"),
    ("左右", "编码器模式 · 24 步/圈", "旋转输出 ← / → 方向键"),
]

TIPS = [
    "YDKB 正式固件没有任何通信接口——Fn 层的具体键位由你在 ydkb.io 生成固件时"
    "的配置决定，软件无法读取。本页收录的是固件内置、无需配置的快捷键。",
    "若刷的是 ZMK 固件（产品名带 VIAL/ZMK 前缀），Fn 层见「ZMK 固件」标签，"
    "与 ref/hw75_keyboard.keymap 一致。",
    "改键、宏、按应用映射不依赖固件——在「改键 · 宏」页配置即可，"
    "对 YDKB / ZMK 固件都生效。",
    "Dynamic 模块（墨水屏 + 力反馈旋钮）走独立 USB 接口，可在「Dynamic 模块」"
    "页在线配置旋钮模式、灯效与墨水屏画面。",
]


class FnPage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=app.COLOR_BG)
        self.app = app

        head = tk.Frame(self, bg=app.COLOR_BG)
        head.pack(fill="x", padx=24, pady=(20, 6))
        tk.Label(head, text="Fn 速查", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        tk.Label(head,
                 text="按固件类型分列：YDKB 内置快捷键（免配置）、ZMK Fn 层"
                      "（刷 ZMK 固件后适用）、Dynamic 模块操作。",
                 bg=app.COLOR_BG, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 0))

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=24, pady=(8, 14))

        nb.add(self._build_ydkb(), text="  YDKB 固件快捷键  ")
        nb.add(self._build_zmk(), text="  ZMK 固件 Fn 层  ")
        nb.add(self._build_dynamic(), text="  Dynamic 模块  ")
        nb.add(self._build_tips(), text="  说明  ")

    # ---------- 组件 ----------
    def _scroll(self, parent):
        """返回 (frame, inner)：带滚动条的容器。"""
        canvas = tk.Canvas(parent, bg=self.app.COLOR_CARD, highlightthickness=0)
        sb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=self.app.COLOR_CARD)
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # 视口宽度随窗口自适应
        inner.bind("<Configure>",
                   lambda e: canvas.itemconfigure("all", width=e.width))
        # 鼠标滚轮
        def _wheel(e):
            canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        for w in (canvas, inner):
            w.bind("<MouseWheel>", _wheel)
        return inner

    def _section(self, parent, title, note=""):
        app = self.app
        box = tk.Frame(parent, bg=app.COLOR_CARD)
        box.pack(fill="x", padx=16, pady=(12, 0))
        tk.Label(box, text=title, bg=app.COLOR_CARD, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w")
        if note:
            tk.Label(box, text=note, bg=app.COLOR_CARD, fg=app.COLOR_SUB,
                     font=("Microsoft YaHei UI", 9), justify="left",
                     wraplength=760).pack(anchor="w", pady=(2, 4))
        return box

    def _table(self, parent, rows, w_key=170, w_desc=560):
        """三列：名称 | 组合键 | 说明。"""
        app = self.app
        hdr = tk.Frame(parent, bg=app.COLOR_CARD)
        hdr.pack(fill="x", pady=(4, 2))
        for text, w in (("名称", 150), ("按键 / 操作", w_key), ("说明", w_desc)):
            tk.Label(hdr, text=text, bg=app.COLOR_CARD, fg=app.COLOR_SUB,
                     font=("Microsoft YaHei UI", 9, "bold"),
                     width=w // 7, anchor="w").pack(side="left", padx=(8, 4))
        for i, row in enumerate(rows):
            if len(row) == 2:          # (组合键, 说明)：名称列留空
                a, b, c = "", row[0], row[1]
            else:
                a, b, c = row
            r = tk.Frame(parent, bg="#f8fafc" if i % 2 else app.COLOR_CARD)
            r.pack(fill="x", ipady=4)
            tk.Label(r, text=a, bg=r["bg"], fg=app.COLOR_TEXT,
                     font=("Microsoft YaHei UI", 10, "bold"),
                     width=21, anchor="w").pack(side="left", padx=8)
            tk.Label(r, text=b, bg=r["bg"], fg=app.ACCENT,
                     font=("Consolas", 10), width=24, anchor="w"
                     ).pack(side="left", padx=4)
            tk.Label(r, text=c, bg=r["bg"], fg="#374151",
                     font=("Microsoft YaHei UI", 9), anchor="w",
                     justify="left", wraplength=540
                     ).pack(side="left", fill="x", expand=True, padx=4)

    # ---------- YDKB ----------
    def _build_ydkb(self):
        app = self.app
        wrap = tk.Frame(self, bg=app.COLOR_CARD)
        inner = self._scroll(wrap)

        s = self._section(inner, "内置快捷键",
                          "以下组合由 YDKB 固件直接实现，无需在 ydkb.io 配置，"
                          "刷入固件即可用。")
        self._table(s, YDKB_SHORTCUTS)

        s = self._section(inner, "灯光控制",
                          "YDKB 的 RGB 控制键需先在 ydkb.io 的「灯光及增强功能」里"
                          "分配到具体按键；配合 Shift 可反向（加→减）。")
        self._table(s, YDKB_LIGHT, w_key=250)

        s = self._section(inner, "其他增强功能")
        more = [
            ("火力模式", "分配「火力模式」增强键",
             "按住连发，松开停止，适合游戏"),
            ("启动快捷方式", "分配序号 00–99",
             "配合 Win+R：把快捷方式放进环境变量目录，按序号即启动"),
            ("Win 键锁定", "分配「Win Lock」增强键",
             "锁定 Windows 键，配套指示灯亮起"),
            ("指示灯 LEDMAP", "在 ydkb.io「LEDMAP」页配置",
             "Num/Caps/Scroll、层指示、工作模式等可自定义"),
        ]
        self._table(s, more, w_key=250)
        tk.Label(inner, text="", bg=app.COLOR_CARD).pack(pady=8)
        return wrap

    # ---------- ZMK ----------
    def _build_zmk(self):
        app = self.app
        wrap = tk.Frame(self, bg=app.COLOR_CARD)
        inner = self._scroll(wrap)

        s = self._section(inner, "Fn 层组合（hw75_keyboard.keymap）",
                          "刷入 ZMK 固件（xingrz/zmk-config_helloword_hw-75）后适用；"
                          "YDKB 固件下这些组合无效。")
        for group, rows in ZMK_FN:
            tk.Label(s, text="◆ " + group, bg=app.COLOR_CARD, fg=app.ACCENT,
                     font=("Microsoft YaHei UI", 10, "bold")
                     ).pack(anchor="w", pady=(8, 2))
            self._table(s, rows, w_key=210, w_desc=520)

        s2 = self._section(inner, "灯光模式速览",
                           "ZMK 灯效模式循环顺序（Fn+Q 正向 / Fn+A 反向）。")
        modes = [
            ("1", "常亮 SOLID", "配合 Fn+E/D 调色相"),
            ("2", "呼吸 BREATHE", "Fn+W/S 调亮度"),
            ("3", "光谱 SPECTRUM", "自动循环颜色"),
            ("4", "旋涡 SWIRL", "Fn+T/G 调速度"),
        ]
        self._table(s2, modes, w_key=210, w_desc=520)
        tk.Label(inner, text="", bg=app.COLOR_CARD).pack(pady=8)
        return wrap

    # ---------- Dynamic ----------
    def _build_dynamic(self):
        app = self.app
        wrap = tk.Frame(self, bg=app.COLOR_CARD)
        inner = self._scroll(wrap)

        s = self._section(inner, "力反馈旋钮 · 5 种模式",
                          "旋钮模式与层可在「Dynamic 模块」页在线修改；"
                          "下表为固件默认配置（真机回读一致）。")
        rows = [(n, m, d) for n, m, d in DYNAMIC_KNOB]
        self._table(s, rows, w_key=250, w_desc=480)

        s2 = self._section(inner, "墨水屏",)
        eink = [
            ("推送图片", "Dynamic 模块页 → 墨水屏",
             "选一张图转成 128×296 单色推送到屏幕"),
            ("测试图案", "Dynamic 模块页 → 棋盘格",
             "推送黑白棋盘验证链路，可随时用图片覆盖"),
        ]
        self._table(s2, eink, w_key=250, w_desc=480)
        tk.Label(inner, text="", bg=app.COLOR_CARD).pack(pady=8)
        return wrap

    # ---------- 说明 ----------
    def _build_tips(self):
        app = self.app
        wrap = tk.Frame(self, bg=app.COLOR_CARD)
        inner = self._scroll(wrap)
        s = self._section(inner, "关于本页")
        for i, t in enumerate(TIPS, 1):
            tk.Label(s, text="%d. %s" % (i, t), bg=app.COLOR_CARD,
                     fg="#374151", font=("Microsoft YaHei UI", 10),
                     justify="left", wraplength=720, anchor="w"
                     ).pack(fill="x", pady=4, anchor="w")
        tk.Label(inner, text="", bg=app.COLOR_CARD).pack(pady=8)
        return wrap
