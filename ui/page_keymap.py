# -*- coding: utf-8 -*-
"""配列编辑页：图形化实物键盘 + 分配面板 + 矩阵视图。

工作原理（与参考项目一致，已用真实固件验证）：
  1. 读取 YDKB 固件（.uf2 / .hex / .bin）
  2. 定位配列区：flash 0x0800F000，镜像偏移 0xB000
     8 层 × 8 行 × 16 列 = 1024 个 uint16（小端）= 2048 字节
  3. 编辑后写回，导出 .uf2 / .bin / .hex，或 ydkb 预设文本
  4. 用户手动进 UF2 bootloader 磁盘模式刷写

⚠ 本软件不会自动刷写固件——刷写需键盘进入 bootloader 磁盘模式，
  由用户手动拖入 UF2 完成，以避免误刷导致键盘变砖。

界面形态对齐 RayKey for HW75：实物键盘图形（白壳 + 奶油/藏蓝/薄荷键帽）、
Layer 0–7 标签、查看其它层时键帽底部显示 Layer 0 侧刻、右侧「原功能 →
当前功能 + 还原」分配面板与分类动作选择器；矩阵视图保留为次要切换。
"""
import json
import os
import tkinter as tk
from tkinter import ttk, filedialog
from tkinter import font as tkfont

from core import firmware as FW
from core import keymap as KM
from core.paths import resource
from ui import theme
from ui import widgets as W

# 几何 legend -> 本地 LABEL_HID 标签（别名映射）
LEGEND_ALIAS = {
    "Backspace": "BS", "Caps": "Capslock", "Del": "Delete",
    "↑": "Up", "↓": "Down", "←": "Left", "→": "Right",
    "Fn": "RWin",
}

# 键帽配色：按瀚文75 实物（奶油字母键 / 藏蓝修饰键 / 薄荷空格）判定。
CREAM_LEGENDS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") | {
    "-", "=", "[", "]", "\\", ";", "'", "`", ",", ".", "/",
    "F9", "F10", "F11", "F12",
}

# 符号 / 方向键：键帽上直接显示符号，比键码表缩写更直观
SYMBOL_OF_HID = {
    0x2D: "-", 0x2E: "=", 0x2F: "[", 0x30: "]", 0x31: "\\",
    0x33: ";", 0x34: "'", 0x35: "`", 0x36: ",", 0x37: ".", 0x38: "/",
    0x4F: "→", 0x50: "←", 0x51: "↓", 0x52: "↑",
}


def cap_color(key):
    """几何键 -> 键帽配色（cream / navy / mint），按实物判定。"""
    legend = key.get("legend", "")
    if legend == "Space":
        return "mint"
    if legend in CREAM_LEGENDS:
        return "cream"
    return "navy"

# 动作分类（值, 名称）
def _action_groups():
    g = []
    g.append(("字母", [(4 + i, chr(65 + i)) for i in range(26)]))
    g.append(("数字", [(30 + i, str(i)) for i in range(10)]))
    g.append(("功能键", [(58 + i, "F%d" % (i + 1)) for i in range(12)]
              + [(104 + i, "F%d" % (i + 13)) for i in range(12)]))
    g.append(("编辑与符号", [(40 + i, n) for i, n in enumerate(
        ["Enter", "Esc", "Backspace", "Tab", "Space", "-", "=", "[", "]",
         "\\", "非美式 #", ";", "'", "`", ",", ".", "/", "Caps Lock"])]))
    g.append(("导航", [(70 + i, n) for i, n in enumerate(
        ["Print Screen", "Scroll Lock", "Pause", "Insert", "Home", "Page Up",
         "Delete", "End", "Page Down", "→", "←", "↓", "↑"])]))
    g.append(("修饰键", [(224 + i, n) for i, n in enumerate(
        ["左 Ctrl", "左 Shift", "左 Alt / Option", "左 GUI / Cmd",
         "右 Ctrl", "右 Shift", "右 Alt / Option", "右 GUI / Cmd"])]))
    g.append(("媒体", [(0x40E2, "静音"), (0x40EA, "音量 −"), (0x40E9, "音量 +"),
                       (0x40CD, "播放 / 暂停"), (0x40B6, "上一曲"),
                       (0x40B5, "下一曲"), (0x4192, "计算器")]))
    g.append(("鼠标", [(0x50F0 + i, n) for i, n in enumerate(
        ["指针 ↑", "指针 ↓", "指针 ←", "指针 →", "左键", "右键", "中键",
         "鼠标键 4", "鼠标键 5", "滚轮 ↑", "滚轮 ↓", "滚轮 ←", "滚轮 →",
         "指针速度 0", "指针速度 1", "指针速度 2"])]))
    g.append(("灯光", [(0xF00A + i * 256, n) for i, n in enumerate(
        ["RGB 开关", "上一灯效", "下一灯效", "色相 −", "色相 +",
         "饱和度 −", "饱和度 +", "亮度 −", "亮度 +"])]
        + [(0xFD0A, "轴灯开关")]))
    g.append(("配列", [(0, "禁用"), (1, "透明 · 继承下层"),
                       (0xA1F1, "Fn · 层 1"), (0xF700, "智能 Esc")]))
    g.append(("特殊键", [(0x2139, "Caps / 左 Ctrl"), (0x429D, "🌐 地球键")]))
    return g


ACTION_GROUPS = _action_groups()


class KeyCap:
    """Canvas 上的一颗键帽（数据对象，供命中测试与测试断言使用）。"""

    def __init__(self, page, idx, key, rect, text):
        self.page = page
        self.idx = idx
        self.key = key
        self.rect = rect          # (x1, y1, x2, y2) 画布坐标
        self._text = text

    def cget(self, key):
        if key == "text":
            return self._text
        raise KeyError(key)

    def configure(self, **kw):
        if "text" in kw:
            self._text = kw["text"]

    def invoke(self):
        self.page.on_select_linear(self.idx)

    def __getitem__(self, key):
        return self.cget(key)


class _LayerBox:
    """兼容旧调用：page.layer_box.current(i) / .set(i)。"""

    def __init__(self, page):
        self._page = page

    def current(self, i=None):
        if i is None:
            return self._page._cur_layer
        self._page.set_layer(i)
        return i

    def set(self, i):
        self._page.set_layer(i)


class KeymapPage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=app.COLOR_BG)
        self.app = app
        self._fw = None            # FW.FirmwareImage
        self._km = None            # KM.Keymap
        self._baseline = None      # 载入时的原始配列，用于 diff
        self._keycodes = KM.load_keycodes()
        self._by_value = self._keycodes.get("by_value", {})
        self._cur_layer = 0
        self._selected = None      # (row, col)
        self._view = tk.StringVar(value="visual")
        self._dirty = False
        self._cells = {}
        self._layout = self._load_layout()
        self.layer_box = _LayerBox(self)
        self._build()

    # ------------------------------------------------------------------ 数据
    def _load_layout(self):
        try:
            with open(resource("data/keyboard_layout.json"), encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None
        # 预解析每个几何键 -> 本地矩阵线性索引（已用真实固件校验的 M=HID 映射）。
        # 左右 Shift 图例相同，需按 slot 消歧；标签无法映射时回退 slot。
        taken = {}
        for key in data.get("keys", []):
            label = LEGEND_ALIAS.get(key.get("legend"), key.get("legend"))
            idx = KM.matrix_index_of_label(label)
            slot = key.get("slot")
            if idx is None or idx in taken:
                idx = slot if slot not in taken else idx
            if idx is None or not (0 <= idx < KM.ENTRIES_PER_LAYER):
                key["_idx"] = None
                continue
            taken[idx] = key
            key["_idx"] = idx
        return data

    def _key_index(self, key):
        """几何键 -> 本地矩阵线性索引。"""
        return key.get("_idx")

    # ------------------------------------------------------------------ UI
    def _build(self):
        app = self.app

        # ---------- 页头 ----------
        head = tk.Frame(self, bg=app.COLOR_BG)
        head.pack(fill="x", padx=24, pady=(18, 4))
        left = tk.Frame(head, bg=app.COLOR_BG)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text="配列编辑", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        tk.Label(left,
                 text="从 YDKB 固件读出 8 层配列并编辑，导出 UF2 后经刷写模式写入。",
                 bg=app.COLOR_BG, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 0))

        tools = tk.Frame(head, bg=app.COLOR_BG)
        tools.pack(side="right", pady=(4, 0))
        for text, cmd, kind in (
                ("打开固件…", self.on_open, "primary"),
                ("导出 .uf2…", lambda: self.on_save("uf2"), "secondary"),
                ("撤销全部修改", self.on_revert, "secondary")):
            W.button(tools, kind=kind, text=text, command=cmd, padx=12, pady=6,
                     font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(6, 0))

        # ---------- Layer 标签 + 视图切换 ----------
        bar = tk.Frame(self, bg=app.COLOR_BG)
        bar.pack(fill="x", padx=24, pady=(6, 0))
        self.layer_tabs = W.Tabs(
            bar, [("L%d" % i, "Layer %d" % i) for i in range(KM.LAYERS)],
            command=lambda k: self.set_layer(int(k[1:])), bg=app.COLOR_BG)
        self.layer_tabs.pack(side="left")
        self.layer_tabs.select("L0")

        right = tk.Frame(bar, bg=app.COLOR_BG)
        right.pack(side="right")
        self.view_seg = W.Segmented(
            right, [("visual", "图形键盘"), ("matrix", "矩阵视图")],
            value="visual", command=self._on_view_change, bg=app.COLOR_BG)
        self.view_seg.pack(side="right")

        self.layer_hint = tk.Label(
            self, text="Layer 0 是日常使用的基础层。", bg=app.COLOR_BG,
            fg=app.COLOR_SUB, font=("Microsoft YaHei UI", 9), anchor="w")
        self.layer_hint.pack(fill="x", padx=24, pady=(2, 6))

        # ---------- 主体：左键盘 / 右分配 ----------
        main = tk.Frame(self, bg=app.COLOR_BG)
        main.pack(fill="both", expand=True, padx=24, pady=(0, 6))

        leftp = tk.Frame(main, bg=app.COLOR_BG)
        leftp.pack(side="left", fill="both", expand=True)

        c, body = W.card(leftp, bg=app.COLOR_CARD, pad=0)
        c.pack(fill="both", expand=True)
        self.board = tk.Canvas(body, bg="#e5ece9", highlightthickness=0, bd=0)
        self.board.pack(fill="both", expand=True)
        self.board.bind("<Configure>", lambda e: self._draw_board())
        self.board.bind("<Button-1>", self._on_board_click)
        self.board.bind("<Motion>", self._on_board_motion)
        self.board.bind("<Leave>", lambda e: self._on_board_leave())

        # 矩阵视图容器（与键盘画布同位切换）
        self.matrix_wrap = tk.Frame(body, bg=app.COLOR_CARD)
        self._build_matrix(self.matrix_wrap)

        # ---------- 右侧：分配功能（可滚动，避免窗口较矮时被裁切） ----------
        rightp = tk.Frame(main, bg=app.COLOR_BG, width=336)
        rightp.pack(side="left", fill="y", padx=(12, 0))
        rightp.pack_propagate(False)

        self._rscroll = tk.Canvas(rightp, bg=app.COLOR_BG, highlightthickness=0,
                                  bd=0)
        self._rscroll.pack(side="left", fill="both", expand=True)
        rsb = ttk.Scrollbar(rightp, orient="vertical",
                            command=self._rscroll.yview)
        rsb.pack(side="right", fill="y")
        self._rscroll.configure(yscrollcommand=rsb.set)
        rbody = tk.Frame(self._rscroll, bg=app.COLOR_BG)
        self._rwin = self._rscroll.create_window((0, 0), window=rbody,
                                                 anchor="nw")
        rbody.bind("<Configure>",
                   lambda e: self._rscroll.configure(
                       scrollregion=self._rscroll.bbox("all")))
        self._rscroll.bind("<Configure>",
                           lambda e: self._rscroll.itemconfigure(
                               self._rwin, width=e.width))
        for w in (self._rscroll, rbody):
            w.bind("<MouseWheel>",
                   lambda e: self._rscroll.yview_scroll(
                       int(-1 * (e.delta / 120)), "units"))

        c, body = W.card(rbody, "分配功能", bg=app.COLOR_CARD)
        c.pack(fill="x")
        self.sel_label = W.label(body, "未选中键位", muted=True,
                                 font=W.FONT_SMALL)
        self.sel_label.pack(anchor="w")

        row = tk.Frame(body, bg=app.COLOR_CARD)
        row.pack(fill="x", pady=(8, 0))
        col1 = tk.Frame(row, bg=app.COLOR_CARD)
        col1.pack(side="left", fill="x", expand=True)
        tk.Label(col1, text="原功能", bg=app.COLOR_CARD, fg=W.C_MUTED,
                 font=W.FONT_SMALL).pack(anchor="w")
        self.prev_value = tk.Label(col1, text="—", bg=app.COLOR_CARD,
                                   fg=W.C_TEXT, font=W.FONT_BODY,
                                   wraplength=130, justify="left")
        self.prev_value.pack(anchor="w", pady=(2, 0))

        tk.Label(row, text="→", bg=app.COLOR_CARD, fg=W.C_MUTED,
                 font=("Microsoft YaHei UI", 12)).pack(side="left", padx=8)

        col2 = tk.Frame(row, bg=app.COLOR_CARD)
        col2.pack(side="left", fill="x", expand=True)
        tk.Label(col2, text="当前功能", bg=app.COLOR_CARD, fg=W.C_MUTED,
                 font=W.FONT_SMALL).pack(anchor="w")
        self.sel_value = tk.Label(col2, text="—", bg=app.COLOR_CARD,
                                  fg=app.ACCENT, font=W.FONT_BODY,
                                  wraplength=130, justify="left")
        self.sel_value.pack(anchor="w", pady=(2, 0))

        self.sel_desc = W.label(body, "", muted=True, font=W.FONT_SMALL)
        self.sel_desc.configure(wraplength=280, justify="left")
        self.sel_desc.pack(anchor="w", pady=(6, 0))

        acts = tk.Frame(body, bg=app.COLOR_CARD)
        acts.pack(fill="x", pady=(10, 0))
        self.btn_undo_key = W.button(acts, kind="secondary", text="还原此键",
                                     command=self.on_undo_key, padx=10, pady=5,
                                     font=("Microsoft YaHei UI", 9))
        self.btn_undo_key.pack(side="left")
        W.button(acts, kind="ghost", text="全部功能…",
                 command=self.on_pick_keycode, padx=10, pady=5,
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(6, 0))

        # ---------- 动作选择器 ----------
        c, body = W.card(rbody, "选择功能", bg=app.COLOR_CARD)
        c.pack(fill="x", pady=(10, 0))

        self.group_seg = W.Segmented(
            body, [(n, n) for n, _ in ACTION_GROUPS],
            value=ACTION_GROUPS[0][0], command=self._on_group_change,
            bg=app.COLOR_CARD, padx=8, pady=4,
            font=("Microsoft YaHei UI", 9))
        self.group_seg.pack(fill="x")

        self.action_area = tk.Frame(body, bg=app.COLOR_CARD)
        self.action_area.pack(fill="both", expand=True, pady=(8, 0))
        self._render_actions(ACTION_GROUPS[0][0])

        # ---------- 底部：固件信息 + 层操作 ----------
        c, body = W.card(self, bg=app.COLOR_CARD, pad=12)
        c.pack(fill="x", padx=24, pady=(0, 10))
        self.file_label = tk.Label(body, text="尚未载入固件", bg=app.COLOR_CARD,
                                   fg=W.C_MUTED, font=("Consolas", 9),
                                   anchor="w", justify="left")
        self.file_label.pack(fill="x")

        ops = tk.Frame(body, bg=app.COLOR_CARD)
        ops.pack(fill="x", pady=(8, 0))
        for text, cmd in (("清空本层", self.on_clear_layer),
                          ("复制层…", self.on_copy_layer),
                          ("填充透传", lambda: self.on_fill(KM.TRNS)),
                          ("填充 NO", lambda: self.on_fill(KM.NO)),
                          ("手动输入值…", self.on_manual_hex),
                          ("导出预设…", self.on_export_preset),
                          ("导入预设…", self.on_import_preset),
                          ("导出 .bin…", lambda: self.on_save("bin")),
                          ("导出 .hex…", lambda: self.on_save("hex"))):
            W.button(ops, kind="secondary", text=text, command=cmd, padx=9,
                     pady=4, font=("Microsoft YaHei UI", 9)
                     ).pack(side="left", padx=(0, 6))

        self.status = tk.Label(body, text="尚未载入固件", bg=app.COLOR_CARD,
                               fg=W.C_MUTED, font=W.FONT_SMALL, anchor="w")
        self.status.pack(anchor="w", pady=(8, 0))

    # ------------------------------------------------------------ 矩阵视图
    def _build_matrix(self, parent):
        wrap = tk.Frame(parent, bg=app_bg(self.app))
        wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(wrap, bg=W.C_BG, highlightthickness=0)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        hsb = ttk.Scrollbar(wrap, orient="horizontal",
                            command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.inner = tk.Frame(self.canvas, bg=W.C_BG)
        self._win = self.canvas.create_window((0, 0), window=self.inner,
                                              anchor="nw")
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(
                            scrollregion=self.canvas.bbox("all")))

    # ------------------------------------------------------------ 动作选择器
    def _on_group_change(self, name):
        self._render_actions(name)

    def _render_actions(self, name):
        for child in self.action_area.winfo_children():
            child.destroy()
        items = dict(ACTION_GROUPS).get(name, [])
        cols = 4
        for i, (value, label) in enumerate(items):
            b = tk.Label(self.action_area, text=label, bg=theme.PAPER,
                         fg=theme.INK, font=("Microsoft YaHei UI", 9),
                         padx=6, pady=5, cursor="hand2", anchor="center",
                         highlightthickness=1, highlightbackground="#b1c1bf")
            b.grid(row=i // cols, column=i % cols, padx=3, pady=3,
                   sticky="nsew")
            b.bind("<Button-1>",
                   lambda e, v=value: self.on_set_value(v))
            b.bind("<Enter>", lambda e, w=b: w.configure(
                bg=theme.MINT_TINT, fg=theme.MINT,
                highlightbackground=theme.MINT))
            b.bind("<Leave>", lambda e, w=b: w.configure(
                bg=theme.PAPER, fg=theme.INK, highlightbackground="#b1c1bf"))
        for c in range(cols):
            self.action_area.columnconfigure(c, weight=1)

    # ------------------------------------------------------------ 载入
    def on_open(self):
        if self._dirty and not W.confirm(
                self, "当前有未导出的修改，继续打开新固件会丢失这些修改。\n"
                      "继续吗？"):
            return
        path = filedialog.askopenfilename(
            title="选择 YDKB 固件",
            filetypes=[("固件文件", "*.uf2 *.hex *.bin"),
                       ("UF2 固件", "*.uf2"),
                       ("Intel HEX", "*.hex"),
                       ("原始二进制", "*.bin"),
                       ("所有文件", "*.*")])
        if not path:
            return
        self.load_file(path)

    def load_file(self, path):
        try:
            img, km = KM.load_from_firmware(path)
        except FW.FirmwareError as e:
            W.error(self, "无法载入固件：\n\n%s" % e)
            return
        except Exception as e:
            W.error(self, "载入失败：%s: %s" % (type(e).__name__, e))
            return

        self._fw = img
        self._km = km
        self._baseline = km.copy()
        self._dirty = False
        self.file_label.configure(
            text="%s   基址 0x%08X   镜像 %d 字节   格式 %s   配列偏移 0x%X"
                 % (os.path.basename(path), img.base_addr, len(img.data),
                    img.source_format, img.keymap_offset),
            fg=W.C_TEXT)
        self._update_layer_stat()
        self.redraw()
        self.status.configure(
            text="已载入。使用中的层：%s" % km.used_layers(), fg=W.C_OK)
        self._log("载入固件 %s（%d 字节，使用层 %s）"
                  % (os.path.basename(path), len(img.data), km.used_layers()))

    # ------------------------------------------------------------ 层 / 视图
    def set_layer(self, i):
        i = max(0, min(KM.LAYERS - 1, int(i)))
        self._cur_layer = i
        self._selected = None
        try:
            self.layer_tabs.select("L%d" % i)
        except Exception:
            pass
        self._update_layer_stat()
        self._refresh_selection_ui()
        self.redraw()

    def _on_layer_change(self, event=None):
        self.set_layer(self._cur_layer)

    def _on_view_change(self, value):
        self._view.set(value)
        self.redraw()

    def _update_layer_stat(self):
        l = self._cur_layer
        if self._km is None:
            self.layer_hint.configure(text="Layer %d" % l)
            return
        n = self._km.layer_stats(l)
        used = self._km.used_layers()
        hint = {
            0: "Layer 0 是日常使用的基础层。",
            1: "Layer 1 是 Fn 层。默认按住 Fn 时使用这一层，松开后回到基础层。",
        }.get(l, "Layer %d。" % l)
        self.layer_hint.configure(
            text="%s  本层非透传键位 %d / %d · 使用中的层：%s"
                 % (hint, n, KM.ENTRIES_PER_LAYER, used if used else "（无）"))

    # ------------------------------------------------------------ 绘制
    def redraw(self):
        self._cells.clear()
        if self._view.get() == "matrix":
            self.board.pack_forget()
            self.matrix_wrap.pack(fill="both", expand=True)
            self._draw_matrix()
        else:
            self.matrix_wrap.pack_forget()
            self.board.pack(fill="both", expand=True)
            self._draw_board()

    def _short_name(self, v):
        # 优先级：特殊值符号 -> 符号键 -> 核验过的特殊功能名 -> 键码表全值
        #        -> kind 0/5 的低 8 位 -> 十六进制
        if v == KM.TRNS:
            return "▽"
        if v == KM.NO:
            return "✕"
        if v == 0:
            return "·"
        if KM.action_kind(v) == 0 and not KM.action_mods(v):
            sym = SYMBOL_OF_HID.get(v & 0xFF)
            if sym:
                return sym
        name = KM.EXTRA_NAMES.get(v)
        if not name:
            name = self._by_value.get(str(v))
        if not name and KM.action_kind(v) in (0, 5):
            name = self._by_value.get(str(v & 0xFF))
        if not name:
            return "%04X" % v
        name = str(name).replace("（", "(").replace("）", ")")
        return name if len(name) <= 5 else name[:5]

    def _cell_style(self, v):
        """值 -> (背景色, 格子文本)，矩阵视图使用。"""
        if v == KM.TRNS:
            return "#eef2f8", "▽"
        if v == KM.NO:
            return "#e2e7ee", "✕"
        if v == 0:
            return "#f7f9fc", "·"
        return "#ffffff", self._short_name(v)

    # ---------- 键帽文字自适应 ----------
    def _fit_px(self, text, avail, px, min_px=6):
        """返回能让 text 放进 avail 宽度的最大字号（不超过 px）。"""
        if not text:
            return px
        f = tkfont.Font(font=("Microsoft YaHei UI", px, "bold"))
        if f.measure(text) <= avail:
            return px
        size = px
        while size > min_px:
            size -= 1
            if tkfont.Font(font=("Microsoft YaHei UI", size,
                                 "bold")).measure(text) <= avail:
                return size
        return min_px

    def _fit(self, text, avail, px, min_px=6):
        """按可用宽度截断文字（先缩字号，仍放不下再截断）。"""
        if not text:
            return text
        size = self._fit_px(text, avail, px, min_px)
        f = tkfont.Font(font=("Microsoft YaHei UI", size, "bold"))
        if f.measure(text) <= avail:
            return text
        t = text
        while len(t) > 1 and f.measure(t + "…") > avail:
            t = t[:-1]
        return t + "…" if t != text else text

    # ---------- 图形键盘 ----------
    def _draw_board(self):
        c = self.board
        c.delete("all")
        self._cells.clear()
        w, h = c.winfo_width(), c.winfo_height()
        if w < 20 or h < 20:
            # 尚未完成布局（首次绘制 / 无头测试）：用兜底尺寸先画，
            # 真实尺寸到位后 <Configure> 会重绘。
            w, h = 900, 400
        lay = self._layout
        if not lay:
            c.create_text(w / 2, h / 2, text="缺少 data/keyboard_layout.json",
                          fill=W.C_ERR, font=W.FONT_BODY)
            return
        if self._km is None:
            c.create_text(w / 2, h / 2, text="请先打开固件文件",
                          fill=W.C_MUTED, font=W.FONT_BODY)
            return

        vb = lay.get("viewBox") or [-6, -6, 340.3, 149]
        vx, vy, vw, vh = vb
        pad = 14
        scale = min((w - 2 * pad) / vw, (h - 2 * pad) / vh)
        ox = (w - vw * scale) / 2.0 - vx * scale
        oy = (h - vh * scale) / 2.0 - vy * scale

        # 外壳（白壳）
        theme.rounded_rect(c, ox + vx * scale, oy + vy * scale,
                           ox + (vx + vw) * scale, oy + (vy + vh) * scale,
                           r=10 * scale / 2.2, fill="#f7f6f2",
                           outline="#dcdad4", width=1, tags=("shell",))

        l = self._cur_layer
        font_px = max(7, int(round(scale * 4.4)))
        font_side = max(6, int(round(scale * 2.9)))

        for key in lay["keys"]:
            idx = self._key_index(key)
            if idx is None or idx >= KM.ENTRIES_PER_LAYER:
                continue
            v = self._km.get_linear(l, idx)
            x = ox + key["x"] * scale
            y = oy + key["y"] * scale
            kw = key["w"] * scale
            kh = key["h"] * scale
            color = cap_color(key)
            ink_override = None
            if key.get("ink") == "light" and color == "cream":
                ink_override = theme.CAP_CREAM_INK
            rect, ink = theme.draw_keycap(c, x, y, kw, kh, color=color,
                                          ink=ink_override, scale=scale / 2.2)
            text = self._short_name(v)
            cx = (rect[0] + rect[2]) / 2.0
            cy = (rect[1] + rect[3]) / 2.0
            avail = (rect[2] - rect[0]) - 4
            if l != 0:
                base = self._km.get_linear(0, idx)
                c.create_text(cx, cy - font_px * 0.3,
                              text=self._fit(text, avail, font_px),
                              font=("Microsoft YaHei UI",
                                    self._fit_px(text, avail, font_px), "bold"),
                              fill=ink)
                c.create_text(cx, rect[3] - font_side * 0.8,
                              text=self._fit(self._short_name(base), avail,
                                             font_side),
                              font=("Microsoft YaHei UI", font_side),
                              fill=theme.mix(ink, "#ffffff", 0.35))
            else:
                c.create_text(cx, cy,
                              text=self._fit(text, avail, font_px),
                              font=("Microsoft YaHei UI",
                                    self._fit_px(text, avail, font_px), "bold"),
                              fill=ink)

            sel = self._selected == (idx >> 4, idx & 15)
            if sel:
                c.create_rectangle(x - 1, y - 1, x + kw + 1, y + kh + 1,
                                   outline=theme.CAP_SELECT, width=2)
            changed = (self._baseline is not None
                       and self._baseline.get_linear(l, idx) != v)
            if changed:
                r = max(2.0, scale * 1.3)
                c.create_oval(x + kw - r * 2.4, y + kh - r * 2.4,
                              x + kw - r * 0.4, y + kh - r * 0.4,
                              fill=theme.CAP_CHANGED, outline="#714823")
            self._cells[("v", idx)] = KeyCap(self, idx, key,
                                             (x, y, x + kw, y + kh), text)

        # 触摸条（F13–F16，位于空格下方）—— 坐标由空格几何推导，不硬编码
        space = next((k for k in lay["keys"] if k.get("legend") == "Space"), None)
        if space is not None:
            strip_x = ox + space["x"] * scale
            strip_w = space["w"] * scale
            strip_y = oy + (space["y"] + space["h"] + 3.2) * scale
        else:
            strip_x = ox + 107.58 * scale
            strip_w = 60.0 * scale
            strip_y = oy + 132.3 * scale
        strip_h = max(6.0, 6.5 * scale)
        seg = strip_w / 4.0
        for i, idx in enumerate((104, 105, 106, 107)):
            v = self._km.get_linear(l, idx)
            sx = strip_x + i * seg
            theme.rounded_rect(c, sx + 1, strip_y, sx + seg - 1,
                               strip_y + strip_h, r=2,
                               fill="#cfd6d4", outline="#9aa5a3")
            self._cells[("v", idx)] = KeyCap(
                self, idx, {"legend": "F%d" % (13 + i)},
                (sx, strip_y, sx + seg, strip_y + strip_h),
                self._short_name(v))

    def _hit(self, x, y):
        for cap in self._cells.values():
            x1, y1, x2, y2 = cap.rect
            if x1 <= x <= x2 and y1 <= y <= y2:
                return cap
        return None

    def _on_board_click(self, event):
        cap = self._hit(event.x, event.y)
        if cap is not None:
            self.on_select_linear(cap.idx)

    def _on_board_motion(self, event):
        cap = self._hit(event.x, event.y)
        if cap is None:
            return
        idx = cap.idx
        v = self._km.get_linear(self._cur_layer, idx) if self._km else 0
        self.status.configure(
            text="%s · 矩阵 r%d c%d（线性 %d）  0x%04X = %s"
                 % (cap.key.get("legend", "?"), idx >> 4, idx & 15, idx, v,
                    KM.describe_action(v, self._by_value)),
            fg=W.C_TEXT)

    def _on_board_leave(self):
        pass

    # ---------- 矩阵视图 ----------
    def _draw_matrix(self):
        for w in self.inner.winfo_children():
            w.destroy()
        if self._km is None:
            tk.Label(self.inner, text="请先打开固件文件", bg=W.C_BG,
                     fg=W.C_MUTED, font=W.FONT_BODY).grid(
                row=0, column=0, padx=20, pady=40)
            return
        l = self._cur_layer
        tk.Label(self.inner, text="行\\列", bg=W.C_BG, fg=W.C_MUTED,
                 font=W.FONT_SMALL, width=6).grid(row=0, column=0,
                                                  padx=2, pady=2)
        for c in range(KM.COLS):
            tk.Label(self.inner, text="%d" % c, bg=W.C_BG, fg=W.C_MUTED,
                     font=W.FONT_SMALL, width=4).grid(row=0, column=c + 1,
                                                      padx=1, pady=2)
        for r in range(KM.ROWS):
            tk.Label(self.inner, text="r%d" % r, bg=W.C_BG, fg=W.C_MUTED,
                     font=W.FONT_SMALL, width=6).grid(row=r + 1, column=0,
                                                      padx=2, pady=1)
            for c in range(KM.COLS):
                v = self._km.get(l, r, c)
                btn = self._make_cell(r, c, v)
                btn.grid(row=r + 1, column=c + 1, padx=1, pady=1)
                self._cells[(r, c)] = btn

    def _make_cell(self, r, c, v):
        changed = (self._baseline is not None
                   and self._baseline.get(self._cur_layer, r, c) != v)
        bg, txt = self._cell_style(v)
        if changed:
            bg = W.C_CREAM
        sel = (self._selected == (r, c))
        b = tk.Button(self.inner, text=txt, width=5, height=1,
                      font=W.FONT_SMALL, bg=bg, fg=W.C_TEXT, relief="solid",
                      bd=1, activebackground=W.C_ACCENT_SOFT,
                      highlightthickness=2 if sel else 0,
                      highlightbackground=W.C_ACCENT,
                      command=lambda rr=r, cc=c: self.on_select(rr, cc))
        b._value = v
        b.configure(cursor="hand2")
        b.bind("<Enter>", lambda e, rr=r, cc=c, vv=v: self._show_tip(rr, cc, vv))
        return b

    def _show_tip(self, r, c, v):
        self.status.configure(
            text="Layer %d  r%d c%d  (线性 %d)   0x%04X = %s"
                 % (self._cur_layer, r, c, r * KM.COLS + c, v,
                    KM.describe_action(v, self._by_value)),
            fg=W.C_TEXT)

    # ------------------------------------------------------------ 选择
    def on_select(self, r, c):
        self._selected = (r, c)
        self._refresh_selection_ui()
        self.redraw()

    def on_select_linear(self, idx):
        self._selected = (idx >> 4, idx & 15)
        self._refresh_selection_ui()
        if self._view.get() == "matrix":
            self.redraw()
        else:
            self._draw_board()

    def _refresh_selection_ui(self):
        if self._km is None or self._selected is None:
            self.sel_label.configure(text="未选中键位", fg=W.C_MUTED)
            self.prev_value.configure(text="—")
            self.sel_value.configure(text="—")
            self.sel_desc.configure(text="")
            return
        r, c = self._selected
        idx = r * KM.COLS + c
        v = self._km.get(self._cur_layer, r, c)
        base = (self._baseline.get(self._cur_layer, r, c)
                if self._baseline is not None else v)
        legend = "—"
        for cap in self._cells.values():
            if isinstance(cap, KeyCap) and cap.idx == idx:
                legend = cap.key.get("legend", "—")
                break
        self.sel_label.configure(
            text="%s · Layer %d · 行 %d 列 %d · 线性 %d"
                 % (legend, self._cur_layer, r, c, idx), fg=W.C_TEXT)
        self.prev_value.configure(text=KM.describe_action(base, self._by_value))
        self.sel_value.configure(text=KM.describe_action(v, self._by_value))
        self.sel_desc.configure(
            text="0x%04X · %s" % (v, KM.action_kind_name(v)))

    # ------------------------------------------------------------ 编辑
    def _ensure_loaded(self):
        if self._km is None:
            W.warn(self, "请先打开固件文件")
            return False
        return True

    def _mark_dirty(self):
        self._dirty = True
        self._update_layer_stat()

    def _set_and_refresh(self, r, c, v):
        old = self._km.get(self._cur_layer, r, c)
        self._km.set(self._cur_layer, r, c, v)
        self._mark_dirty()
        self.redraw()
        self._refresh_selection_ui()
        self.status.configure(
            text="已修改 Layer %d r%d c%d：0x%04X -> 0x%04X (%s)"
                 % (self._cur_layer, r, c, old, v,
                    KM.describe_action(v, self._by_value)),
            fg=W.C_OK)
        self._log("配列改动 L%d r%d c%d: 0x%04X -> 0x%04X"
                  % (self._cur_layer, r, c, old, v))

    def on_set_value(self, v):
        if not self._ensure_loaded():
            return
        if not self._selected:
            W.warn(self, "请先在键盘上点击一个键位")
            return
        r, c = self._selected
        self._set_and_refresh(r, c, int(v) & 0xFFFF)

    def on_undo_key(self):
        """把选中键位还原为载入固件时的值。"""
        if not self._ensure_loaded() or not self._selected:
            return
        if self._baseline is None:
            return
        r, c = self._selected
        v = self._baseline.get(self._cur_layer, r, c)
        self._set_and_refresh(r, c, v)

    def on_pick_keycode(self):
        if not self._ensure_loaded():
            return
        if not self._selected:
            W.warn(self, "请先在键盘上点击一个键位")
            return
        v = W.pick_keycode(self, self._keycodes,
                           title="为 Layer %d r%d c%d 选择功能"
                                 % ((self._cur_layer,) + self._selected))
        if v is None:
            return
        self._set_and_refresh(self._selected[0], self._selected[1], v)

    def on_manual_hex(self):
        if not self._ensure_loaded():
            return
        if not self._selected:
            W.warn(self, "请先在键盘上点击一个键位")
            return
        dlg = tk.Toplevel(self)
        dlg.title("手动输入 action 值")
        dlg.configure(bg=W.C_BG)
        dlg.transient(self)
        dlg.grab_set()
        tk.Label(dlg, text="十六进制值（如 A1F1）：", bg=W.C_BG,
                 font=W.FONT_BODY).pack(padx=16, pady=(16, 4))
        ent = ttk.Entry(dlg, width=14)
        ent.pack(padx=16)
        ent.focus_set()
        hint = tk.Label(dlg, text="", bg=W.C_BG, fg=W.C_MUTED,
                        font=W.FONT_SMALL)
        hint.pack(padx=16, pady=(6, 0))

        def preview(*a):
            try:
                v = int(ent.get().strip(), 16) & 0xFFFF
                hint.configure(
                    text="0x%04X = %s"
                         % (v, KM.describe_action(v, self._by_value)))
            except ValueError:
                hint.configure(text="无法解析")

        ent.bind("<KeyRelease>", preview)

        def ok():
            try:
                v = int(ent.get().strip(), 0) & 0xFFFF
            except ValueError:
                W.error(dlg, "无法解析：%r" % ent.get())
                return
            dlg.destroy()
            self._set_and_refresh(self._selected[0], self._selected[1], v)

        row = tk.Frame(dlg, bg=W.C_BG)
        row.pack(pady=12)
        W.button(row, kind="primary", text="确定", command=ok).pack(
            side="left", padx=4)
        W.button(row, kind="secondary", text="取消", command=dlg.destroy).pack(
            side="left", padx=4)
        dlg.bind("<Return>", lambda e: ok())

    # ------------------------------------------------------------ 层操作
    def on_clear_layer(self):
        if not self._ensure_loaded():
            return
        if not W.confirm(self, "将把 Layer %d 的全部 %d 个键位设为 TRNS"
                               "（透传下层）。\n此操作可用「撤销全部修改」回退。"
                               "\n继续吗？"
                         % (self._cur_layer, KM.ENTRIES_PER_LAYER)):
            return
        self._km.clear_layer(self._cur_layer, KM.TRNS)
        self._mark_dirty()
        self.redraw()
        self.status.configure(text="Layer %d 已清空为透传" % self._cur_layer,
                              fg=W.C_OK)
        self._log("清空 Layer %d" % self._cur_layer)

    def on_fill(self, value):
        if not self._ensure_loaded():
            return
        self._km.clear_layer(self._cur_layer, value)
        self._mark_dirty()
        self.redraw()
        self.status.configure(text="Layer %d 已填充 0x%04X"
                                   % (self._cur_layer, value), fg=W.C_OK)

    def on_copy_layer(self):
        if not self._ensure_loaded():
            return
        dlg = tk.Toplevel(self)
        dlg.title("复制层")
        dlg.configure(bg=W.C_BG)
        dlg.transient(self)
        dlg.grab_set()
        tk.Label(dlg, text="把 Layer %d 复制到：" % self._cur_layer, bg=W.C_BG,
                 font=W.FONT_BODY).pack(padx=16, pady=(16, 6))
        dst = ttk.Combobox(dlg, state="readonly", width=12,
                           values=["Layer %d" % i for i in range(KM.LAYERS)])
        dst.current(min(self._cur_layer + 1, KM.LAYERS - 1))
        dst.pack(padx=16)

        def ok():
            d = dst.current()
            if d == self._cur_layer:
                W.error(dlg, "源层与目标层相同")
                return
            src = self._cur_layer
            dlg.destroy()
            self._km.copy_layer(src, d)
            self._mark_dirty()
            self.set_layer(d)
            self.status.configure(text="已复制到 Layer %d" % d, fg=W.C_OK)
            self._log("复制 Layer %d -> %d" % (src, d))

        row = tk.Frame(dlg, bg=W.C_BG)
        row.pack(pady=12)
        W.button(row, kind="primary", text="复制", command=ok).pack(
            side="left", padx=4)
        W.button(row, kind="secondary", text="取消", command=dlg.destroy).pack(
            side="left", padx=4)

    def on_revert(self):
        if not self._ensure_loaded():
            return
        if self._baseline is None:
            return
        if not W.confirm(self, "将丢弃全部未导出的修改，恢复到刚载入固件时的配列。"
                               "\n继续吗？"):
            return
        self._km = self._baseline.copy()
        self._dirty = False
        self._selected = None
        self.redraw()
        self._refresh_selection_ui()
        self.status.configure(text="已恢复到载入时的配列", fg=W.C_WARN)
        self._log("撤销全部配列修改")

    # ------------------------------------------------------------ 导出
    def on_save(self, fmt):
        if not self._ensure_loaded():
            return
        if self._fw is None:
            return
        ext = {"uf2": ".uf2", "bin": ".bin", "hex": ".hex"}[fmt]
        default = os.path.splitext(
            os.path.basename(self._fw.source_path or "hw75"))[0]
        default = default.replace("_original", "") + "_modified" + ext
        path = filedialog.asksaveasfilename(
            title="导出固件", defaultextension=ext, initialfile=default,
            filetypes=[("%s 固件" % fmt.upper(), "*" + ext),
                       ("所有文件", "*.*")])
        if not path:
            return
        if os.path.exists(path) and not W.confirm(
                self, "文件已存在：\n%s\n\n覆盖它吗？" % path):
            return
        try:
            img = self._fw
            KM.save_to_firmware(img, self._km)
            n = img.save(path, fmt)
        except Exception as e:
            W.error(self, "导出失败：%s: %s" % (type(e).__name__, e))
            return
        self._dirty = False
        self.status.configure(text="已导出 %s（%d 字节）：%s"
                                   % (fmt.upper(), n, path), fg=W.C_OK)
        self._log("导出 %s 固件：%s（%d 字节）" % (fmt.upper(), path, n))

        if fmt == "uf2":
            W.info(self, "固件已导出：\n\n%s\n\n刷写步骤：\n"
                         "1. 拔掉键盘 USB 线\n"
                         "2. 按住键盘左上角 Fn 键不放，插入 USB 线，进入刷机模式\n"
                         "3. 电脑会出现一个可移动磁盘（U 盘）\n"
                         "4. 把导出的 .uf2 文件拖入该 U 盘\n"
                         "5. 键盘会自动刷写并重启\n\n"
                         "⚠ 刷写期间不要拔线。" % path)

    def on_export_preset(self):
        if not self._ensure_loaded():
            return
        path = filedialog.asksaveasfilename(
            title="导出 ydkb 预设", defaultextension=".txt",
            initialfile="hw75_keymap_preset.txt",
            filetypes=[("ydkb 预设文本", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            text = KM.dump_preset(self._km)
            with open(path, "w", encoding="ascii") as f:
                f.write(text)
        except Exception as e:
            W.error(self, "导出失败：%s" % e)
            return
        self.status.configure(
            text="已导出 ydkb 预设：%s（%d 字符）" % (path, len(text)), fg=W.C_OK)
        self._log("导出 ydkb 预设：%s" % path)

    def on_import_preset(self):
        if not self._ensure_loaded():
            return
        path = filedialog.askopenfilename(
            title="导入 ydkb 预设",
            filetypes=[("预设/文本文件", "*.txt *.json"),
                       ("所有文件", "*.*")])
        if not path:
            return
        try:
            text = open(path, encoding="utf-8", errors="replace").read().strip()
            if text.startswith("{") or text.startswith("["):
                km = KM.Keymap.from_json(text)
            else:
                # ydkb 分享链接里可能用 YDKB 代替 +
                km = KM.load_preset(text.replace("YDKB", "+"))
        except Exception as e:
            W.error(self, "导入失败：%s: %s" % (type(e).__name__, e))
            return
        if not W.confirm(self, "将用导入的预设替换当前全部 8 层配列。\n继续吗？"):
            return
        self._km = km
        self._mark_dirty()
        self.redraw()
        self.status.configure(text="已导入预设：%s" % os.path.basename(path),
                              fg=W.C_OK)
        self._log("导入 ydkb 预设：%s" % path)

    # ------------------------------------------------------------ 杂项
    def _log(self, msg):
        """状态栏日志（App 状态栏为设备状态专用，这里只更新本页）。"""
        try:
            self.status.configure(text=msg, fg=self.app.COLOR_TEXT)
        except Exception:
            pass


def app_bg(app):
    return app.COLOR_BG
