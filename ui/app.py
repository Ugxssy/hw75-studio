# -*- coding: utf-8 -*-
"""主窗口：深青顶栏（品牌 / 区域导航 / 设备状态）+ 下划线标签页 + 页面容器。

布局对齐 RayKey for HW75 配置台：
  顶栏  #132e32  品牌徽标 + 区域导航（主页 / 键盘 / 扩展 / 工具）+ 设备状态
  标签  下划线式 page-nav，激活项薄荷主色
  内容  浅灰绿底 #f1f5f4 + 纸白卡片
"""
import collections
import time
import tkinter as tk

from core.device import get_center
from core.paths import resource
from ui import theme

APP_VERSION = "1.17.0"

# 区域 -> [(页面 tag, 标签文字)]
AREAS = [
    ("home", "主页", [("home", "设备总览")]),
    ("board", "键盘", [("keymap", "配列编辑"), ("test", "按键测试"),
                       ("remap", "改键 · 宏"), ("fn", "Fn 速查")]),
    ("ext", "扩展", [("dashboard", "墨水屏"), ("dynamic", "Dynamic 模块")]),
    ("tools", "工具", [("firmware", "固件助手")]),
]

# 页面 tag -> 所属区域
PAGE_AREA = {tag: area for area, _n, tabs in AREAS for tag, _t in tabs}


class NavButton(tk.Label):
    """顶栏区域导航按钮（深底 + 薄荷激活胶囊）。"""

    def __init__(self, master, text, tag, on_click):
        super().__init__(master, text=text, bg=theme.HEADER_NAV_BG,
                         fg=theme.HEADER_NAV_FG,
                         font=("Microsoft YaHei UI", 10, "bold"),
                         padx=14, pady=6, cursor="hand2")
        self.tag = tag
        self._on_click = on_click
        self._active = False
        self.bind("<Button-1>", lambda e: self._on_click(self.tag))
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))

    def _hover(self, on):
        if self._active:
            return
        self.configure(bg=theme.HEADER_NAV_HOVER if on
                       else theme.HEADER_NAV_BG,
                       fg="#ffffff" if on else theme.HEADER_NAV_FG)

    def set_active(self, on):
        self._active = on
        if on:
            self.configure(bg=theme.HEADER_NAV_ACT_BG,
                           fg=theme.HEADER_NAV_ACT_FG)
        else:
            self.configure(bg=theme.HEADER_NAV_BG, fg=theme.HEADER_NAV_FG)


class App(tk.Frame):
    # 页面统一引用的调色板（指向 theme token）
    COLOR_BG = theme.BG
    COLOR_CARD = theme.PAPER
    COLOR_TEXT = theme.INK
    COLOR_SUB = theme.MUTED
    COLOR_SIDE = theme.HEADER_BG
    COLOR_SIDE_HOVER = theme.HEADER_NAV_HOVER
    COLOR_SIDE_ACT = theme.HEADER_NAV_ACT_BG
    COLOR_SIDE_FG = theme.HEADER_NAV_FG
    COLOR_SIDE_ACT_FG = theme.HEADER_NAV_ACT_FG
    ACCENT = theme.MINT
    OK = theme.OK
    WARN = theme.WARN
    ERR = theme.ERR

    def __init__(self, master):
        super().__init__(master, bg=theme.BG)
        self.master = master
        self.pages = {}
        self.current = None
        self.buttons = {}          # 区域 tag -> NavButton（兼容旧调用）
        self._tabs = {}            # 页面 tag -> 标签 Label

        try:
            theme.apply(master)
        except Exception:
            pass

        self._build_header()
        self._build_tabs()

        # 内容区
        self.body = tk.Frame(self, bg=theme.BG)
        self.body.pack(side="top", fill="both", expand=True)
        self.content = tk.Frame(self.body, bg=theme.BG)
        self.content.pack(fill="both", expand=True)

        # 状态栏（贴底，浅底细线）
        self.status = tk.Label(self, text="正在探测设备…", anchor="w",
                               bg=theme.PAPER, fg=theme.MUTED,
                               highlightthickness=1,
                               highlightbackground=theme.LINE,
                               font=("Microsoft YaHei UI", 9), padx=16, pady=6)
        self.status.pack(side="bottom", fill="x")

        # 设备中心
        self.center = get_center()
        self.center.add_listener(self._on_device_change)
        self.center.start()

        # 轻量日志（内存环形缓冲，供各页面写操作记录）
        self.log_lines = collections.deque(maxlen=300)

        # 注册页面（懒加载）
        self._page_factories = {}
        self.show("home")
        # 打开软件即自动刷新仪表盘：延迟预建页面并静默启动
        self.after(400, self._auto_start_dashboard)

    # ------------------------------------------------------------ 顶栏
    def _build_header(self):
        self.header = tk.Frame(self, bg=theme.HEADER_BG)
        self.header.pack(side="top", fill="x")

        inner = tk.Frame(self.header, bg=theme.HEADER_BG)
        inner.pack(fill="x", padx=20, pady=10)

        # 品牌
        brand = tk.Frame(inner, bg=theme.HEADER_BG)
        brand.pack(side="left")
        badge = tk.Canvas(brand, bg=theme.HEADER_BG, highlightthickness=0,
                          bd=0, width=30, height=30)
        badge.pack(side="left")
        theme.rounded_rect(badge, 1, 1, 29, 29, r=7,
                           fill=theme.HEADER_NAV_ACT_BG, outline="")
        badge.create_text(15, 15, text="R", fill=theme.HEADER_NAV_ACT_FG,
                          font=("Segoe UI", 13, "bold"))
        tk.Label(brand, text="HW-75 Studio", bg=theme.HEADER_BG,
                 fg=theme.HEADER_FG, font=("Segoe UI", 13, "bold")
                 ).pack(side="left", padx=(10, 0))
        tk.Label(brand, text="瀚文75 控制中心 · v%s" % APP_VERSION,
                 bg=theme.HEADER_BG, fg="#8fb3ad",
                 font=("Microsoft YaHei UI", 9)
                 ).pack(side="left", padx=(10, 0), pady=(3, 0))

        # 区域导航（分段胶囊）
        nav = tk.Frame(inner, bg=theme.HEADER_NAV_BG, highlightthickness=1,
                       highlightbackground=theme.HEADER_NAV_LINE)
        nav.pack(side="left", padx=(28, 0))
        for area, _name, _tabs in AREAS:
            b = NavButton(nav, _name, area, self._on_area)
            b.pack(side="left", padx=2, pady=2)
            self.buttons[area] = b

        # 右侧设备状态
        right = tk.Frame(inner, bg=theme.HEADER_BG)
        right.pack(side="right")
        self._dev_dot = tk.Canvas(right, bg=theme.HEADER_BG,
                                  highlightthickness=0, bd=0,
                                  width=12, height=12)
        self._dev_dot.pack(side="left", padx=(0, 6))
        self._dev_dot.create_oval(2, 2, 10, 10, fill="#6b8a86", outline="")
        self.dev_label = tk.Label(right, text="设备待识别", bg=theme.HEADER_BG,
                                  fg=theme.HEADER_NAV_FG,
                                  font=("Microsoft YaHei UI", 9))
        self.dev_label.pack(side="left")

    # ------------------------------------------------------------ 标签页
    def _build_tabs(self):
        self.tabbar = tk.Frame(self, bg=theme.BG)
        self.tabbar.pack(side="top", fill="x", padx=20)
        self._tab_row = tk.Frame(self.tabbar, bg=theme.BG)
        self._tab_row.pack(side="top", fill="x")
        self._tab_line = tk.Frame(self.tabbar, bg=theme.LINE, height=1)
        self._tab_line.pack(side="top", fill="x")

    def _render_tabs(self, area):
        for child in self._tab_row.winfo_children():
            child.destroy()
        self._tabs.clear()
        for tag, text in next(t for a, _n, t in AREAS if a == area):
            b = tk.Label(self._tab_row, text=text, bg=theme.BG,
                         fg=theme.MUTED, font=("Microsoft YaHei UI", 10),
                         padx=2, pady=11, cursor="hand2")
            b.pack(side="left", padx=(0, 28))
            b.bind("<Button-1>", lambda e, t=tag: self.show(t))
            self._tabs[tag] = b

    def _mark_tab(self, tag):
        for t, b in self._tabs.items():
            b.configure(fg=theme.MINT if t == tag else theme.MUTED,
                        font=("Microsoft YaHei UI", 10,
                              "bold" if t == tag else "normal"))

    # ------------------------------------------------------------ 日志
    def log(self, msg):
        """记录一条操作日志（写入内存缓冲并打印到控制台）。"""
        line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
        try:
            self.log_lines.append(line)
            print("[HW-75] " + line)
        except Exception:
            pass

    # ------------------------------------------------------------ 页面管理
    def register(self, tag, factory):
        self._page_factories[tag] = factory

    def _ensure_page(self, tag):
        """预建页面实例（不显示）；已存在则直接返回，找不到工厂返回 None。"""
        if tag in self.pages:
            return self.pages[tag]
        factory = self._page_factories.get(tag)
        if factory is None:
            factory = self._builtin(tag)
        if factory is None:
            return None
        self.pages[tag] = factory(self.content, self)
        return self.pages[tag]

    def _auto_start_dashboard(self):
        """打开软件即自动刷新：预建仪表盘页并静默启动调度。"""
        try:
            page = self._ensure_page("dashboard")
            if page is not None and hasattr(page, "try_auto_start"):
                page.try_auto_start()
        except Exception as e:  # noqa: BLE001 — 自动启动失败不得影响主窗口
            self.log("仪表盘自动刷新启动异常: %s: %s" % (type(e).__name__, e))

    def _on_area(self, area):
        tabs = next(t for a, _n, t in AREAS if a == area)
        if not tabs:
            return
        # 已在本区域则保持当前页，否则跳到该区域第一个页面
        if self.current in [t for t, _ in tabs]:
            return
        self.show(tabs[0][0])

    def show(self, tag):
        if self.current == tag:
            return
        area = PAGE_AREA.get(tag)
        if area is None:
            return
        if self.current and self.current in self.pages:
            page = self.pages[self.current]
            if hasattr(page, "on_hide"):
                try:
                    page.on_hide()
                except Exception:
                    pass
            page.pack_forget()

        page = self._ensure_page(tag)
        if page is None:
            return
        page.pack(fill="both", expand=True)
        self.current = tag
        for a, b in self.buttons.items():
            b.set_active(a == area)
        self._render_tabs(area)
        self._mark_tab(tag)
        if hasattr(page, "on_show"):
            try:
                page.on_show()
            except Exception:
                pass

    @staticmethod
    def _builtin(tag):
        if tag == "home":
            from ui.page_home import HomePage
            return HomePage
        if tag == "test":
            from ui.page_test import TestPage
            return TestPage
        if tag == "remap":
            from ui.page_remap import RemapPage
            return RemapPage
        if tag == "firmware":
            from ui.page_firmware import FirmwarePage
            return FirmwarePage
        if tag == "fn":
            from ui.page_fn import FnPage
            return FnPage
        if tag == "keymap":
            from ui.page_keymap import KeymapPage
            return KeymapPage
        if tag == "dashboard":
            from ui.page_dashboard import DashboardPage
            return DashboardPage
        if tag == "dynamic":
            from ui.page_dynamic import DynamicPage
            return DynamicPage
        return None

    # ------------------------------------------------------------ 设备状态
    def _on_device_change(self, kb, dyn, boot):
        # 轮询线程回调 → 转主线程执行
        try:
            self.after(0, self._update_status, kb, dyn, boot)
        except Exception:
            pass

    def _update_status(self, kb, dyn, boot):
        parts = []
        if kb.connected:
            fw = {"YDKB": "YDKB 固件", "Vial": "Vial 固件",
                  "ZMK": "ZMK 固件"}.get(kb.firmware, kb.firmware)
            parts.append("键盘 ✓ %s" % fw)
        else:
            parts.append("键盘 ✗ 未连接")
        if dyn.available:
            parts.append("Dynamic ✓ 已连接（可在线控制）")
        elif dyn.connected:
            parts.append("Dynamic △ 已连接（通信口缺失）")
        else:
            parts.append("Dynamic ✗ 未连接")
        if boot.connected:
            roots = ",".join(d["root"] for d in boot.drives)
            parts.append("Bootloader U盘 ✓ %s" % roots)
        err = self.center.last_error
        if err:
            parts.append("⚠ " + err)
        self.status.configure(text="   ·   ".join(parts))

        # 顶栏设备指示
        online = kb.connected or dyn.connected
        self.dev_label.configure(
            text="主键盘已连接" if kb.connected else
                 ("Dynamic 已连接" if dyn.connected else "设备未连接"))
        self._dev_dot.delete("all")
        self._dev_dot.create_oval(
            2, 2, 10, 10,
            fill="#3ddc97" if online else "#6b8a86", outline="")

        # Dynamic 就绪 → 仪表盘若在等待设备则自动开始刷新（打开软件即刷新）
        if dyn.connected:
            p = self.pages.get("dashboard")
            if p is not None and hasattr(p, "on_device_ready"):
                try:
                    p.on_device_ready()
                except Exception:
                    pass

    def shutdown(self):
        try:
            for page in self.pages.values():
                # 先给页面机会停掉自己的后台线程（仪表盘调度/预览线程）
                if hasattr(page, "shutdown"):
                    try:
                        page.shutdown()
                    except Exception:
                        pass
                if hasattr(page, "on_hide"):
                    try:
                        page.on_hide()
                    except Exception:
                        pass
        finally:
            self.center.stop()
