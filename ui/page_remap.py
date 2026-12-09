# -*- coding: utf-8 -*-
"""改键 · 宏页：软件级按键重映射、禁用、宏录制回放；支持按应用作用域。

引擎：core.keyhook（WH_KEYBOARD_LL 拦截 + SendInput/keybd_event 注入）
存储：core/store（data/config.json）
"""
import tkinter as tk
from tkinter import ttk, messagebox

from core import store
from core.keyhook import get_engine, Rule, vk_name, foreground_process
from ui import widgets as WUI


class RemapPage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=app.COLOR_BG)
        self.app = app
        self.engine = get_engine()
        self.rules = []            # list[Rule]
        self.editing = None        # 编辑中的 Rule（None=新建）
        self._capture_cb = None    # 捕获键的临时监听
        self._rec_job = None

        self._build_header()
        self._build_body()

        # 载入存储
        self._load_rules()

    # ---------------- UI ----------------
    def _build_header(self):
        app = self.app
        head = tk.Frame(self, bg=app.COLOR_BG)
        head.pack(fill="x", padx=24, pady=(20, 6))
        tk.Label(head, text="改键 · 宏", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        tk.Label(head,
                 text="软件级实现：低级键盘钩子拦截 + 注入替代键。改键/宏立即生效，"
                      "重启软件后自动恢复；不修改键盘固件。",
                 bg=app.COLOR_BG, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 0))

        self.engine_var = tk.BooleanVar(
            value=bool(store.get_setting("rules_enabled", False)))
        self.sw = tk.Checkbutton(
            head, text="启用改键引擎", variable=self.engine_var,
            command=self._toggle_engine, bg=app.COLOR_BG, fg=app.COLOR_TEXT,
            selectcolor=app.COLOR_CARD, activebackground=app.COLOR_BG,
            activeforeground=app.COLOR_TEXT, font=("Microsoft YaHei UI", 11, "bold"))
        self.sw.pack(anchor="e")

        self.status = tk.Label(head, text="", bg=app.COLOR_BG,
                               font=("Microsoft YaHei UI", 9), anchor="w")
        self.status.pack(fill="x")

    def _build_body(self):
        app = self.app
        body = tk.Frame(self, bg=app.COLOR_BG)
        body.pack(fill="both", expand=True, padx=24, pady=(8, 16))

        # 左：规则列表
        left = tk.Frame(body, bg=app.COLOR_BG)
        left.pack(side="left", fill="both", expand=True)

        bar = tk.Frame(left, bg=app.COLOR_BG)
        bar.pack(fill="x", pady=(0, 6))
        tk.Label(bar, text="规则列表", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
        WUI.button(bar, kind="primary", text="＋ 新建", command=self._new_rule, padx=10, pady=3, font=("Microsoft YaHei UI", 9)
                  ).pack(side="right")
        WUI.button(bar, kind="secondary", text="删除", command=self._delete_rule,
                  padx=10, pady=3,
                  font=("Microsoft YaHei UI", 9)).pack(side="right", padx=6)

        style = ttk.Style()
        try:
            style.configure("Rule.Treeview", rowheight=26,
                            font=("Microsoft YaHei UI", 10))
            style.configure("Rule.Treeview.Heading",
                            font=("Microsoft YaHei UI", 9, "bold"))
        except Exception:
            pass
        self.tree = ttk.Treeview(left, columns=("src", "act", "scope", "on"),
                                 show="headings", style="Rule.Treeview",
                                 height=14)
        for cid, text, width in (("src", "源键", 90), ("act", "动作", 220),
                                 ("scope", "作用域", 150), ("on", "状态", 60)):
            self.tree.heading(cid, text=text)
            self.tree.column(cid, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # 右：编辑器
        right = tk.Frame(body, bg=app.COLOR_CARD, highlightthickness=1,
                         highlightbackground="#e6eaf1", width=360)
        right.pack(side="right", fill="y", padx=(12, 0))
        right.pack_propagate(False)

        tk.Label(right, text="规则编辑", bg=app.COLOR_CARD, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 11, "bold"), anchor="w"
                 ).pack(fill="x", padx=14, pady=(12, 8))

        # 源键
        f = tk.Frame(right, bg=app.COLOR_CARD)
        f.pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(f, text="源键", bg=app.COLOR_CARD, fg="#374151",
                 font=("Microsoft YaHei UI", 10), anchor="w"
                 ).pack(anchor="w")
        row = tk.Frame(f, bg=app.COLOR_CARD)
        row.pack(fill="x")
        self.src_label = tk.Label(row, text="（未设置）", bg="#f3f4f6",
                                  fg=app.COLOR_TEXT, anchor="w", padx=8, pady=4,
                                  font=("Consolas", 11, "bold"), width=16)
        self.src_label.pack(side="left", fill="x", expand=True)
        WUI.button(row, kind="primary", text="捕获", command=self._capture_src, padx=10, pady=3, font=("Microsoft YaHei UI", 9)
                  ).pack(side="right", padx=(6, 0))
        self.src_vk = None

        # 动作类型
        f = tk.Frame(right, bg=app.COLOR_CARD)
        f.pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(f, text="动作类型", bg=app.COLOR_CARD, fg="#374151",
                 font=("Microsoft YaHei UI", 10), anchor="w").pack(anchor="w")
        self.act_var = tk.StringVar(value="key")
        for val, text in (("key", "替换为其他键"), ("block", "禁用该键"),
                          ("seq", "执行宏序列")):
            tk.Radiobutton(f, text=text, variable=self.act_var, value=val,
                           command=self._sync_act, bg=app.COLOR_CARD,
                           fg=app.COLOR_TEXT, selectcolor="white",
                           activebackground=app.COLOR_CARD,
                           font=("Microsoft YaHei UI", 10)
                           ).pack(anchor="w")

        # 目标键（替换时）
        self.f_tgt = tk.Frame(right, bg=app.COLOR_CARD)
        self.f_tgt.pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(self.f_tgt, text="目标键", bg=app.COLOR_CARD, fg="#374151",
                 font=("Microsoft YaHei UI", 10), anchor="w").pack(anchor="w")
        row = tk.Frame(self.f_tgt, bg=app.COLOR_CARD)
        row.pack(fill="x")
        self.tgt_label = tk.Label(row, text="（未设置）", bg="#f3f4f6",
                                  fg=app.COLOR_TEXT, anchor="w", padx=8, pady=4,
                                  font=("Consolas", 11, "bold"), width=16)
        self.tgt_label.pack(side="left", fill="x", expand=True)
        WUI.button(row, kind="primary", text="捕获", command=self._capture_tgt, padx=10, pady=3, font=("Microsoft YaHei UI", 9)
                  ).pack(side="right", padx=(6, 0))
        self.tgt_vk = None

        # 宏（seq 时）
        self.f_macro = tk.Frame(right, bg=app.COLOR_CARD)
        tk.Label(self.f_macro, text="宏序列", bg=app.COLOR_CARD, fg="#374151",
                 font=("Microsoft YaHei UI", 10), anchor="w").pack(anchor="w")
        mrow = tk.Frame(self.f_macro, bg=app.COLOR_CARD)
        mrow.pack(fill="x")
        self.btn_rec = WUI.button(mrow, kind="danger", text="● 开始录制", command=self._toggle_rec,
                                 padx=10, pady=3,
                                 font=("Microsoft YaHei UI", 9, "bold"))
        self.btn_rec.pack(side="left")
        WUI.button(mrow, kind="secondary", text="▶ 试播", command=self._test_macro,
                  padx=10, pady=3,
                  font=("Microsoft YaHei UI", 9)).pack(side="left", padx=6)
        self.macro_text = tk.Text(self.f_macro, height=7, width=38,
                                  font=("Consolas", 9), relief="flat",
                                  bg="#f9fafb", state="disabled")
        self.macro_text.pack(fill="both", expand=True, pady=(6, 0))
        self.macro_events = []

        # 作用域
        f = tk.Frame(right, bg=app.COLOR_CARD)
        f.pack(fill="x", padx=14, pady=(8, 8))
        tk.Label(f, text="作用域", bg=app.COLOR_CARD, fg="#374151",
                 font=("Microsoft YaHei UI", 10), anchor="w").pack(anchor="w")
        self.scope_var = tk.StringVar(value="global")
        tk.Radiobutton(f, text="全局（所有程序）", variable=self.scope_var,
                       value="global", bg=app.COLOR_CARD, fg=app.COLOR_TEXT,
                       selectcolor="white", activebackground=app.COLOR_CARD,
                       font=("Microsoft YaHei UI", 10)).pack(anchor="w")
        tk.Radiobutton(f, text="仅指定应用", variable=self.scope_var,
                       value="app", bg=app.COLOR_CARD, fg=app.COLOR_TEXT,
                       selectcolor="white", activebackground=app.COLOR_CARD,
                       font=("Microsoft YaHei UI", 10)).pack(anchor="w")
        srow = tk.Frame(f, bg=app.COLOR_CARD)
        srow.pack(fill="x", pady=(4, 0))
        self.app_entry = tk.Entry(srow, font=("Consolas", 10), state="disabled")
        self.app_entry.pack(side="left", fill="x", expand=True)
        WUI.button(srow, kind="secondary", text="取前台", command=self._pick_foreground, padx=8,
                  pady=2,
                  font=("Microsoft YaHei UI", 9)).pack(side="right", padx=(6, 0))
        self.scope_var.trace_add("write", lambda *_: self._sync_scope())

        # 按钮
        f = tk.Frame(right, bg=app.COLOR_CARD)
        f.pack(fill="x", padx=14, pady=(10, 14))
        WUI.button(f, kind="success", text="保存规则", command=self._save_rule, pady=6,
                  font=("Microsoft YaHei UI", 10, "bold")).pack(fill="x")
        tk.Label(right, text="", bg=app.COLOR_CARD, fg=app.ERR,
                 font=("Microsoft YaHei UI", 9), anchor="w").pack(fill="x",
                                                                 padx=14)
        self.err_label = right.winfo_children()[-1]

        self._sync_act()
        self._sync_scope()
        self._refresh_status()

    # ---------------- 规则存取 ----------------
    def _load_rules(self):
        self.rules = [Rule.from_dict(d) for d in store.get_rules()]
        self.engine.set_rules(self.rules)
        self._refresh_tree()

    def _persist(self):
        store.set_rules([r.to_dict() for r in self.rules])
        self.engine.set_rules(self.rules)

    def _refresh_tree(self):
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.rules):
            src = vk_name(r.vk)
            at = r.action.get("type")
            if at == "key":
                act = "→ " + vk_name(int(r.action.get("vk", 0)))
            elif at == "block":
                act = "禁用"
            elif at == "seq":
                n = len(r.action.get("events") or [])
                act = "宏（%d 事件）" % n
            else:
                act = "?"
            scope = "全局" if r.scope == "global" else r.scope.replace("app:", "")
            state = "✓ 启用" if r.enabled else "✗ 停用"
            self.tree.insert("", "end", iid=str(i),
                             values=(src, act, scope, state))

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx >= len(self.rules):
            return
        self.editing = self.rules[idx]
        r = self.editing
        self.src_vk = r.vk
        self.src_label.configure(text=vk_name(r.vk))
        self.act_var.set(r.action.get("type", "key"))
        if r.action.get("type") == "key":
            self.tgt_vk = int(r.action.get("vk", 0))
            self.tgt_label.configure(text=vk_name(self.tgt_vk))
        else:
            self.tgt_vk = None
            self.tgt_label.configure(text="（未设置）")
        self.macro_events = list(r.action.get("events") or [])
        self._render_macro()
        if r.scope == "global":
            self.scope_var.set("global")
        else:
            self.scope_var.set("app")
            self.app_entry.delete(0, "end")
            self.app_entry.insert(0, r.scope.replace("app:", ""))
        self._sync_act()

    def _new_rule(self):
        self.editing = None
        self.src_vk = None
        self.src_label.configure(text="（未设置）")
        self.act_var.set("key")
        self.tgt_vk = None
        self.tgt_label.configure(text="（未设置）")
        self.macro_events = []
        self._render_macro()
        self.scope_var.set("global")
        self.app_entry.delete(0, "end")
        self.tree.selection_remove(*self.tree.selection())
        self._sync_act()
        self._set_err("")

    def _delete_rule(self):
        sel = self.tree.selection()
        if not sel:
            self._set_err("请先在列表中选中要删除的规则")
            return
        idx = int(sel[0])
        del self.rules[idx]
        self._persist()
        self._refresh_tree()
        self._new_rule()

    def _save_rule(self):
        self._set_err("")
        if self.src_vk is None:
            self._set_err("请先捕获源键")
            return
        at = self.act_var.get()
        if at == "key":
            if self.tgt_vk is None:
                self._set_err("请先捕获目标键")
                return
            action = {"type": "key", "vk": self.tgt_vk}
        elif at == "block":
            action = {"type": "block"}
        else:
            if not self.macro_events:
                self._set_err("请先录制宏序列")
                return
            action = {"type": "seq", "events": self.macro_events}

        if self.scope_var.get() == "app":
            name = self.app_entry.get().strip()
            if not name:
                self._set_err("请填写应用进程名（如 notepad.exe）")
                return
            if not name.lower().endswith(".exe"):
                name += ".exe"
            scope = "app:" + name
        else:
            scope = "global"

        # 同源键同作用域 → 覆盖
        for r in self.rules:
            if r.vk == self.src_vk and r.scope == scope:
                r.action = action
                r.enabled = True
                self._persist()
                self._refresh_tree()
                return
        self.rules.append(Rule(self.src_vk, action, scope, True,
                               name=vk_name(self.src_vk)))
        self._persist()
        self._refresh_tree()
        if not self.engine_var.get():
            self._set_err("已保存；记得打开顶部「启用改键引擎」")

    # ---------------- 捕获 ----------------
    def _capture_src(self):
        self._start_capture(self._set_src)

    def _capture_tgt(self):
        self._start_capture(self._set_tgt)

    def _set_src(self, vk):
        self.src_vk = vk
        self.src_label.configure(text=vk_name(vk))

    def _set_tgt(self, vk):
        self.tgt_vk = vk
        self.tgt_label.configure(text=vk_name(vk))

    def _start_capture(self, cb):
        if self._capture_cb:
            self.engine.remove_listener(self._capture_cb)
        self._set_err("请按下要捕获的键…（Esc 取消）")
        state = {"done": False}

        def on_event(ev):
            if state["done"] or not ev.down or ev.injected:
                return
            state["done"] = True
            try:
                self.after(0, self._capture_done, cb, ev.vk)
            except Exception:
                pass

        self._capture_cb = on_event
        if not self.engine.start():
            self._set_err("键盘钩子启动失败，无法捕获")
            self._capture_cb = None
            return
        self.engine.add_listener(on_event)

    def _capture_done(self, cb, vk):
        if self._capture_cb:
            self.engine.remove_listener(self._capture_cb)
            self._capture_cb = None
        if vk == 0x1B:  # Esc 取消
            self._set_err("已取消捕获")
            return
        cb(vk)
        self._set_err("")

    # ---------------- 宏 ----------------
    def _toggle_rec(self):
        if self.engine.recording:
            events = self.engine.stop_record()
            self.macro_events = events
            self.btn_rec.configure(text="● 开始录制", bg=self.app.ERR)
            if self._rec_job:
                try:
                    self.after_cancel(self._rec_job)
                except Exception:
                    pass
                self._rec_job = None
            self._render_macro()
            self.act_var.set("seq")
            self._sync_act()
        else:
            if not self.engine.start():
                self._set_err("键盘钩子启动失败，无法录制")
                return
            self.engine.start_record()
            self.btn_rec.configure(text="■ 停止录制", bg="#b45309")
            self._rec_tick()

    def _rec_tick(self):
        if not self.engine.recording:
            return
        n = len(self.engine._recording["events"]) if self.engine._recording else 0
        self.btn_rec.configure(text="■ 录制中（%d）— 点击停止" % n)
        self._rec_job = self.after(150, self._rec_tick)

    def _render_macro(self):
        self.macro_text.configure(state="normal")
        self.macro_text.delete("1.0", "end")
        if not self.macro_events:
            self.macro_text.insert("end", "（无序列）")
        else:
            for vk, down, delay in self.macro_events[:60]:
                self.macro_text.insert(
                    "end", "%s %s  +%dms\n" % (
                        "↓" if down else "↑", vk_name(vk), delay))
            if len(self.macro_events) > 60:
                self.macro_text.insert("end", "… 共 %d 事件\n"
                                       % len(self.macro_events))
        self.macro_text.configure(state="disabled")

    def _test_macro(self):
        if not self.macro_events:
            self._set_err("没有可播放的宏序列")
            return
        self.engine.replay(self.macro_events)
        self._set_err("已开始试播（3 秒后生效，注意目标窗口）")

    # ---------------- 其他 ----------------
    def _pick_foreground(self):
        name = foreground_process()
        if not name:
            self._set_err("无法获取前台进程")
            return
        self.scope_var.set("app")
        self.app_entry.delete(0, "end")
        self.app_entry.insert(0, name)

    def _sync_act(self):
        at = self.act_var.get()
        if at == "key":
            self.f_tgt.pack(fill="x", padx=14, pady=(0, 8))
            self.f_macro.pack_forget()
        elif at == "seq":
            self.f_tgt.pack_forget()
            self.f_macro.pack(fill="x", padx=14, pady=(0, 8))
        else:
            self.f_tgt.pack_forget()
            self.f_macro.pack_forget()

    def _sync_scope(self):
        if self.scope_var.get() == "app":
            self.app_entry.configure(state="normal")
        else:
            self.app_entry.configure(state="disabled")

    def _toggle_engine(self):
        on = self.engine_var.get()
        if on and not self.engine.start():
            self.engine_var.set(False)
            self._set_err("钩子启动失败：%s" % (self.engine.last_error or "未知"))
            self._refresh_status()
            return
        self.engine.rules_enabled = on
        store.set_setting("rules_enabled", on)
        self._refresh_status()

    def _refresh_status(self):
        hook = "运行中" if (self.engine._thread and self.engine._thread.is_alive()
                            and self.engine._hook) else "未启动"
        n = len([r for r in self.rules if r.enabled])
        if self.engine_var.get():
            self.status.configure(
                text="钩子：%s · 启用规则 %d 条 · 拦截线程：%s"
                     % (hook, n, "已开启" if self.engine.rules_enabled else "已关闭"),
                fg=self.app.OK if self.engine.rules_enabled else self.app.WARN)
        else:
            self.status.configure(
                text="钩子：%s · 规则 %d 条（引擎未启用，改键不生效）" % (hook, n),
                fg=self.app.COLOR_SUB)

    def _set_err(self, text):
        self.err_label.configure(text=text)

    # ---------------- 生命周期 ----------------
    def on_show(self):
        if self._capture_cb:
            self.engine.remove_listener(self._capture_cb)
            self._capture_cb = None
        # 引擎开关以存储为准（其他页可能改过）
        self.engine_var.set(bool(store.get_setting("rules_enabled", False)))
        self.engine.rules_enabled = self.engine_var.get()
        self._refresh_status()

    def on_hide(self):
        if self._capture_cb:
            self.engine.remove_listener(self._capture_cb)
            self._capture_cb = None
        if self.engine.recording:
            self.engine.stop_record()
            self.btn_rec.configure(text="● 开始录制", bg=self.app.ERR)
        if self._rec_job:
            try:
                self.after_cancel(self._rec_job)
            except Exception:
                pass
            self._rec_job = None
        # 离开页面时规则保持存储状态（引擎开关持久）
