# -*- coding: utf-8 -*-
"""全局视觉主题：设计 token + ttk 样式 + 自绘控件。

设计语言取自 RayKey for HW75 配置台（深青顶栏 / 薄荷主色 / 纸白卡片 /
浅灰绿底），键帽配色取自瀚文75 实物（白壳 / 奶油字母键 / 藏蓝修饰键 /
薄荷空格）。

本模块只依赖 tkinter，不 import 其他 ui 模块（widgets/app 单向依赖它）。
"""
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# ------------------------------------------------------------------ 设计 token
INK = "#162e32"          # 正文
MUTED = "#51686b"        # 次要文字
LINE = "#cbd8d6"         # 描边 / 分隔线
MINT = "#00776a"         # 主色（薄荷深）
PAPER = "#ffffff"        # 卡片纸白
FIELD = "#edf3f1"        # 输入框 / 次级底
BG = "#f1f5f4"           # 页面底

# 顶栏
HEADER_BG = "#132e32"
HEADER_FG = "#f3fffb"
HEADER_NAV_BG = "#0c2428"
HEADER_NAV_LINE = "#38565a"
HEADER_NAV_FG = "#c0d9d5"
HEADER_NAV_HOVER = "#25474b"
HEADER_NAV_ACT_BG = "#a7edd9"
HEADER_NAV_ACT_FG = "#123d36"

# 主色衍生
MINT_HOVER = "#005b50"
MINT_SOFT = "#d9f1e9"    # 选中底
MINT_SOFT_FG = "#00594f"
MINT_LINE = "#8fc8bb"
MINT_TINT = "#eaf6f2"

FOCUS = "#ed9e49"        # 键盘焦点环
DANGER = "#c83e4d"
DANGER_HOVER = "#a93240"
WARN = "#b26a12"
ERR = DANGER
OK = MINT

# 兼容旧名（页面逐步迁移，勿删）
TEXT = INK
SUB = MUTED
CARD = PAPER
BORDER = LINE
ACCENT = MINT
ACCENT_HOVER = MINT_HOVER
ACCENT_SOFT = MINT_SOFT
NAVY = "#1e3a5f"
NAVY_HOVER = "#16293f"
SECONDARY = PAPER
SECONDARY_HOVER = MINT_TINT
CREAM = "#fbf3df"

# 键帽配色（实物）
CAP_CREAM = "#f4efe3"
CAP_CREAM_TOP = "#fbf8f0"
CAP_CREAM_SIDE = "#ddd5c4"
CAP_CREAM_INK = "#3b3a36"
CAP_NAVY = "#3f5f8a"
CAP_NAVY_TOP = "#4d6f9e"
CAP_NAVY_SIDE = "#2e4567"
CAP_NAVY_INK = "#eef4fb"
CAP_MINT = "#86d9bd"
CAP_MINT_TOP = "#9fe3cb"
CAP_MINT_SIDE = "#5fae94"
CAP_MINT_INK = "#12402f"
CAP_CHANGED = "#ffb643"   # 已修改圆点
CAP_SELECT = "#23ef78"    # 选中描边

FONT_BODY = ("Microsoft YaHei UI", 10)
FONT_SMALL = ("Microsoft YaHei UI", 9)
FONT_TINY = ("Microsoft YaHei UI", 8)
FONT_H2 = ("Microsoft YaHei UI", 12, "bold")
FONT_H1 = ("Microsoft YaHei UI", 16, "bold")
FONT_BTN = ("Microsoft YaHei UI", 10)
FONT_BTN_BOLD = ("Microsoft YaHei UI", 10, "bold")


def parent_bg(widget):
    """取父容器背景色（自绘控件的四角需要与之融合）。"""
    try:
        return str(widget.cget("bg"))
    except Exception:
        return BG


def mix(c1, c2, t):
    """两个 #rrggbb 按比例 t 混合（t=0 取 c1，t=1 取 c2）。"""
    def ch(c, i):
        return int(c[i:i + 2], 16)
    out = []
    for i in (1, 3, 5):
        a, b = ch(c1, i), ch(c2, i)
        out.append(int(round(a + (b - a) * t)))
    return "#%02x%02x%02x" % tuple(out)


def rounded_rect(canvas, x1, y1, x2, y2, r=10, fill="", outline="",
                 width=1, tags=()):
    """在 Canvas 上画圆角矩形（smooth 多边形近似）。"""
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
           x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, splinesteps=16,
                                 fill=fill, outline=outline, width=width,
                                 tags=tags)


# ------------------------------------------------------------------ 按钮
class Button(tk.Frame):
    """圆角按钮（Canvas 绘制，含悬停/按下/禁用态）。

    API 兼容 tk.Button 常用子集：
        configure(text=..., state=..., command=..., bg=..., fg=...)
        cget("text"/"state"/...) 、widget["state"] 、invoke() 、pack/grid/place
    """

    # kind -> (bg, fg, hover_bg, border, disabled_bg, disabled_fg)
    _KINDS = {
        "primary":   (MINT, "#ffffff", MINT_HOVER, MINT, "#b9cfc9", "#ffffff"),
        "secondary": (PAPER, INK, MINT_TINT, "#b1c1bf", "#f4f7f6", "#9fb0ae"),
        "ghost":     (PAPER, MINT, MINT_TINT, "transparent", PAPER, "#9fb0ae"),
        "danger":    (DANGER, "#ffffff", DANGER_HOVER, DANGER, "#e8c4c8", "#ffffff"),
        "dark":      (HEADER_BG, "#ffffff", "#1d4449", HEADER_BG, "#c9d6d4", "#ffffff"),
        "success":   (MINT, "#ffffff", MINT_HOVER, MINT, "#b9cfc9", "#ffffff"),
    }

    def __init__(self, parent, text="", command=None, kind="secondary",
                 font=None, padx=16, pady=7, radius=8, cursor="hand2", **kw):
        kw.pop("bg", None)          # 外框底色恒等于父容器（圆角四角融合）
        kw.pop("fg", None)
        super().__init__(parent, bg=parent_bg(parent), highlightthickness=0,
                         **kw)
        # canvas 默认请求尺寸 378×265，会通过 pack 传播把外框撑大；
        # 关掉传播，外框尺寸完全由 _measure 计算的 width/height 决定。
        self.pack_propagate(False)
        self._text = text
        self._command = command
        self._kind = kind if kind in self._KINDS else "secondary"
        self._font = font or FONT_BTN
        self._padx, self._pady, self._radius = padx, pady, radius
        self._state = "normal"
        self._hover = False
        self._down = False
        self._bg_override = None
        self._fg_override = None
        self._fnt = tkfont.Font(font=self._font)

        self._cvs = tk.Canvas(self, bg=parent_bg(parent), highlightthickness=0,
                              bd=0)
        self._cvs.pack(fill="both", expand=True)
        self._cvs.bind("<Configure>", lambda e: self._draw())
        self._cvs.bind("<Enter>", self._on_enter)
        self._cvs.bind("<Leave>", self._on_leave)
        self._cvs.bind("<ButtonPress-1>", self._on_press)
        self._cvs.bind("<ButtonRelease-1>", self._on_release)
        self._measure()
        self._draw()

    # ---------- 尺寸 ----------
    def _measure(self):
        try:
            tw = self._fnt.measure(self._text or " ")
            th = self._fnt.metrics("linespace")
        except Exception:
            tw, th = 60, 18
        self.configure(width=tw + 2 * self._padx,
                       height=th + 2 * self._pady)

    # ---------- 颜色 ----------
    def _colors(self):
        bg, fg, hov, _line, dbg, dfg = self._KINDS[self._kind]
        if self._state == "disabled":
            return dbg, dfg, _line
        if self._bg_override:
            bg = self._bg_override
        if self._fg_override:
            fg = self._fg_override
        if (self._down or self._hover) and not self._bg_override:
            bg = hov
        return bg, fg, _line

    def _draw(self):
        c = self._cvs
        w, h = c.winfo_width(), c.winfo_height()
        if w < 4 or h < 4:
            return
        bg, fg, line = self._colors()
        c.delete("shape")
        outline = ""
        if line and line != "transparent":
            # secondary 悬停时描边转主色
            outline = MINT if (self._hover and self._kind == "secondary"
                               and self._state != "disabled") else line
            if self._kind == "secondary" and self._hover:
                fg = MINT
        rounded_rect(c, 0.5, 0.5, w - 0.5, h - 0.5, r=self._radius,
                     fill=bg, outline=outline, width=1, tags=("shape",))
        c.create_text(w / 2.0, h / 2.0, text=self._text, font=self._font,
                      fill=fg, tags=("shape",))

    # ---------- 交互 ----------
    def _on_enter(self, _e=None):
        self._hover = True
        self._draw()

    def _on_leave(self, _e=None):
        self._hover = False
        self._down = False
        self._draw()

    def _on_press(self, _e=None):
        if self._state == "disabled":
            return
        self._down = True
        self._draw()

    def _on_release(self, e=None):
        if self._state == "disabled":
            self._draw()
            return
        inside = True
        if e is not None:
            inside = (0 <= e.x <= self._cvs.winfo_width()
                      and 0 <= e.y <= self._cvs.winfo_height())
        self._down = False
        self._draw()
        if inside and self._command:
            self._command()

    def invoke(self):
        if self._state != "disabled" and self._command:
            self._command()

    # ---------- tk.Button 兼容 API ----------
    def configure(self, cnf=None, **kw):
        if cnf:
            kw = dict(cnf, **kw)
        need_measure = False
        if "text" in kw:
            self._text = kw.pop("text")
            need_measure = True
        if "state" in kw:
            self._state = str(kw.pop("state"))
        if "command" in kw:
            self._command = kw.pop("command")
        if "bg" in kw:
            self._bg_override = kw.pop("bg")
        if "fg" in kw:
            self._fg_override = kw.pop("fg")
        if "font" in kw:
            self._font = kw.pop("font")
            self._fnt = tkfont.Font(font=self._font)
            need_measure = True
        if kw:
            super().configure(**kw)
        if need_measure:
            self._measure()
        self._draw()

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        if key == "command":
            return self._command
        if key == "font":
            return self._font
        if key == "bg":
            return self._colors()[0]
        if key == "fg":
            return self._colors()[1]
        return super().cget(key)

    # 字典访问必须走本类 cget：tk.Frame 的 -state 恒为 "normal"，
    # 而按钮禁用态由 self._state 管理（测试用 btn["state"] 读取）。
    def __getitem__(self, key):
        return self.cget(key)

    def __setitem__(self, key, value):
        self.configure(**{key: value})


def button(parent, text="", command=None, kind="secondary", **kw):
    """创建圆角按钮的工厂（kind: primary/secondary/ghost/danger/dark）。"""
    return Button(parent, text=text, command=command, kind=kind, **kw)


# ------------------------------------------------------------------ 徽章
class Chip(tk.Frame):
    """圆角小徽章（页码、状态标签）。"""

    def __init__(self, parent, text="", bg=MINT_SOFT, fg=MINT_SOFT_FG,
                 font=None, padx=10, pady=3, radius=999, **kw):
        super().__init__(parent, bg=parent_bg(parent), highlightthickness=0,
                         **kw)
        self.pack_propagate(False)   # 同 Button：避免 canvas 默认尺寸撑大外框
        self._text = text
        self._bg, self._fg = bg, fg
        self._font = font or ("Microsoft YaHei UI", 9, "bold")
        self._padx, self._pady, self._radius = padx, pady, radius
        self._cvs = tk.Canvas(self, bg=parent_bg(parent), highlightthickness=0,
                              bd=0)
        self._cvs.pack(fill="both", expand=True)
        self._cvs.bind("<Configure>", lambda e: self._draw())
        self._measure()
        self._draw()

    def _measure(self):
        try:
            f = tkfont.Font(font=self._font)
            tw = f.measure(self._text or " ")
            th = f.metrics("linespace")
        except Exception:
            tw, th = 30, 14
        self.configure(width=tw + 2 * self._padx,
                       height=th + 2 * self._pady)

    def _draw(self):
        c = self._cvs
        w, h = c.winfo_width(), c.winfo_height()
        if w < 4 or h < 4:
            return
        c.delete("shape")
        rounded_rect(c, 0, 0, w, h, r=min(self._radius, h / 2.0),
                     fill=self._bg, outline="", tags=("shape",))
        c.create_text(w / 2.0, h / 2.0, text=self._text, font=self._font,
                      fill=self._fg, tags=("shape",))

    def configure(self, cnf=None, **kw):
        if cnf:
            kw = dict(cnf, **kw)
        measure = False
        if "text" in kw:
            self._text = kw.pop("text")
            measure = True
        if "bg" in kw:
            self._bg = kw.pop("bg")
        if "fg" in kw:
            self._fg = kw.pop("fg")
        if kw:
            super().configure(**kw)
        if measure:
            self._measure()
        self._draw()

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "bg":
            return self._bg
        if key == "fg":
            return self._fg
        return super().cget(key)

    def __getitem__(self, key):
        return self.cget(key)

    def __setitem__(self, key, value):
        self.configure(**{key: value})


# ------------------------------------------------------------------ 分段控制器
class Segmented(tk.Frame):
    """分段选择（Mac/Win、Layer 0-7 等）。

    options: [(value, label), ...]；command(value) 在切换时回调。
    """

    def __init__(self, parent, options, value=None, command=None,
                 font=None, padx=12, pady=5, bg=None, **kw):
        base = bg or parent_bg(parent)
        super().__init__(parent, bg=base, highlightthickness=0, **kw)
        self._command = command
        self._font = font or FONT_SMALL
        self._value = value if value is not None else (
            options[0][0] if options else None)
        self._buttons = {}
        for val, text in options:
            b = tk.Label(self, text=text, bg=base, fg=MUTED,
                         font=self._font, padx=padx, pady=pady,
                         cursor="hand2")
            b.pack(side="left", padx=1, pady=1)
            b.bind("<Button-1>", lambda e, v=val: self.set(v, fire=True))
            b.bind("<Enter>", lambda e, w=b, v=val: self._hover(w, v, True))
            b.bind("<Leave>", lambda e, w=b, v=val: self._hover(w, v, False))
            self._buttons[val] = b
        self._refresh()

    def _hover(self, w, val, on):
        if val == self._value:
            return
        w.configure(bg=MINT_TINT if on else self.cget("bg"),
                    fg=MINT if on else MUTED)

    def _refresh(self):
        base = self.cget("bg")
        for val, b in self._buttons.items():
            if val == self._value:
                b.configure(bg=MINT_SOFT, fg=MINT_SOFT_FG)
            else:
                b.configure(bg=base, fg=MUTED)

    def get(self):
        return self._value

    def set(self, value, fire=False):
        if value not in self._buttons:
            return
        changed = value != self._value
        self._value = value
        self._refresh()
        if fire and changed and self._command:
            self._command(value)


# ------------------------------------------------------------------ 开关
class Switch(tk.Frame):
    """拨动开关（薄荷强调色）。"""

    def __init__(self, parent, value=False, command=None, **kw):
        super().__init__(parent, bg=parent_bg(parent), highlightthickness=0,
                         **kw)
        self.pack_propagate(False)
        self._value = bool(value)
        self._command = command
        self._cvs = tk.Canvas(self, bg=parent_bg(parent), highlightthickness=0,
                              bd=0, width=40, height=22)
        self._cvs.pack(fill="both", expand=True)
        self.configure(width=40, height=22)
        self._cvs.bind("<Configure>", lambda e: self._draw())
        self._cvs.bind("<Button-1>", lambda e: self.toggle())
        self._draw()

    def _draw(self):
        c = self._cvs
        w, h = c.winfo_width(), c.winfo_height()
        if w < 6 or h < 6:
            return
        c.delete("shape")
        track = MINT if self._value else "#b9c8c5"
        rounded_rect(c, 1, 1, w - 1, h - 1, r=h / 2.0, fill=track,
                     outline="", tags=("shape",))
        r = (h - 6) / 2.0
        cx = (w - 3 - r) if self._value else (3 + r)
        c.create_oval(cx - r, h / 2.0 - r, cx + r, h / 2.0 + r,
                      fill="#ffffff", outline="", tags=("shape",))

    def get(self):
        return self._value

    def set(self, value, fire=False):
        value = bool(value)
        changed = value != self._value
        self._value = value
        self._draw()
        if fire and changed and self._command:
            self._command(value)

    def toggle(self):
        self.set(not self._value, fire=True)


# ------------------------------------------------------------------ 下划线标签页
class Tabs(tk.Frame):
    """下划线式标签页导航。"""

    def __init__(self, parent, tabs, command=None, font=None, bg=None, **kw):
        base = bg or parent_bg(parent)
        super().__init__(parent, bg=base, highlightthickness=0, **kw)
        self._command = command
        self._font = font or FONT_BODY
        self._items = {}
        self._marks = {}
        self._current = None
        for key, text in tabs:
            cell = tk.Frame(self, bg=base)
            cell.pack(side="left", padx=(0, 26))
            b = tk.Label(cell, text=text, bg=base, fg=MUTED, font=self._font,
                         padx=2, pady=10, cursor="hand2")
            b.pack(side="top")
            mark = tk.Frame(cell, bg=base, height=3)
            mark.pack(side="top", fill="x")
            b.bind("<Button-1>", lambda e, k=key: self.select(k, fire=True))
            self._items[key] = b
            self._marks[key] = mark
        self._bar = tk.Frame(self, bg=LINE, height=1)
        self._bar.pack(side="top", fill="x")

    def select(self, key, fire=False):
        if key not in self._items:
            return
        changed = key != self._current
        self._current = key
        for k, b in self._items.items():
            on = k == key
            b.configure(fg=MINT if on else MUTED,
                        font=(self._font[0], self._font[1],
                              "bold" if on else "normal"))
            self._marks[k].configure(bg=MINT if on else self.cget("bg"))
        if fire and changed and self._command:
            self._command(key)

    def current(self):
        return self._current


# ------------------------------------------------------------------ 键帽绘制
def draw_keycap(canvas, x, y, w, h, color="cream", ink=None, scale=1.0,
                tags=()):
    """画一颗立体键帽（外壳 + 侧壁 + 顶面 + 高光）。

    color: cream / navy / mint；ink 缺省按配色取。
    返回 (顶面矩形, 文字基色)。
    """
    pal = {
        "cream": (CAP_CREAM, CAP_CREAM_TOP, CAP_CREAM_SIDE, CAP_CREAM_INK),
        "navy": (CAP_NAVY, CAP_NAVY_TOP, CAP_NAVY_SIDE, CAP_NAVY_INK),
        "mint": (CAP_MINT, CAP_MINT_TOP, CAP_MINT_SIDE, CAP_MINT_INK),
    }.get(color, (CAP_CREAM, CAP_CREAM_TOP, CAP_CREAM_SIDE, CAP_CREAM_INK))
    face, top, side, default_ink = pal
    ink = ink or default_ink
    r = max(2.0, 1.45 * scale * 2.2)
    lip = max(2.0, h * 0.14)          # 侧壁厚度
    # 外壳（侧壁色）
    rounded_rect(canvas, x, y, x + w, y + h, r=r, fill=side, outline="",
                 tags=tags)
    # 顶面
    rounded_rect(canvas, x + lip * 0.55, y + lip * 0.35,
                 x + w - lip * 0.55, y + h - lip * 1.15,
                 r=max(1.5, r * 0.8), fill=face, outline="", tags=tags)
    # 顶面高光
    canvas.create_line(x + lip * 1.3, y + lip * 0.95,
                       x + w - lip * 1.3, y + lip * 0.95,
                       fill=top, width=max(1, int(scale * 1.2)), tags=tags)
    return (x + lip * 0.55, y + lip * 0.35,
            x + w - lip * 0.55, y + h - lip * 1.15), ink


# ------------------------------------------------------------------ ttk 样式
def apply(root):
    """在根窗口应用全局 ttk 样式（clam 主题 + 薄荷/深青配色）。"""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", background=BG, foreground=INK, font=FONT_BODY)

    style.configure("TButton", background=PAPER, foreground=INK,
                    bordercolor="#b1c1bf", lightcolor=PAPER,
                    darkcolor=PAPER, relief="flat", padding=(12, 5),
                    font=FONT_BODY, focuscolor=PAPER)
    style.map("TButton",
              background=[("active", MINT_TINT), ("disabled", "#f4f7f6")],
              foreground=[("active", MINT), ("disabled", "#9fb0ae")],
              bordercolor=[("active", MINT)])

    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(name, fieldbackground=PAPER, foreground=INK,
                        bordercolor="#b1c1bf", lightcolor="#b1c1bf",
                        darkcolor="#b1c1bf", insertcolor=INK,
                        padding=(8, 5), font=FONT_BODY)
        style.map(name,
                  bordercolor=[("focus", MINT)],
                  lightcolor=[("focus", MINT)],
                  darkcolor=[("focus", MINT)],
                  foreground=[("disabled", "#9fb0ae")],
                  fieldbackground=[("disabled", FIELD)])
    style.configure("TCombobox", arrowcolor=MUTED)
    style.map("TCombobox", arrowcolor=[("disabled", "#9fb0ae")])

    style.configure("TCheckbutton", background=PAPER, foreground=INK,
                    font=FONT_BODY, focuscolor=PAPER, padding=(0, 2))
    style.map("TCheckbutton",
              background=[("active", PAPER), ("pressed", PAPER)],
              foreground=[("disabled", "#9fb0ae")])
    style.configure("TRadiobutton", background=PAPER, foreground=INK,
                    font=FONT_BODY, focuscolor=PAPER)

    style.configure("Treeview", background=PAPER, fieldbackground=PAPER,
                    foreground=INK, font=FONT_SMALL, rowheight=28,
                    bordercolor=LINE, relief="flat")
    style.configure("Treeview.Heading", background=FIELD, foreground=INK,
                    font=("Microsoft YaHei UI", 9, "bold"),
                    relief="flat", padding=(8, 7))
    style.map("Treeview",
              background=[("selected", MINT_SOFT)],
              foreground=[("selected", MINT_SOFT_FG)])
    style.map("Treeview.Heading", background=[("active", "#e2ebe8")])

    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=0)
    style.configure("TNotebook.Tab", padding=(14, 7), font=FONT_BODY,
                    background=FIELD, foreground=MUTED, borderwidth=0)
    style.map("TNotebook.Tab",
              background=[("selected", PAPER)],
              foreground=[("selected", MINT)])

    style.configure("TScrollbar", background="#cfdad7", troughcolor=BG,
                    bordercolor=BG, arrowcolor=MUTED, relief="flat")
    style.map("TScrollbar", background=[("active", "#b8c7c3")])
    style.configure("TSeparator", background=LINE)
    style.configure("Horizontal.TProgressbar", troughcolor=FIELD,
                    background=MINT, bordercolor=LINE, relief="flat")
