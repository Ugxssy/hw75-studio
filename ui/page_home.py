# -*- coding: utf-8 -*-
"""设备总览页：键盘 / Dynamic / Bootloader 状态卡片 + 实时刷新。

视觉：浅色页面底 + 白色圆角卡片（WUI.card）+ 圆角 CTA 按钮（theme.button）。
"""
import tkinter as tk
from tkinter import ttk

from core.device import get_center
from ui import theme
from ui import widgets as WUI


class HomePage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=app.COLOR_BG)
        self.app = app
        self.center = get_center()

        head = tk.Frame(self, bg=app.COLOR_BG)
        head.pack(fill="x", padx=28, pady=(20, 4))
        tk.Label(head, text="设备总览", bg=app.COLOR_BG, fg=theme.INK,
                 font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        tk.Label(head, text="自动探测键盘主体、Dynamic 扩展模块与刷写模式",
                 bg=app.COLOR_BG, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(4, 0))

        # 内容可滚动（窗口较矮时 CTA 按钮不被裁掉）
        cv = tk.Canvas(self, bg=app.COLOR_BG, highlightthickness=0, bd=0)
        cv.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(self, orient="vertical", command=cv.yview)
        sb.pack(side="right", fill="y")
        cv.configure(yscrollcommand=sb.set)
        body = tk.Frame(cv, bg=app.COLOR_BG)
        win = cv.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>",
                  lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>",
                lambda e: cv.itemconfigure(win, width=e.width))
        for w in (cv, body):
            w.bind("<MouseWheel>",
                   lambda e: cv.yview_scroll(int(-1 * (e.delta / 120)),
                                             "units"))

        self.grid_wrap = tk.Frame(body, bg=app.COLOR_BG)
        self.grid_wrap.pack(fill="x", padx=28, pady=(10, 0))

        self.cards = {}
        for key, title in (("kb", "键盘主体"), ("dyn", "Dynamic 扩展模块"),
                           ("boot", "Bootloader 刷写模式")):
            card = self._card(title)
            card.pack(fill="x", pady=(0, 12))
            self.cards[key] = card

        # 详情按钮区（主色 / 次要）
        btn_row = tk.Frame(body, bg=app.COLOR_BG)
        btn_row.pack(fill="x", padx=28, pady=(4, 20))
        self.btn_test = WUI.button(btn_row, text="开始按键测试 →",
                                   command=lambda: app.show("test"),
                                   kind="primary")
        self.btn_test.pack(side="left")
        self.btn_dyn = WUI.button(btn_row, text="Dynamic 模块控制 →",
                                  command=lambda: app.show("dynamic"),
                                  kind="secondary")
        self.btn_dyn.pack(side="left", padx=10)
        self.btn_fw = WUI.button(btn_row, text="固件助手 →",
                                 command=lambda: app.show("firmware"),
                                 kind="secondary")
        self.btn_fw.pack(side="left")

        self._timer = None
        self._last = {}

    def _card(self, title):
        """圆角状态卡：标题（藏蓝）+ 正文 + 状态行。"""
        outer, inner = WUI.card(self.grid_wrap, title=title, pad=14)
        body = tk.Label(inner, text="", bg=theme.CARD,
                        fg=theme.mix(theme.INK, theme.MUTED, 0.45),
                        font=("Consolas", 10), anchor="w", justify="left")
        body.pack(fill="x")
        status = tk.Label(inner, text="", bg=theme.CARD,
                          font=("Microsoft YaHei UI", 10, "bold"), anchor="w")
        status.pack(fill="x", pady=(6, 0))
        outer.body = body
        outer.status = status
        return outer

    # ---------- 生命周期 ----------
    def on_show(self):
        self.refresh()
        self._tick()

    def on_hide(self):
        if self._timer:
            try:
                self.after_cancel(self._timer)
            except Exception:
                pass
            self._timer = None

    def _tick(self):
        self.refresh()
        self._timer = self.after(1500, self._tick)

    def refresh(self):
        app = self.app
        kb, dyn, boot = self.center.snapshot()

        # 键盘卡片
        c = self.cards["kb"]
        if kb.connected:
            fw = {"YDKB": "YDKB 正式固件（USB_D）", "Vial": "Vial 固件（VIAL_D）",
                  "ZMK": "ZMK 固件"}.get(kb.firmware, kb.firmware)
            lines = ["产品名 : %s" % (kb.product or "-"),
                     "固件   : %s" % fw,
                     "HID 接口 : %d 个" % len(kb.ports),
                     "通信能力 : 无在线接口（改键/灯效走 Fn 组合键，本软件提供软件级替代）"]
            self._set(c, "● 已连接", app.OK, "\n".join(lines))
        else:
            self._set(c, "○ 未连接", app.WARN,
                      "未检测到 0xFEED:0x2275。请检查 USB 线缆；\n若处于刷写模式（按住 Fn 插线），请先退出。")

        # Dynamic 卡片
        c = self.cards["dyn"]
        if dyn.available:
            lines = ["产品名 : %s" % (dyn.product or "-"),
                     "通信口 : usage_page=0xFF14 usage=0x01 (Report ID 1)",
                     "能力   : 墨水屏推图 / 旋钮力反馈配置 / RGB 控制 / 版本查询",
                     "固件   : ZMK（usb_comm 协议，可在线控制）"]
            self._set(c, "● 已连接 · 可在线控制", app.OK, "\n".join(lines))
        elif dyn.connected:
            self._set(c, "△ 已连接（通信口缺失）", app.WARN,
                      "检测到 Dynamic 设备但无 0xFF14 接口，\n可能被其他程序占用或固件异常。")
        else:
            self._set(c, "○ 未连接", app.WARN,
                      "未检测到 0x1D50:0x615E。Dynamic 模块为左侧扩展\n（墨水屏 + 力反馈旋钮），插上即识别。")

        # Bootloader 卡片
        c = self.cards["boot"]
        if boot.connected:
            lines = []
            for d in boot.drives:
                lines.append("盘符 %s  卷标 %s" % (d["root"], d["label"] or "(无)"))
                names = [f["name"] for f in d["files"]][:8]
                if names:
                    lines.append("   文件: " + ", ".join(names))
            self._set(c, "● 检测到可移动磁盘", app.OK,
                      "\n".join(lines) +
                      "\n保持 Fn 按住插线即可进入刷写模式；刷完自动重启。")
        else:
            self._set(c, "○ 未进入刷写模式", app.COLOR_SUB,
                      "刷写方法：断开键盘 → 按住 Fn 插入 USB 线 →\n出现 U 盘后把固件 .bin 拖进去（详见固件助手）。")

    @staticmethod
    def _set(card, status_text, color, body_text):
        card.status.configure(text=status_text, fg=color)
        card.body.configure(text=body_text)
