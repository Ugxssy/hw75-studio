# -*- coding: utf-8 -*-
"""按键测试页：75% 配列可视化 + 实时按下状态 + 按键计数 + 全键无冲检测。

配列依据 ref/hw75_keyboard.keymap（HW-75 实际布局）。
事件来源：core.keyhook 低级键盘钩子（钩子线程 → deque → UI 轮询）。
"""
import time
import tkinter as tk
from collections import deque

from core.keyhook import get_engine, vk_name
from ui import widgets as WUI

UNIT = 48          # 1u 宽度
KH = 46            # 键高
GAP = 5            # 键间距
PAD = 10

# 75% 配列：(标签, VK, 宽度u)；VK 字母/数字即 ord(大写字符)
ROW1 = ([("Esc", 0x1B, 1)]
        + [("F%d" % i, 0x6F + i, 1) for i in range(1, 13)]
        + [("Pause", 0x13, 1)])                                     # 14u（居中）

ROW2 = ([("`", 0xC0, 1)]
        + [(str(d), 0x30 + d if d else 0x30, 1) for d in range(10)]
        + [("-", 0xBD, 1), ("=", 0xBB, 1),
           ("Backspace", 0x08, 2), ("Ins", 0x2D, 1)])               # 16u

ROW3 = ([("Tab", 0x09, 1.5)]
        + [(c, ord(c), 1) for c in "QWERTYUIOP"]
        + [("[", 0xDB, 1), ("]", 0xDD, 1), ("\\", 0xDC, 1.5),
           ("Del", 0x2E, 1)])                                       # 16u

ROW4 = ([("Caps", 0x14, 1.75)]
        + [(c, ord(c), 1) for c in "ASDFGHJKL"]
        + [(";", 0xBA, 1), ("'", 0xDE, 1), ("Enter", 0x0D, 2.25),
           ("PgUp", 0x21, 1)])                                      # 16u

ROW5 = ([("LShift", 0xA0, 2.25)]
        + [(c, ord(c), 1) for c in "ZXCVBNM"]
        + [(",", 0xBC, 1), (".", 0xBE, 1), ("/", 0xBF, 1),
           ("RShift", 0xA1, 1.75), ("↑", 0x26, 1), ("PgDn", 0x22, 1)])  # 16u

ROW6 = ([("LCtrl", 0xA2, 1.25), ("LGui", 0x5B, 1.25), ("LAlt", 0xA4, 1.25),
         ("Space", 0x20, 6.25), ("RAlt", 0xA5, 1.25), ("Fn", None, 1),
         ("RCtrl", 0xA3, 1.25), ("←", 0x25, 1), ("↓", 0x28, 1),
         ("→", 0x27, 1)])                                           # 16.5u

ROWS = [ROW1, ROW2, ROW3, ROW4, ROW5, ROW6]
ROW_WIDTH = 16.5     # 最宽行（u）

# 全键无冲检测：home 行 8 键（双手食指到小指自然覆盖，可同时按住）
NKRO_TARGET = [0x41, 0x53, 0x44, 0x46, 0x4A, 0x4B, 0x4C, 0xBA]  # A S D F J K L ;
NKRO_SECONDS = 12


class TestPage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=app.COLOR_BG)
        self.app = app
        self.engine = get_engine()

        # ---------- 状态 ----------
        self.down = set()            # 当前按下的 VK
        self.counts = {}             # vk -> 按下次数
        self.max_sim = 0             # 历史最大同时按下
        self.total = 0               # 总按下次数
        self.unmapped = {}           # 布局外按键计数（媒体键等）
        self.log = deque(maxlen=200)
        self._queue = deque()        # 钩子线程 → UI

        # NKRO 测试状态
        self.nkro_active = False
        self.nkro_deadline = 0.0
        self.nkro_max = 0
        self.nkro_result = "尚未测试"

        self._poll_job = None
        self._tick_job = None
        self._listening = False
        self.key_widgets = {}        # vk -> [[rect, label, count_text], ...]
        self.fn_widget = None

        self._build_header()
        self._build_canvas()
        self._build_stats()

    # ---------- UI 构建 ----------
    def _build_header(self):
        app = self.app
        head = tk.Frame(self, bg=app.COLOR_BG)
        head.pack(fill="x", padx=24, pady=(20, 6))
        tk.Label(head, text="按键测试", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        tk.Label(head, text="按下任意键即可高亮；绿色=当前按下，角标=累计次数。"
                            "Fn 由固件内部处理，通常不上报系统。",
                 bg=app.COLOR_BG, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 0))

        btns = tk.Frame(head, bg=app.COLOR_BG)
        btns.pack(anchor="e", pady=(6, 0))
        self.btn_nkro = WUI.button(
            btns, kind="primary", text="开始全键无冲检测", command=self._toggle_nkro, padx=14, pady=6, font=("Microsoft YaHei UI", 10, "bold"))
        self.btn_nkro.pack(side="left")
        WUI.button(btns, kind="secondary", text="重置统计", command=self._reset,
                  padx=14, pady=6,
                  font=("Microsoft YaHei UI", 10)).pack(side="left", padx=8)

        self.nkro_hint = tk.Label(
            self, text="", bg=app.COLOR_BG, fg=app.WARN,
            font=("Microsoft YaHei UI", 10, "bold"), anchor="w")
        self.nkro_hint.pack(fill="x", padx=24)

    def _build_canvas(self):
        app = self.app
        cw = int(ROW_WIDTH * UNIT) + PAD * 2
        ch = len(ROWS) * (KH + GAP) + PAD * 2
        wrap = tk.Frame(self, bg=app.COLOR_BG)
        wrap.pack(fill="x", padx=24, pady=(4, 0))
        self.canvas = tk.Canvas(wrap, width=cw, height=ch,
                                bg="#eef1f6", highlightthickness=0)
        self.canvas.pack()
        self._draw_keys()

    def _draw_keys(self):
        c = self.canvas
        total_w = ROW_WIDTH * UNIT
        y = PAD
        for row in ROWS:
            row_w = sum(w for _, _, w in row) * UNIT
            x = PAD + (total_w - row_w) / 2   # 窄行居中
            for label, vk, w in row:
                kw = w * UNIT - GAP
                x0, y0 = x, y
                x1, y1 = x + kw, y + KH
                rect = c.create_rectangle(
                    x0, y0, x1, y1, fill="#ffffff", outline="#c9d2e0",
                    width=1)
                tid = c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=label,
                                    fill="#374151",
                                    font=("Segoe UI", 9 if len(label) > 3 else 10))
                cnt = c.create_text(x1 - 4, y0 + 3, text="", anchor="ne",
                                    fill="#9ca3af", font=("Consolas", 7))
                if vk is None:
                    c.itemconfig(rect, fill="#eef1f7", dash=(3, 3))
                    c.itemconfig(tid, fill="#9ca3af")
                    self.fn_widget = [rect, tid, cnt]
                else:
                    self.key_widgets.setdefault(vk, []).append(
                        [rect, tid, cnt])
                x += w * UNIT
            y += KH + GAP

    def _build_stats(self):
        app = self.app
        row = tk.Frame(self, bg=app.COLOR_BG)
        row.pack(fill="both", expand=True, padx=24, pady=(10, 16))

        # 左：统计卡片
        left = tk.Frame(row, bg=app.COLOR_BG)
        left.pack(side="left", fill="y")

        def card(title):
            f = tk.Frame(left, bg=app.COLOR_CARD, highlightthickness=1,
                         highlightbackground="#e6eaf1")
            f.pack(fill="x", pady=(0, 8))
            tk.Label(f, text=title, bg=app.COLOR_CARD, fg=app.COLOR_SUB,
                     font=("Microsoft YaHei UI", 9), anchor="w"
                     ).pack(fill="x", padx=12, pady=(8, 0))
            v = tk.Label(f, text="", bg=app.COLOR_CARD, fg=app.COLOR_TEXT,
                         font=("Microsoft YaHei UI", 11, "bold"), anchor="w",
                         justify="left")
            v.pack(fill="x", padx=12, pady=(2, 8))
            return v

        self.v_down = card("当前按下")
        self.v_max = card("历史最大同按")
        self.v_total = card("累计按下")
        self.v_nkro = card("全键无冲检测")

        # 右：事件日志
        right = tk.Frame(row, bg=app.COLOR_CARD, highlightthickness=1,
                         highlightbackground="#e6eaf1")
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        tk.Label(right, text="最近事件", bg=app.COLOR_CARD, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9), anchor="w"
                 ).pack(fill="x", padx=12, pady=(8, 0))
        self.log_text = tk.Text(right, bg=app.COLOR_CARD, fg=app.COLOR_TEXT,
                                font=("Consolas", 9), relief="flat",
                                state="disabled", height=10, wrap="none",
                                highlightthickness=0)
        self.log_text.pack(fill="both", expand=True, padx=12, pady=(4, 8))
        self.log_text.tag_configure("down", foreground="#16a34a")
        self.log_text.tag_configure("up", foreground="#64748b")
        self.log_text.tag_configure("other", foreground="#2563eb")

    # ---------- 生命周期 ----------
    def on_show(self):
        if not self.engine.start():
            self.nkro_hint.configure(
                text="⚠ 键盘钩子启动失败：%s" % (self.engine.last_error or "未知错误"),
                fg=self.app.ERR)
        if not self._listening:
            self.engine.add_listener(self._on_event)
            self._listening = True
        self._poll()

    def on_hide(self):
        if self._listening:
            self.engine.remove_listener(self._on_event)
            self._listening = False
        for job in (self._poll_job, self._tick_job):
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self._poll_job = self._tick_job = None
        # 退出页面时取消进行中的 NKRO 测试
        if self.nkro_active:
            self.nkro_active = False
            self.btn_nkro.configure(text="开始全键无冲检测",
                                    bg=self.app.ACCENT)
            self.nkro_hint.configure(text="")

    # ---------- 事件 ----------
    def _on_event(self, ev):
        # 钩子线程回调 → 仅入队
        self._queue.append(ev)

    def _poll(self):
        if not self._listening:
            return
        events = []
        try:
            while True:
                events.append(self._queue.popleft())
        except IndexError:
            pass
        changed = False
        for ev in events:
            self._handle(ev)
            changed = True
        if changed:
            self._refresh_stats()
            self._render_log_tail()
        self._poll_job = self.after(33, self._poll)

    def _handle(self, ev):
        vk = ev.vk
        ts = time.strftime("%H:%M:%S", time.localtime(ev.time))
        ms = int(ev.time * 1000) % 1000
        name = vk_name(vk)
        in_layout = vk in self.key_widgets

        if ev.down:
            if vk not in self.down:
                self.down.add(vk)
                if len(self.down) > self.max_sim:
                    self.max_sim = len(self.down)
            self.counts[vk] = self.counts.get(vk, 0) + 1
            self.total += 1
            if not in_layout:
                self.unmapped[vk] = self.unmapped.get(vk, 0) + 1
            # NKRO 窗口内统计目标键
            if self.nkro_active and vk in NKRO_TARGET:
                hit = len(self.down & set(NKRO_TARGET))
                if hit > self.nkro_max:
                    self.nkro_max = hit
            self.log.append((ts, ms, name, True, in_layout, ev.injected))
        else:
            self.down.discard(vk)
            self.log.append((ts, ms, name, False, in_layout, ev.injected))

        self._paint(vk, vk in self.down)

    def _paint(self, vk, is_down):
        widgets = self.key_widgets.get(vk)
        if not widgets:
            return
        for rect, tid, cnt in widgets:
            if is_down:
                self.canvas.itemconfig(rect, fill="#22c55e",
                                       outline="#15803d", width=2)
                self.canvas.itemconfig(tid, fill="#ffffff")
            else:
                self.canvas.itemconfig(rect, fill="#ffffff",
                                       outline="#c9d2e0", width=1)
                self.canvas.itemconfig(tid, fill="#374151")
            n = self.counts.get(vk, 0)
            self.canvas.itemconfig(cnt, text=str(n) if n else "",
                                   fill="#ffffff" if is_down else "#9ca3af")

    # ---------- NKRO ----------
    def _toggle_nkro(self):
        if self.nkro_active:
            self.nkro_active = False
            self.btn_nkro.configure(text="开始全键无冲检测",
                                    bg=self.app.ACCENT)
            self.nkro_hint.configure(text="")
            if self._tick_job:
                self.after_cancel(self._tick_job)
                self._tick_job = None
            self._restore_target_keys()
            return

        self.nkro_active = True
        self.nkro_deadline = time.time() + NKRO_SECONDS
        self.nkro_max = 0
        self.nkro_result = "进行中…"
        self.btn_nkro.configure(text="停止检测", bg=self.app.WARN)
        # 高亮目标键
        for vk in NKRO_TARGET:
            for rect, _tid, _cnt in self.key_widgets.get(vk, []):
                self.canvas.itemconfig(rect, outline="#f59e0b", width=3)
        self._update_nkro_hint()
        self._tick()

    def _tick(self):
        if not self.nkro_active:
            return
        remain = self.nkro_deadline - time.time()
        if remain <= 0:
            self._finish_nkro()
            return
        self._update_nkro_hint()
        self._tick_job = self.after(200, self._tick)

    def _update_nkro_hint(self):
        if not self.nkro_active:
            return
        remain = max(0, self.nkro_deadline - time.time())
        cur = len(self.down & set(NKRO_TARGET))
        best = max(self.nkro_max, cur)
        self.nkro_hint.configure(
            text="🔴 无冲检测中：请同时按住橙色高亮的 8 个键（A S D F J K L ;）"
                 "并保持 —— 当前 %d/8，峰值 %d/8，剩余 %.0f 秒"
                 % (cur, best, remain))

    def _restore_target_keys(self):
        for vk in NKRO_TARGET:
            for rect, _tid, _cnt in self.key_widgets.get(vk, []):
                if vk in self.down:
                    self.canvas.itemconfig(rect, outline="#15803d", width=2)
                else:
                    self.canvas.itemconfig(rect, outline="#c9d2e0", width=1)

    def _finish_nkro(self):
        self.nkro_active = False
        if self._tick_job:
            self.after_cancel(self._tick_job)
            self._tick_job = None
        self.btn_nkro.configure(text="重新检测", bg=self.app.ACCENT)
        self._restore_target_keys()
        n = self.nkro_max
        if n >= 8:
            self.nkro_result = "✅ 通过：%d/8 键同时响应（NKRO）" % n
            color = self.app.OK
        elif n >= 7:
            self.nkro_result = "✅ 通过：%d/8 键同时响应（超过 6KRO）" % n
            color = self.app.OK
        elif n >= 6:
            self.nkro_result = "⚠ %d/8 —— 受 6KRO 限制" % n
            color = self.app.WARN
        else:
            self.nkro_result = "✗ 仅 %d/8 同时响应（可能按法不齐或固件限制）" % n
            color = self.app.ERR
        self.nkro_hint.configure(text=self.nkro_result, fg=color)
        self._refresh_stats()

    # ---------- 统计渲染 ----------
    def _refresh_stats(self):
        names = " ".join(vk_name(v) for v in sorted(self.down)) or "（无）"
        if len(names) > 46:
            names = names[:44] + "…"
        self.v_down.configure(text="%s   （%d 键同按）" % (names, len(self.down)))
        self.v_max.configure(text="%d 键" % self.max_sim,
                             fg=self.app.OK if self.max_sim > 6
                             else self.app.COLOR_TEXT)
        extra = ""
        if self.unmapped:
            tops = sorted(self.unmapped.items(),
                          key=lambda kv: -kv[1])[:4]
            extra = "\n布局外：" + "  ".join(
                "%s×%d" % (vk_name(v), n) for v, n in tops)
        self.v_total.configure(text="%d 次%s" % (self.total, extra))
        self.v_nkro.configure(text=self.nkro_result,
                              fg=self.app.OK if self.nkro_result.startswith("✅")
                              else (self.app.WARN if self.nkro_result.startswith("⚠")
                                    else self.app.COLOR_TEXT))

    def _render_log_tail(self):
        if not self.log:
            return
        tail = list(self.log)[-14:]
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        for ts, ms, name, down, in_layout, injected in tail:
            arrow = "↓" if down else "↑"
            tag = "down" if down else "up"
            if not in_layout:
                tag = "other"
            suffix = " [注入]" if injected else ""
            self.log_text.insert(
                "end", "%s.%03d  %s %s%s\n" % (ts, ms, arrow, name, suffix),
                tag)
        self.log_text.configure(state="disabled")

    def _reset(self):
        self.down.clear()
        self.counts.clear()
        self.unmapped.clear()
        self.log.clear()
        self.max_sim = 0
        self.total = 0
        self.nkro_result = "尚未测试"
        for vk, widgets in self.key_widgets.items():
            for rect, tid, cnt in widgets:
                self.canvas.itemconfig(rect, fill="#ffffff",
                                       outline="#c9d2e0", width=1)
                self.canvas.itemconfig(tid, fill="#374151")
                self.canvas.itemconfig(cnt, text="")
        self.nkro_hint.configure(text="", fg=self.app.WARN)
        self._refresh_stats()
        self._render_log_tail()
