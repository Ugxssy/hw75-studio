# -*- coding: utf-8 -*-
"""Dynamic 扩展模块页：版本查询、旋钮配置、RGB 控制、墨水屏推图。

通信走 core.usbcomm（ZMK usb_comm 协议，Report ID 1，usage 0xFF14/0x01）。
所有 HID 操作都在后台线程执行，结果写队列，主线程 after() 轮询消费。
"""
import collections
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core import eink as einkimg
from core.device import get_center
from ui import widgets as WUI
from core.usbcomm import (EFFECT_NAMES, KNOB_MODE_NAMES, RGB_BRI, RGB_BRD,
                           RGB_EFF, RGB_EFR, RGB_HUD, RGB_HUI, RGB_OFF, RGB_ON,
                           RGB_SAD, RGB_SAI, RGB_SPD, RGB_SPI, UsbCommError,
                           get_client, reset_client)

MODE_LIST = [KNOB_MODE_NAMES[i] for i in range(8)]
EFFECT_LIST = [EFFECT_NAMES[i] for i in range(4)]


class DynamicPage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=app.COLOR_BG)
        self.app = app
        self.center = get_center()
        self._q = queue.Queue()          # worker → 主线程
        self._jobs = collections.deque()   # 待执行任务（串行队列）
        self._busy = False
        self._polling = False
        self._timer = None
        self._connected = False
        self._preview_img = None         # 防止 PhotoImage 被回收
        self._img_path = None

        self._build_header()
        self._build_notebook()

    # ---------------- UI ----------------
    def _build_header(self):
        app = self.app
        head = tk.Frame(self, bg=app.COLOR_BG)
        head.pack(fill="x", padx=24, pady=(20, 6))
        tk.Label(head, text="Dynamic 模块", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        tk.Label(head,
                 text="墨水屏 + 力反馈旋钮，通过独立 USB 接口（0xFF14）在线控制——"
                      "无需刷固件、无需 Fn 组合。",
                 bg=app.COLOR_BG, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 0))

        bar = tk.Frame(head, bg=app.COLOR_BG)
        bar.pack(fill="x", pady=(8, 0))
        self.conn_label = tk.Label(bar, text="○ 未连接", bg=app.COLOR_BG,
                                   fg=app.COLOR_SUB,
                                   font=("Microsoft YaHei UI", 10, "bold"))
        self.conn_label.pack(side="left")
        WUI.button(bar, kind="secondary", text="重新连接", command=self._reconnect,
                  padx=10, pady=3,
                  font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        self.busy_label = tk.Label(bar, text="", bg=app.COLOR_BG,
                                   fg=app.ACCENT,
                                   font=("Microsoft YaHei UI", 9))
        self.busy_label.pack(side="right")

    def _build_notebook(self):
        app = self.app
        style = ttk.Style(self)
        try:
            style.configure("Dyn.TNotebook", background=app.COLOR_BG)
            style.configure("Dyn.TNotebook.Tab", font=("Microsoft YaHei UI", 10))
        except Exception:
            pass
        nb = ttk.Notebook(self, style="Dyn.TNotebook")
        nb.pack(fill="both", expand=True, padx=24, pady=(10, 14))
        self.nb = nb

        nb.add(self._tab_version(), text="  版本 · 状态  ")
        nb.add(self._tab_knob(), text="  力反馈旋钮  ")
        nb.add(self._tab_rgb(), text="  RGB 灯效  ")
        nb.add(self._tab_eink(), text="  墨水屏  ")

    # ---- Tab 1: 版本/状态 ----
    def _tab_version(self):
        app = self.app
        f = tk.Frame(self.nb, bg=app.COLOR_BG)

        card = tk.Frame(f, bg=app.COLOR_CARD, highlightthickness=1,
                        highlightbackground="#e6eaf1")
        card.pack(fill="x", padx=16, pady=(14, 0))
        self.ver_rows = {}
        for key, title in (("zephyr", "Zephyr 内核"),
                           ("zmk", "ZMK 框架"),
                           ("app", "应用层")):
            self.ver_rows[key] = self._info_row(card, title, "—")

        feat = tk.Frame(card, bg=app.COLOR_CARD)
        feat.pack(fill="x", padx=14, pady=(10, 12))
        tk.Label(feat, text="功能特性", bg=app.COLOR_CARD, fg="#374151",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        self.feat_labels = tk.Frame(feat, bg=app.COLOR_CARD)
        self.feat_labels.pack(fill="x", pady=(4, 0))

        # 电机实时状态
        mcard = tk.Frame(f, bg=app.COLOR_CARD, highlightthickness=1,
                         highlightbackground="#e6eaf1")
        mcard.pack(fill="x", padx=16, pady=(12, 0))
        tk.Label(mcard, text="旋钮电机 · 实时状态", bg=app.COLOR_CARD,
                 fg=app.COLOR_TEXT, font=("Microsoft YaHei UI", 11, "bold")
                 ).pack(anchor="w", padx=14, pady=(10, 4))
        self.motor_rows = {}
        for key, title in (("mode", "控制模式"), ("angle", "当前角度"),
                           ("velocity", "当前角速度"),
                           ("target", "目标角度 / 速度")):
            self.motor_rows[key] = self._info_row(mcard, title, "—")
        tk.Label(mcard, text="", bg=app.COLOR_CARD, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9)).pack(
            fill="x", padx=14, pady=(2, 4))
        self.motor_note = mcard.winfo_children()[-1]
        mrow = tk.Frame(mcard, bg=app.COLOR_CARD)
        mrow.pack(fill="x", padx=14, pady=(0, 10))
        WUI.button(mrow, kind="secondary", text="读取一次", command=self._load_motor,
                  padx=12, pady=4,
                  font=("Microsoft YaHei UI", 9)).pack(side="left")

        hint = tk.Label(f,
                        text="提示：Dynamic 模块与键盘是两颗独立 MCU——"
                             "键盘固件（YDKB）不管理旋钮与墨水屏，"
                             "这里的设置保存在模块自身的配置里。",
                        bg=app.COLOR_BG, fg=app.COLOR_SUB,
                        font=("Microsoft YaHei UI", 9), justify="left")
        hint.pack(anchor="w", padx=18, pady=(10, 0))
        return f

    def _info_row(self, parent, title, init):
        row = tk.Frame(parent, bg=parent.cget("bg"))
        row.pack(fill="x", padx=14, pady=(6, 0))
        bg = parent.cget("bg")
        tk.Label(row, text=title, bg=bg, fg="#374151",
                 font=("Microsoft YaHei UI", 10, "bold"), width=16, anchor="w"
                 ).pack(side="left")
        val = tk.Label(row, text=init, bg=bg, fg=self.app.COLOR_SUB,
                       font=("Microsoft YaHei UI", 10), anchor="w")
        val.pack(side="left", fill="x", expand=True)
        return val

    # ---- Tab 2: 旋钮 ----
    def _tab_knob(self):
        app = self.app
        f = tk.Frame(self.nb, bg=app.COLOR_BG)

        # 全局模式
        g = tk.LabelFrame(f, text=" 全局模式 ", bg=app.COLOR_BG,
                          fg=app.COLOR_TEXT, font=("Microsoft YaHei UI", 10))
        g.pack(fill="x", padx=16, pady=(14, 0))
        row = tk.Frame(g, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=8)
        self.knob_demo = tk.BooleanVar(value=False)
        tk.Checkbutton(row, text="演示模式（Demo）", variable=self.knob_demo,
                       bg=app.COLOR_BG, fg=app.COLOR_TEXT, selectcolor="white",
                       activebackground=app.COLOR_BG,
                       font=("Microsoft YaHei UI", 10)).pack(side="left")
        tk.Label(row, text="模式：", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 10)).pack(side="left", padx=(18, 4))
        self.knob_mode = ttk.Combobox(row, values=MODE_LIST, state="readonly",
                                      width=18, font=("Microsoft YaHei UI", 10))
        self.knob_mode.set(MODE_LIST[2])
        self.knob_mode.pack(side="left")
        WUI.button(row, kind="primary", text="应用", command=self._apply_knob_global, padx=14, pady=4, font=("Microsoft YaHei UI", 9, "bold")
                  ).pack(side="left", padx=12)

        # 分层配置
        p = tk.LabelFrame(f, text=" 分层配置（每层独立的模式 / 手感参数） ",
                          bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                          font=("Microsoft YaHei UI", 10))
        p.pack(fill="both", expand=True, padx=16, pady=(10, 14))

        cols = ("layer", "name", "active", "mode", "ppr", "torque")
        self.knob_tree = ttk.Treeview(p, columns=cols, show="headings",
                                      height=6)
        widths = {"layer": 52, "name": 96, "active": 66, "mode": 130,
                  "ppr": 80, "torque": 96}
        heads = {"layer": "层", "name": "名称", "active": "启用",
                 "mode": "模式", "ppr": "步/圈", "torque": "扭矩上限"}
        for c in cols:
            self.knob_tree.heading(c, text=heads[c])
            self.knob_tree.column(c, width=widths[c], anchor="center")
        self.knob_tree.pack(fill="x", padx=10, pady=(8, 4))
        self.knob_tree.bind("<<TreeviewSelect>>", self._on_pref_select)

        edit = tk.Frame(p, bg=app.COLOR_BG)
        edit.pack(fill="x", padx=10, pady=(2, 10))
        self.pref_active = tk.BooleanVar(value=True)
        tk.Checkbutton(edit, text="启用该层", variable=self.pref_active,
                       bg=app.COLOR_BG, fg=app.COLOR_TEXT, selectcolor="white",
                       activebackground=app.COLOR_BG,
                       font=("Microsoft YaHei UI", 10)).pack(side="left")
        tk.Label(edit, text="模式：", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 10)).pack(side="left", padx=(16, 3))
        self.pref_mode = ttk.Combobox(edit, values=MODE_LIST,
                                      state="readonly", width=17,
                                      font=("Microsoft YaHei UI", 10))
        self.pref_mode.pack(side="left")
        tk.Label(edit, text="步/圈：", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 10)).pack(side="left", padx=(12, 3))
        self.pref_ppr = tk.Spinbox(edit, from_=5, to=36, width=5,
                                   font=("Consolas", 10))
        self.pref_ppr.pack(side="left")
        tk.Label(edit, text="扭矩上限：", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 10)).pack(side="left", padx=(12, 3))
        self.pref_torque = tk.Spinbox(edit, from_=0.1, to=3.5, increment=0.1,
                                      width=5, font=("Consolas", 10))
        self.pref_torque.pack(side="left")
        WUI.button(edit, kind="success", text="更新该层", command=self._apply_pref, padx=14, pady=4, font=("Microsoft YaHei UI", 9, "bold")
                  ).pack(side="left", padx=14)
        WUI.button(edit, kind="secondary", text="读取", command=self._load_knob,
                  padx=12, pady=4,
                  font=("Microsoft YaHei UI", 9)).pack(side="left")

        self.knob_status = tk.Label(p, text="", bg=app.COLOR_BG,
                                    fg=app.COLOR_SUB,
                                    font=("Microsoft YaHei UI", 9),
                                    anchor="w")
        self.knob_status.pack(fill="x", padx=12, pady=(0, 8))
        return f

    # ---- Tab 3: RGB ----
    def _tab_rgb(self):
        app = self.app
        f = tk.Frame(self.nb, bg=app.COLOR_BG)

        g = tk.LabelFrame(f, text=" 灯效开关 / 快捷调节 ", bg=app.COLOR_BG,
                          fg=app.COLOR_TEXT, font=("Microsoft YaHei UI", 10))
        g.pack(fill="x", padx=16, pady=(14, 0))
        row = tk.Frame(g, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=8)
        for text, cmd in (("开", RGB_ON), ("关", RGB_OFF),
                          ("效果 +", RGB_EFF), ("效果 −", RGB_EFR),
                          ("亮度 +", RGB_BRI), ("亮度 −", RGB_BRD),
                          ("色相 +", RGB_HUI), ("色相 −", RGB_HUD),
                          ("饱和 +", RGB_SAI), ("饱和 −", RGB_SAD),
                          ("速度 +", RGB_SPI), ("速度 −", RGB_SPD)):
            WUI.button(row, kind="secondary", text=text,
                      command=lambda c=cmd: self._rgb_control(c),
                      padx=8, pady=4,
                      font=("Microsoft YaHei UI", 9)).pack(side="left", padx=2)

        # 精确设置
        s = tk.LabelFrame(f, text=" 精确设置（读取后可改） ", bg=app.COLOR_BG,
                          fg=app.COLOR_TEXT, font=("Microsoft YaHei UI", 10))
        s.pack(fill="x", padx=16, pady=(10, 0))
        row = tk.Frame(s, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=8)
        self.rgb_on = tk.BooleanVar(value=False)
        tk.Checkbutton(row, text="灯效开启", variable=self.rgb_on,
                       bg=app.COLOR_BG, fg=app.COLOR_TEXT, selectcolor="white",
                       activebackground=app.COLOR_BG,
                       font=("Microsoft YaHei UI", 10)).pack(side="left")
        tk.Label(row, text="效果：", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 10)).pack(side="left", padx=(14, 3))
        self.rgb_effect = ttk.Combobox(row, values=EFFECT_LIST,
                                       state="readonly", width=14,
                                       font=("Microsoft YaHei UI", 10))
        self.rgb_effect.pack(side="left")
        for name in ("H", "S", "B", "速度"):
            tk.Label(row, text=name + "：", bg=app.COLOR_BG,
                     fg=app.COLOR_TEXT,
                     font=("Microsoft YaHei UI", 10)).pack(
                side="left", padx=(10, 2))
            var = tk.IntVar(value=0)
            sp = tk.Spinbox(row, from_=0, to=365 if name == "H" else 100,
                            width=4, textvariable=var,
                            font=("Consolas", 10))
            sp.pack(side="left")
            if name == "H":
                self.rgb_h = var
            elif name == "S":
                self.rgb_s = var
            elif name == "B":
                self.rgb_b = var
            else:
                self.rgb_spd = var
        row2 = tk.Frame(s, bg=app.COLOR_BG)
        row2.pack(fill="x", padx=10, pady=(0, 8))
        WUI.button(row2, kind="secondary", text="读取当前状态", command=self._load_rgb,
                  padx=12, pady=4,
                  font=("Microsoft YaHei UI", 9)).pack(side="left")
        WUI.button(row2, kind="success", text="应用设置", command=self._apply_rgb, padx=14, pady=4, font=("Microsoft YaHei UI", 9, "bold")
                  ).pack(side="left", padx=8)

        # 指示灯
        i = tk.LabelFrame(f, text=" 指示灯（大写 / 数字 / 滚动 状态灯） ",
                          bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                          font=("Microsoft YaHei UI", 10))
        i.pack(fill="x", padx=16, pady=(10, 14))
        row = tk.Frame(i, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=8)
        self.ind_enable = tk.BooleanVar(value=False)
        tk.Checkbutton(row, text="启用指示灯", variable=self.ind_enable,
                       bg=app.COLOR_BG, fg=app.COLOR_TEXT, selectcolor="white",
                       activebackground=app.COLOR_BG,
                       font=("Microsoft YaHei UI", 10)).pack(side="left")
        tk.Label(row, text="激活亮度：", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 10)).pack(side="left", padx=(14, 3))
        self.ind_ba = tk.Spinbox(row, from_=0, to=100, width=4,
                                 font=("Consolas", 10))
        self.ind_ba.pack(side="left")
        tk.Label(row, text="未激活亮度：", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 10)).pack(side="left", padx=(10, 3))
        self.ind_bi = tk.Spinbox(row, from_=0, to=100, width=4,
                                 font=("Consolas", 10))
        self.ind_bi.pack(side="left")
        WUI.button(row, kind="secondary", text="读取", command=self._load_indicator,
                  padx=10, pady=4,
                  font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        WUI.button(row, kind="success", text="应用", command=self._apply_indicator, padx=14, pady=4, font=("Microsoft YaHei UI", 9, "bold")
                  ).pack(side="left")

        self.rgb_status = tk.Label(f, text="", bg=app.COLOR_BG,
                                   fg=app.COLOR_SUB,
                                   font=("Microsoft YaHei UI", 9), anchor="w")
        self.rgb_status.pack(fill="x", padx=18)
        return f

    # ---- Tab 4: 墨水屏 ----
    def _tab_eink(self):
        app = self.app
        f = tk.Frame(self.nb, bg=app.COLOR_BG)

        left = tk.Frame(f, bg=app.COLOR_BG)
        left.pack(side="left", fill="both", expand=True, padx=(16, 8),
                  pady=(14, 14))

        g = tk.LabelFrame(left, text=" 推送图片 ", bg=app.COLOR_BG,
                          fg=app.COLOR_TEXT, font=("Microsoft YaHei UI", 10))
        g.pack(fill="x")
        row = tk.Frame(g, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=8)
        WUI.button(row, kind="secondary", text="选择图片…", command=self._pick_image,
                  padx=12, pady=5,
                  font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.img_label = tk.Label(row, text="支持 PNG / JPG，自动转 128×296 单色",
                                  bg=app.COLOR_BG, fg=app.COLOR_SUB,
                                  font=("Microsoft YaHei UI", 9), anchor="w")
        self.img_label.pack(side="left", padx=10, fill="x", expand=True)

        row = tk.Frame(g, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=(0, 8))
        self.eink_fit = tk.BooleanVar(value=True)
        tk.Checkbutton(row, text="等比缩放居中", variable=self.eink_fit,
                       bg=app.COLOR_BG, fg=app.COLOR_TEXT, selectcolor="white",
                       activebackground=app.COLOR_BG,
                       font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.eink_invert = tk.BooleanVar(value=False)
        tk.Checkbutton(row, text="黑白反转", variable=self.eink_invert,
                       bg=app.COLOR_BG, fg=app.COLOR_TEXT, selectcolor="white",
                       activebackground=app.COLOR_BG,
                       font=("Microsoft YaHei UI", 9)).pack(side="left",
                                                           padx=(10, 0))
        self.eink_partial = tk.BooleanVar(value=False)
        tk.Checkbutton(row, text="局部刷新（更快，可能留残影）",
                       variable=self.eink_partial, bg=app.COLOR_BG,
                       fg=app.COLOR_TEXT, selectcolor="white",
                       activebackground=app.COLOR_BG,
                       font=("Microsoft YaHei UI", 9)).pack(side="left",
                                                           padx=(10, 0))
        row = tk.Frame(g, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=(0, 10))
        WUI.button(row, kind="success", text="⬆ 推送到屏幕", command=self._push_image, padx=16, pady=7, font=("Microsoft YaHei UI", 10, "bold")
                  ).pack(side="left")

        t = tk.LabelFrame(left, text=" 测试图案 ", bg=app.COLOR_BG,
                          fg=app.COLOR_TEXT, font=("Microsoft YaHei UI", 10))
        t.pack(fill="x", pady=(10, 0))
        row = tk.Frame(t, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=8)
        for text, fn in (("棋盘格", einkimg.checker_bits),
                         ("左白右黑", einkimg.split_bits_black_right),
                         ("全白（清屏）", lambda: einkimg.solid_bits(False)),
                         ("全黑", lambda: einkimg.solid_bits(True))):
            WUI.button(row, kind="secondary", text=text,
                      command=lambda f=fn: self._push_pattern(f),
                      padx=10, pady=4,
                      font=("Microsoft YaHei UI", 9)).pack(side="left",
                                                          padx=2)

        self.eink_status = tk.Label(left, text="", bg=app.COLOR_BG,
                                    fg=app.COLOR_SUB,
                                    font=("Microsoft YaHei UI", 9),
                                    anchor="w", justify="left")
        self.eink_status.pack(fill="x", pady=(10, 0))

        # 右侧预览
        right = tk.Frame(f, bg=app.COLOR_CARD, highlightthickness=1,
                         highlightbackground="#e6eaf1")
        right.pack(side="right", fill="y", padx=(8, 16), pady=(14, 14))
        tk.Label(right, text="预览 128×296", bg=app.COLOR_CARD,
                 fg=app.COLOR_SUB, font=("Microsoft YaHei UI", 9)
                 ).pack(pady=(8, 4))
        self.preview = tk.Label(right, text="暂无图片",
                                bg="#eef1f7", fg=app.COLOR_SUB,
                                width=18, height=16,
                                font=("Microsoft YaHei UI", 9))
        self.preview.pack(padx=10, pady=(0, 10))
        return f

    # ---------------- 任务执行（后台线程 + 队列） ----------------
    def _submit(self, fn, done, label="处理中…"):
        """入队一个任务；队列串行执行，避免并发打开同一 HID 句柄。"""
        self._jobs.append((fn, done, label))
        self._pump()

    def _pump(self):
        if self._busy or not self._jobs:
            return
        fn, done, label = self._jobs.popleft()
        self._busy = True
        self.busy_label.configure(text=label, fg=self.app.ACCENT)

        def worker():
            try:
                result = fn()
                self._q.put(("ok", done, result, None))
            except UsbCommError as e:
                self._q.put(("err", done, None, str(e)))
            except Exception as e:  # noqa: BLE001 — 任何异常都要回主线程
                self._q.put(("err", done, None, "%s: %s"
                             % (type(e).__name__, e)))

        threading.Thread(target=worker, daemon=True).start()
        if not self._polling:
            self._polling = True
            self._poll()

    def _poll(self):
        try:
            kind, done, result, err = self._q.get_nowait()
        except queue.Empty:
            if self.winfo_exists():
                self.after(80, self._poll)
            else:
                self._polling = False
            return
        self._busy = False
        self.busy_label.configure(text="")
        if kind == "ok":
            try:
                done(result)
            except Exception as e:  # noqa: BLE001
                self._set_status(self.busy_label, "回调错误: %s" % e,
                                 self.app.ERR)
        else:
            if "not found" in err or "未找到" in err:
                self._set_status(self.conn_label, "○ 未连接", self.app.WARN)
            self._done_error(err)
        if self._jobs:
            self._pump()
        # 无论是否还有任务，轮询链必须延续（否则结果无人消费）
        if self.winfo_exists():
            self.after(80, self._poll)
        else:
            self._polling = False

    def _done_error(self, err):
        self._set_status(self.knob_status, "✗ " + err, self.app.ERR)
        self._set_status(self.rgb_status, "✗ " + err, self.app.ERR)
        self._set_status(self.eink_status, "✗ " + err, self.app.ERR)

    @staticmethod
    def _set_status(label, text, color):
        try:
            label.configure(text=text, fg=color)
        except Exception:
            pass

    # ---------------- 连接管理 ----------------
    def _ensure_client(self):
        return get_client()

    def _reconnect(self):
        reset_client()
        self._submit(self._ensure_client, self._on_connected,
                     "正在连接…")

    def _on_connected(self, _client):
        self._connected = True
        self._set_status(self.conn_label, "● 已连接（0xFF14 通信口）",
                         self.app.OK)
        self._load_all()

    def _check_connection(self):
        dyn = self.center.snapshot()[1]
        if dyn.available and not self._connected:
            self._submit(self._ensure_client, self._on_connected,
                         "正在连接…")
        elif not dyn.available and self._connected:
            self._connected = False
            reset_client()
            self._set_status(self.conn_label, "○ 未连接", self.app.COLOR_SUB)

    # ---------------- 加载 ----------------
    def _load_all(self):
        self._submit(self._load_version_data, self._apply_version,
                     "读取版本…")
        self._submit(self._load_knob_data, self._apply_knob,
                     "读取旋钮配置…")
        self._submit(self._load_rgb_data, self._apply_rgb_state,
                     "读取灯效…")
        self._submit(self._load_indicator_data, self._apply_indicator_state,
                     "读取指示灯…")

    @staticmethod
    def _load_version_data():
        return get_client().get_version()

    def _apply_version(self, v):
        self.ver_rows["zephyr"].configure(text=v["zephyr"],
                                          fg=self.app.COLOR_TEXT)
        self.ver_rows["zmk"].configure(text=v["zmk"],
                                       fg=self.app.COLOR_TEXT)
        self.ver_rows["app"].configure(text=v["app"],
                                       fg=self.app.COLOR_TEXT)
        feat = v["features"]
        names = {"rgb": "RGB 灯效", "eink": "墨水屏", "knob": "力反馈旋钮",
                 "knob_prefs": "分层手感", "rgb_full_control": "RGB 全控制",
                 "rgb_indicator": "指示灯控制",
                 "knob_profile_switch": "旋钮配置切换",
                 "knob_spring_report": "弹簧状态回报"}
        # 清空旧标签
        for w in self.feat_labels.winfo_children():
            w.destroy()
        for key, name in names.items():
            on = feat.get(key)
            tk.Label(self.feat_labels,
                     text=("✓ " if on else "✗ ") + name,
                     bg=self.app.COLOR_CARD,
                     fg=self.app.OK if on else "#9ca3af",
                     font=("Microsoft YaHei UI", 9)).pack(
                side="left", padx=(0, 12))

    def _load_motor(self):
        """点击「读取一次」：单次读取电机实时状态（不再自动轮询）。"""
        if not self._connected:
            self._set_status(self.motor_note, "○ 未连接，无法读取",
                             self.app.WARN)
            return
        self._submit(self._load_motor_data, self._apply_motor,
                     "读取电机状态…")

    @staticmethod
    def _load_motor_data():
        return get_client().get_motor_state()

    def _apply_motor(self, m):
        modes = {0: "力矩 TORQUE", 1: "速度 VELOCITY", 2: "角度 ANGLE"}
        self.motor_rows["mode"].configure(
            text=modes.get(m["control_mode"], str(m["control_mode"])),
            fg=self.app.COLOR_TEXT)
        self.motor_rows["angle"].configure(
            text="%.2f °" % m["current_angle"], fg=self.app.COLOR_TEXT)
        self.motor_rows["velocity"].configure(
            text="%.3f rad/s" % m["current_velocity"],
            fg=self.app.COLOR_TEXT)
        self.motor_rows["target"].configure(
            text="%.2f ° / %.3f rad/s" % (m["target_angle"],
                                          m["target_velocity"]),
            fg=self.app.COLOR_TEXT)
        self.motor_note.configure(
            text="目标电压 %.3f V · 点击「读取一次」可刷新" % m["target_voltage"])

    # ---- 旋钮 ----
    @staticmethod
    def _load_knob_data():
        return get_client().get_knob_config()

    def _apply_knob(self, cfg):
        self.knob_demo.set(bool(cfg["demo"]))
        self.knob_mode.set(MODE_LIST[cfg["mode"]])
        self.knob_tree.delete(*self.knob_tree.get_children())
        for p in cfg["prefs"]:
            self.knob_tree.insert("", "end", iid=str(p["layer_id"]), values=(
                p["layer_id"], p["layer_name"] or "—",
                "✓" if p["active"] else "✗",
                KNOB_MODE_NAMES.get(p["mode"], str(p["mode"])),
                p["ppr"], "%.2f" % p["torque_limit"]))
        self._set_status(self.knob_status, "已读取 %d 层配置"
                         % len(cfg["prefs"]), self.app.OK)

    def _load_knob(self):
        self._submit(self._load_knob_data, self._apply_knob,
                     "读取旋钮配置…")

    def _on_pref_select(self, _e=None):
        sel = self.knob_tree.selection()
        if not sel:
            return
        vals = self.knob_tree.item(sel[0], "values")
        self.pref_active.set(vals[2] == "✓")
        self.pref_mode.set(vals[3])
        self.pref_ppr.delete(0, "end")
        self.pref_ppr.insert(0, vals[4])
        self.pref_torque.delete(0, "end")
        self.pref_torque.insert(0, vals[5])

    def _apply_knob_global(self):
        demo = self.knob_demo.get()
        mode = MODE_LIST.index(self.knob_mode.get())

        def job():
            get_client().set_knob_config(demo, mode)
            return get_client().get_knob_config()

        def done(cfg):
            self._apply_knob(cfg)
            self._set_status(self.knob_status,
                             "✓ 全局模式已更新（保存在模块内）",
                             self.app.OK)

        self._submit(job, done, "写入旋钮配置…")

    def _apply_pref(self):
        sel = self.knob_tree.selection()
        if not sel:
            messagebox.showinfo("未选择层", "请先在列表中选择要修改的层。")
            return
        layer_id = int(sel[0])
        active = self.pref_active.get()
        mode = MODE_LIST.index(self.pref_mode.get())
        try:
            ppr = int(self.pref_ppr.get())
            torque = float(self.pref_torque.get())
        except ValueError:
            messagebox.showerror("参数错误", "步/圈须为整数，扭矩须为数字。")
            return

        def job():
            get_client().update_knob_pref(layer_id, active, mode, ppr, torque)
            return get_client().get_knob_config()

        def done(cfg):
            self._apply_knob(cfg)
            self._set_status(self.knob_status,
                             "✓ 第 %d 层已更新" % layer_id, self.app.OK)

        self._submit(job, done, "写入分层配置…")

    # ---- RGB ----
    @staticmethod
    def _load_rgb_data():
        return get_client().get_rgb_state()

    @staticmethod
    def _load_indicator_data():
        return get_client().get_indicator()

    def _apply_rgb_state(self, st):
        self.rgb_on.set(bool(st["on"]))
        self.rgb_effect.set(EFFECT_LIST[st["effect"]])
        self.rgb_h.set(st["h"])
        self.rgb_s.set(st["s"])
        self.rgb_b.set(st["b"])
        self.rgb_spd.set(st["speed"])
        self._set_status(self.rgb_status,
                         "当前：%s · H%d S%d B%d · 速度 %d"
                         % ("开" if st["on"] else "关", st["h"], st["s"],
                            st["b"], st["speed"]), self.app.OK)

    def _apply_indicator_state(self, st):
        self.ind_enable.set(bool(st["enable"]))
        self.ind_ba.delete(0, "end")
        self.ind_ba.insert(0, st["brightness_active"])
        self.ind_bi.delete(0, "end")
        self.ind_bi.insert(0, st["brightness_inactive"])

    def _load_rgb(self):
        self._submit(self._load_rgb_data, self._apply_rgb_state,
                     "读取灯效…")

    def _load_indicator(self):
        self._submit(self._load_indicator_data, self._apply_indicator_state,
                     "读取指示灯…")

    def _rgb_control(self, command):
        def job():
            get_client().rgb_control(command)
            return get_client().get_rgb_state()

        self._submit(job, self._apply_rgb_state, "发送灯效命令…")

    def _apply_rgb(self):
        on = self.rgb_on.get()
        h, s = self.rgb_h.get(), self.rgb_s.get()
        b, spd = self.rgb_b.get(), self.rgb_spd.get()
        effect = EFFECT_LIST.index(self.rgb_effect.get())

        def job():
            return get_client().set_rgb_state(on, h=h, s=s, b=b,
                                              effect=effect, speed=spd)

        def done(st):
            self._apply_rgb_state(st)
            self._set_status(self.rgb_status, "✓ 灯效已写入", self.app.OK)

        self._submit(job, done, "写入灯效…")

    def _apply_indicator(self):
        en = self.ind_enable.get()
        try:
            ba = int(self.ind_ba.get())
            bi = int(self.ind_bi.get())
        except ValueError:
            messagebox.showerror("参数错误", "亮度须为 0–100 的整数。")
            return

        def job():
            return get_client().set_indicator(enable=en, bright_active=ba,
                                              bright_inactive=bi)

        def done(st):
            self._apply_indicator_state(st)
            self._set_status(self.rgb_status, "✓ 指示灯已写入",
                             self.app.OK)

        self._submit(job, done, "写入指示灯…")

    # ---- 墨水屏 ----
    def _pick_image(self):
        path = filedialog.askopenfilename(
            title="选择要推送到墨水屏的图片",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp *.gif"),
                       ("所有文件", "*.*")])
        if not path:
            return
        try:
            bits, ppm = einkimg.image_to_bits(
                path, invert=self.eink_invert.get(),
                fit=self.eink_fit.get())
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("图片处理失败", str(e))
            return
        self._img_path = path
        self._preview_bits = bits
        self._show_preview(ppm)
        self.img_label.configure(
            text="%s  → 4736 字节单色位图" % path.split("/")[-1].split("\\")[-1],
            fg=self.app.COLOR_TEXT)
        self._set_status(self.eink_status,
                         "预览就绪，点「推送到屏幕」发送。", self.app.COLOR_SUB)

    def _show_preview(self, ppm):
        try:
            img = tk.PhotoImage(data=ppm)
            # PhotoImage 最大可直接显示；缩放由 tkinter 自带限制，原图即 128x296
            self._preview_img = img
            self.preview.configure(image=img, text="", width=128, height=296)
        except Exception:
            self.preview.configure(image="", text="预览失败")

    def _push_image(self):
        if not getattr(self, "_preview_bits", None):
            messagebox.showinfo("未选择图片", "请先选择一张图片。")
            return
        bits = self._preview_bits
        partial = self.eink_partial.get()

        def job():
            return get_client().set_eink_image(
                bits, img_id=1, partial=partial, timeout=15.0)

        def done(_r):
            self._set_status(self.eink_status,
                             "✓ 已推送（%s）" % ("局部" if partial else "全屏刷新"),
                             self.app.OK)

        self._submit(job, done, "推送中…（全屏刷新约 3–8 秒）")

    def _push_pattern(self, fn):
        try:
            bits = fn()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("生成失败", str(e))
            return

        def job():
            return get_client().set_eink_image(bits, img_id=2, partial=False,
                                               timeout=15.0)

        def done(_r):
            self._set_status(self.eink_status, "✓ 测试图案已推送。",
                             self.app.OK)

        self._submit(job, done, "推送图案…")

    # ---------------- 生命周期 ----------------
    def on_show(self):
        self._check_connection()
        self._timer = self.after(2000, self._auto_check)

    def on_hide(self):
        t = self._timer
        if t:
            try:
                self.after_cancel(t)
            except Exception:
                pass
            self._timer = None

    def _auto_check(self):
        if not self.winfo_exists():
            return
        self._check_connection()
        self._timer = self.after(2000, self._auto_check)
