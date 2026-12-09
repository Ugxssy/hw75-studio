# -*- coding: utf-8 -*-
"""共享 UI 控件与工具函数（配列编辑 / 仪表盘等页面复用）。

颜色与字体对齐 ui/theme.py 的全局调色板（源自瀚文75 实物配色）。
"""
import tkinter as tk
from tkinter import ttk, messagebox

from ui import theme

# --------------------------------------------------------------------------
# 颜色 / 字体（对齐 theme 调色板）
# --------------------------------------------------------------------------
C_BG = theme.BG
C_CARD = theme.PAPER
C_ACCENT = theme.MINT
C_OK = theme.OK
C_WARN = theme.WARN
C_ERR = theme.ERR
C_TEXT = theme.INK
C_MUTED = theme.MUTED
C_BORDER = theme.LINE
C_NAVY = theme.INK
C_ACCENT_SOFT = theme.MINT_SOFT
C_CREAM = theme.CREAM
C_FIELD = theme.FIELD

FONT_H2 = ("Microsoft YaHei UI", 12, "bold")
FONT_BODY = ("Microsoft YaHei UI", 10)
FONT_SMALL = ("Microsoft YaHei UI", 9)
FONT_MONO = ("Consolas", 10)

# 自绘控件（对外别名，页面统一从这里拿）
button = theme.button
Button = theme.Button
Chip = theme.Chip
Segmented = theme.Segmented
Switch = theme.Switch
Tabs = theme.Tabs


# --------------------------------------------------------------------------
# 容器控件
# --------------------------------------------------------------------------
def card(parent, title=None, subtitle=None, pad=16, bg=None, radius=14):
    """带标题的圆角卡片容器，返回 (外框, 内容框)。

    圆角用 Canvas 绘制：外框底色取父容器（四角融合），卡片主体为纸白 +
    细描边；标题为墨色加粗，副标题为次要色。
    """
    bg = bg or C_CARD
    base = theme.parent_bg(parent)
    outer = tk.Frame(parent, bg=base)
    cvs = tk.Canvas(outer, bg=base, highlightthickness=0, bd=0)
    cvs.place(relx=0, rely=0, relwidth=1, relheight=1)
    inner = tk.Frame(outer, bg=bg)
    inner.pack(fill="both", expand=True, padx=pad, pady=pad)

    if title:
        row = tk.Frame(inner, bg=bg)
        row.pack(fill="x", pady=(0, 10))
        tk.Label(row, text=title, bg=bg, fg=C_TEXT,
                 font=FONT_H2).pack(side="left")
        if subtitle:
            tk.Label(row, text=subtitle, bg=bg, fg=C_MUTED,
                     font=FONT_SMALL).pack(side="left", padx=(10, 0),
                                           pady=(3, 0))

    def _redraw(_e=None):
        w, h = outer.winfo_width(), outer.winfo_height()
        if w < 6 or h < 6:
            return
        cvs.delete("shape")
        theme.rounded_rect(cvs, 0.5, 0.5, w - 1, h - 1, r=radius,
                           fill=bg, outline=C_BORDER, width=1,
                           tags=("shape",))

    outer.bind("<Configure>", _redraw)
    return outer, inner


def label(parent, text, muted=False, font=None, bg=None):
    return tk.Label(parent, text=text, bg=bg or C_CARD,
                    fg=C_MUTED if muted else C_TEXT, font=font or FONT_BODY)


# --------------------------------------------------------------------------
# 对话框
# --------------------------------------------------------------------------
def info(parent, msg, title="提示"):
    messagebox.showinfo(title, msg, parent=parent)


def warn(parent, msg, title="注意"):
    messagebox.showwarning(title, msg, parent=parent)


def error(parent, msg, title="错误"):
    messagebox.showerror(title, msg, parent=parent)


def confirm(parent, msg, title="确认"):
    return messagebox.askyesno(title, msg, parent=parent)


# --------------------------------------------------------------------------
# 键值选择器
# --------------------------------------------------------------------------
class KeycodePicker(tk.Toplevel):
    """从键码表中挑选一个 action 值。"""

    def __init__(self, parent, keycodes, title="选择按键功能", initial=None):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=C_BG)
        self.geometry("720x560")
        self.transient(parent)
        self.result = None

        self.by_value = keycodes.get("by_value", {})
        self.by_name = keycodes.get("by_name", {})

        top = tk.Frame(self, bg=C_BG)
        top.pack(fill="x", padx=12, pady=(12, 6))
        tk.Label(top, text="搜索：", bg=C_BG, font=FONT_BODY).pack(side="left")
        self.search = ttk.Entry(top)
        self.search.pack(side="left", fill="x", expand=True, padx=(4, 8))
        self.search.bind("<KeyRelease>", lambda e: self._refresh())
        tk.Label(top, text="或直接输入十六进制值：", bg=C_BG,
                 font=FONT_SMALL, fg=C_MUTED).pack(side="left")
        self.hexentry = ttk.Entry(top, width=8)
        self.hexentry.pack(side="left", padx=4)

        # 常用快捷
        quick = tk.Frame(self, bg=C_BG)
        quick.pack(fill="x", padx=12, pady=(0, 6))
        for text, val in [("NO", 0xFF00), ("TRNS", 0x0001),
                          ("A", 4), ("Esc", 41), ("Space", 44),
                          ("Enter", 40), ("BS", 42), ("LShift", 0xE1),
                          ("LCtrl", 0xE0), ("MO(1)", 0xA1F1)]:
            ttk.Button(quick, text=text, width=7,
                       command=lambda v=val: self._pick(v)).pack(
                side="left", padx=2)

        mid = tk.Frame(self, bg=C_BG)
        mid.pack(fill="both", expand=True, padx=12, pady=6)

        cols = ("value", "name", "kind")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", height=18)
        self.tree.heading("value", text="数值 (hex)")
        self.tree.heading("name", text="名称")
        self.tree.heading("kind", text="类型")
        self.tree.column("value", width=90, anchor="center")
        self.tree.column("name", width=340)
        self.tree.column("kind", width=180)
        vsb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self._pick_selected())
        self.tree.bind("<Return>", lambda e: self._pick_selected())

        bot = tk.Frame(self, bg=C_BG)
        bot.pack(fill="x", padx=12, pady=(6, 12))
        self.preview = tk.Label(bot, text="", bg=C_BG, font=FONT_SMALL,
                                fg=C_MUTED)
        self.preview.pack(side="left")
        ttk.Button(bot, text="确定", command=self._pick_selected).pack(
            side="right", padx=(6, 0))
        ttk.Button(bot, text="取消", command=self.destroy).pack(side="right")

        self._all = self._build_list()
        self._refresh()
        self.search.focus_set()

    def _build_list(self):
        from core import keymap as KM
        rows = []
        for k, name in self.by_value.items():
            try:
                v = int(k, 0)
            except ValueError:
                continue
            rows.append((v, name, KM.action_kind_name(v)))
        base = [
            (0xFF00, "NO（无功能）", "特殊"),
            (0x0001, "TRNS（透传下层）", "特殊"),
            (0x0000, "未设置", "特殊"),
        ]
        have = set(v for v, _, _ in rows)
        for v, n, k in base:
            if v not in have:
                rows.append((v, n, k))
        rows.sort(key=lambda r: (r[2], r[0]))
        return rows

    def _refresh(self):
        q = self.search.get().strip().lower()
        self.tree.delete(*self.tree.get_children())
        n = 0
        for v, name, kind in self._all:
            if q and q not in name.lower() and q not in ("0x%04x" % v) \
                    and q not in kind.lower():
                continue
            self.tree.insert("", "end", iid=str(v),
                             values=("0x%04X" % v, name, kind))
            n += 1
            if n >= 800:
                break
        self.preview.configure(
            text="共 %d 项%s" % (n, "（已截断，请缩小搜索范围）" if n >= 800 else ""))

    def _pick_selected(self):
        sel = self.tree.selection()
        if not sel:
            hx = self.hexentry.get().strip()
            if hx:
                try:
                    self._pick(int(hx, 0))
                    return
                except ValueError:
                    warn(self, "无法解析十六进制值：%r" % hx)
                    return
            warn(self, "请先选择一个按键功能")
            return
        self._pick(int(sel[0]))

    def _pick(self, value):
        self.result = int(value) & 0xFFFF
        self.destroy()


def pick_keycode(parent, keycodes, title="选择按键功能", initial=None):
    """模态弹出键值选择器，返回 uint16 或 None。"""
    dlg = KeycodePicker(parent, keycodes, title=title, initial=initial)
    dlg.grab_set()
    parent.wait_window(dlg)
    return dlg.result
