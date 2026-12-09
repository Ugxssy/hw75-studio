# -*- coding: utf-8 -*-
"""仪表盘页（两页翻页）：
    第 1 页 — 墨水屏分区局部刷新（硬件信息 / 时钟 / 日历 / 天气）+ 和风天气配置
    第 2 页 — 小米 MiMo 大模型 Token 用量与余额查询

第 1 页分区布局与 partial 策略沿用参考实现（hwc/dashboard.py）：
    y =   0 ..  50   硬件信息（CPU 占用/频率、内存占用/可用）+ 左上角图标
    y =  80 .. 130   时钟（时:分，每分钟刷新）
    y = 140 .. 180   日历（日期 + 星期，每天刷新）
    y = 185 .. 285   天气（图标 + 温度 + 天气文字，每 30 分钟刷新）

各区宽度均为 8 的倍数（固件要求 image_len == width*height/8）。
设备通信走 core.usbcomm（与 Dynamic 页共用同一单例客户端，串行队列避免并发）。

翻页：页头右侧 ‹ 1/2 › 控件，page1/page2 两个容器 pack_forget/pack 切换；
第 1 页布局与功能完全不变（仅父容器由 self 换为 page1）。
MiMo 查询走既有任务队列（worker 线程），不阻塞 UI。
"""
import collections
import configparser
import json
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog

from PIL import Image, ImageTk

from core import dashboard as DB
from core import eink as EK
from core import eink_pages as EP
from core import knob_flip as KF
from core import mimo as MO
from core import weather as W
from core.paths import writable
from core.usbcomm import UsbCommError, get_client
from ui import theme
from ui import widgets as WUI

# 各分区默认刷新间隔（秒）
DEFAULT_INTERVALS = {
    "hw": 2.0,           # 硬件信息（原软件 2 秒）
    "clock": 60.0,       # 时钟（原软件 60 秒）
    "calendar": 3600.0,  # 日历（每小时足够）
    "weather": 1800.0,   # 天气（原软件 30 分钟，和风免费额度有限）
}

# 各分区默认是否用局部刷新（沿用原软件策略）
DEFAULT_PARTIAL = {
    "hw_icons": True,
    "hw_info": True,
    "clock": False,      # 时钟区用全刷
    "calendar": True,
    "weather": False,    # 天气区用全刷以顺带清屏
}

# 换页推送前自动清屏的次数（黑白交替全刷，沿用 core.eink.clean_frames 的 4 帧序列）
CLEAN_ROUNDS = 4

REGION_LABELS = {
    "hw_icons": "硬件图标",
    "hw_info": "硬件信息",
    "clock": "时钟",
    "calendar": "日历",
    "weather": "天气",
}

# 分组键 -> 实际推送的分区名
PARTIAL_MAP_KEYS = {
    "hw": ["hw_icons", "hw_info"],
    "clock": ["clock"],
    "calendar": ["calendar"],
    "weather": ["weather"],
}

# 页头副文案（两页各一句，切页时替换）
SUB_TITLE_1 = ("分区局部刷新：硬件信息(2s) / 时钟(60s) / 日历(1h) / 天气(30min)，"
               "各区独立节奏互不干扰，避免整屏闪黑。打开软件即自动启动，"
               "可随时手动停止。")
SUB_TITLE_2 = ("查询小米 MiMo 大模型的 Token 用量与余额：sk- 按量付费显示余额与"
               "每日 token 用量，tp- Token Plan 显示套餐积分与计费周期。"
               "两种 Key 按前缀自动识别、不可混用。")

# 第 2 页统计范围选项（标签 -> 天数；usage/daily 官方上限 31 天）
MIMO_DAYS_OPTIONS = (("今日", 1), ("近 7 天", 7),
                     ("近 14 天", 14), ("近 30 天", 30))

# ---------------------------------------------------------------- 翻页列表
# 页面类型（kind -> 显示名 / 说明）。设备协议只有 EINK_SET_IMAGE，
# EinkImage.id 作页号写入：第 N 页 → id=N，键盘用按钮/旋钮翻页。
PAGE_KINDS = [
    ("dashboard", "仪表盘", "硬件信息 + 时钟 + 日历 + 天气"),
    ("mimo", "大模型用量", "Token 用量与余额（小米 MiMo）"),
    ("forecast", "未来天气", "未来 5 天预报 + 温度趋势"),
    ("weather", "今日天气", "图标 + 温度 + 天气文字"),
    ("clock", "时钟", "时:分 大字"),
    ("calendar", "日历", "日期 + 星期"),
    ("hw", "硬件信息", "CPU 占用/频率、内存占用/可用"),
    ("text", "文本卡", "自定义多行文字"),
    ("progress", "进度条", "数值进度条"),
    ("image", "图片页", "自定义图片（等比居中）"),
]
PAGE_KIND_NAMES = {k: n for k, n, _d in PAGE_KINDS}
PAGE_KIND_DESC = {k: d for k, _n, d in PAGE_KINDS}
THUMB_W = 86          # 缩略图宽（128×296 等比）
DEFAULT_PAGES_INTERVAL = 600     # 第 2/3 屏自动刷新间隔（秒）


def _default_pages():
    """设备端三屏：仪表盘 / 大模型用量与余额 / 未来 5 天天气。"""
    return [
        {"id": "dashboard", "kind": "dashboard", "name": "仪表盘"},
        {"id": "mimo", "kind": "mimo", "name": "大模型用量"},
        {"id": "forecast", "kind": "forecast", "name": "未来天气"},
    ]


def _is_legacy_default(pages):
    """旧版本默认三页（仪表盘/今日天气/时钟）→ 需要升级为设备三屏。"""
    if len(pages) != 3:
        return False
    if {p.get("id") for p in pages} != {"dashboard", "weather", "clock"}:
        return False
    return not any(p.get("text") or p.get("path") or p.get("value") is not None
                   for p in pages)


def _fmt_int(v):
    try:
        return "{:,}".format(int(v))
    except (TypeError, ValueError):
        return str(v)


def _fmt_money(v):
    """余额：2 位小数。"""
    try:
        return "{:,.2f}".format(float(v))
    except (TypeError, ValueError):
        return str(v)


def _fmt_amt(v):
    """消费金额：consumed_amount 官方 6 位小数，显示取 4 位。"""
    try:
        return "{:,.4f}".format(float(v))
    except (TypeError, ValueError):
        return str(v)


class DashboardPage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=app.COLOR_BG)
        self.app = app

        self.assets = DB.Assets()
        self.cities = W.CityList()
        self.cache = W.WeatherCache(min_interval=60.0)
        self.fcache = W.ForecastCache(min_interval=1800.0)   # 第 3 屏：未来天气

        # 第 2 屏数据（MiMo 查询结果，主线程写 / worker 线程读）
        self._mimo_data = None
        self._mimo_at = 0.0
        self._mimo_days = 7          # 主线程快照，worker 线程不得读 Combobox
        self._cn_cal = True          # 供 worker 线程渲染用（不碰 Tk 变量）

        # 任务队列（与 Dynamic 页同构：串行执行 HID，队列回主线程）
        self._q = queue.Queue()            # worker → 主线程
        self._jobs = collections.deque()   # 待执行任务
        self._busy = False
        self._polling = False
        self._pushing = False
        self._sched_running = False
        self._sched_thread = None
        self._sched_stop = threading.Event()
        self._auto_pending = False   # 打开软件即刷新：等待设备连接中
        self._user_stopped = False   # 用户手动停过 → 不再自动重启
        self._fail_count = 0
        self._push_counts = {}

        # 旋钮翻页（电脑侧代翻）：设备端只有一张图，由本软件按旋钮方向推页
        self._flip = None             # core.knob_flip.KnobFlipper
        self._flip_enabled = False
        self._flip_pending = None     # 推送中收到的翻页目标（只保留最后一次）
        self._shown = 0               # 设备当前显示的页（列表序号）

        # 换页推送前自动清屏（4 次黑白交替全刷）——主线程快照，worker 只读
        self._clean_before = self._clean_cfg()

        self._preview_img = None
        self._canvas_img = None
        self._sysinfo = None
        self._sysinfo_at = 0.0
        self._stop_preview = threading.Event()
        self._preview_thread = None

        self._build()
        self._load_config_to_ui()
        self._refresh_preview()
        self._ensure_poll()

    # ================================================================== UI
    def _build(self):
        app = self.app

        # ---------- 页头（两页共用；右侧翻页控件） ----------
        head = tk.Frame(self, bg=app.COLOR_BG)
        head.pack(fill="x", padx=24, pady=(20, 6))

        hleft = tk.Frame(head, bg=app.COLOR_BG)
        hleft.pack(side="left", fill="x", expand=True)
        self.head_title = tk.Label(hleft, text="墨水屏仪表盘",
                                   bg=app.COLOR_BG, fg=WUI.C_NAVY,
                                   font=("Microsoft YaHei UI", 17, "bold"))
        self.head_title.pack(anchor="w")
        self.head_sub = tk.Label(hleft, text=SUB_TITLE_1,
                                 bg=app.COLOR_BG, fg=app.COLOR_SUB,
                                 font=("Microsoft YaHei UI", 9))
        self.head_sub.pack(anchor="w", pady=(3, 0))

        pager = tk.Frame(head, bg=app.COLOR_BG)
        pager.pack(side="right")
        self.btn_prev = WUI.button(
            pager, text="‹", kind="secondary", padx=11, pady=4,
            command=lambda: self._show_page(self._page - 1))
        self.btn_prev.pack(side="left")
        self.page_label = WUI.Chip(pager, text="1 / 2")
        self.page_label.pack(side="left", padx=8)
        self.btn_next = WUI.button(
            pager, text="›", kind="secondary", padx=11, pady=4,
            command=lambda: self._show_page(self._page + 1))
        self.btn_next.pack(side="left")
        self.btn_prev.configure(state="disabled")

        # ---------- 两页容器 ----------
        self.page1 = tk.Frame(self, bg=app.COLOR_BG)
        self.page2 = tk.Frame(self, bg=app.COLOR_BG)
        self._page = 1

        # 第 1 页内容较长：包一层纵向滚动容器，避免窗口较矮时被裁切
        self._p1cv = tk.Canvas(self.page1, bg=app.COLOR_BG, highlightthickness=0,
                               bd=0)
        self._p1cv.pack(side="left", fill="both", expand=True)
        p1sb = ttk.Scrollbar(self.page1, orient="vertical",
                             command=self._p1cv.yview)
        p1sb.pack(side="right", fill="y")
        self._p1cv.configure(yscrollcommand=p1sb.set)
        self._p1body = tk.Frame(self._p1cv, bg=app.COLOR_BG)
        self._p1win = self._p1cv.create_window((0, 0), window=self._p1body,
                                               anchor="nw")
        self._p1body.bind(
            "<Configure>",
            lambda e: self._p1cv.configure(scrollregion=self._p1cv.bbox("all")))
        self._p1cv.bind(
            "<Configure>",
            lambda e: self._p1cv.itemconfigure(self._p1win, width=e.width))
        for _w in (self._p1cv, self._p1body):
            _w.bind("<MouseWheel>",
                    lambda e: self._p1cv.yview_scroll(
                        int(-1 * (e.delta / 120)), "units"))

        # 翻页列表 + 通知页
        self.chk_cn_cal = tk.BooleanVar(value=True)   # 缩略图渲染也要用
        self._cn_cal = True
        self.chk_cn_cal.trace_add(
            "write", lambda *a: setattr(self, "_cn_cal",
                                        bool(self.chk_cn_cal.get())))
        self._build_pages(self._p1body)

        # ================= 第 1 页：原有功能 =================
        # （布局与交互完全不变，仅父容器由 self 换为 page1）
        top = tk.Frame(self._p1body, bg=app.COLOR_BG)
        top.pack(fill="x", padx=24, pady=(8, 0))

        # ---------- 天气配置 ----------
        c, body = WUI.card(top, "和风天气配置",
                           "免费额度有限，天气默认 30 分钟刷新一次",
                           bg=app.COLOR_CARD)
        c.pack(side="left", fill="both", expand=True, padx=(0, 12))

        grid = tk.Frame(body, bg=app.COLOR_CARD)
        grid.pack(fill="x")

        tk.Label(grid, text="API Key：", bg=app.COLOR_CARD,
                 font=WUI.FONT_BODY).grid(row=0, column=0, sticky="e",
                                          padx=(0, 4), pady=4)
        self.e_key = ttk.Entry(grid, width=38, show="*")
        self.e_key.grid(row=0, column=1, sticky="w", pady=4)
        self.btn_show_key = ttk.Button(grid, text="显示", width=6,
                                       command=self._toggle_key)
        self.btn_show_key.grid(row=0, column=2, sticky="w", padx=(6, 0))

        tk.Label(grid, text="城市：", bg=app.COLOR_CARD,
                 font=WUI.FONT_BODY).grid(row=1, column=0, sticky="e",
                                          padx=(0, 4), pady=4)
        self.e_city = ttk.Entry(grid, width=18)
        self.e_city.grid(row=1, column=1, sticky="w", pady=4)
        ttk.Button(grid, text="搜索城市…", width=11,
                   command=self.on_search_city).grid(row=1, column=2,
                                                     sticky="w", padx=(6, 0))

        tk.Label(grid, text="Location ID：", bg=app.COLOR_CARD,
                 font=WUI.FONT_BODY).grid(row=2, column=0, sticky="e",
                                          padx=(0, 4), pady=4)
        self.e_loc = ttk.Entry(grid, width=18)
        self.e_loc.grid(row=2, column=1, sticky="w", pady=4)
        ttk.Button(grid, text="测试获取天气", width=13,
                   command=self.on_test_weather).grid(row=2, column=2,
                                                      sticky="w", padx=(6, 0))

        row = tk.Frame(body, bg=app.COLOR_CARD)
        row.pack(fill="x", pady=(10, 0))
        for text, cmd in (("保存配置", self.on_save_config),
                          ("从原软件导入…", self.on_migrate),
                          ("立即获取天气", lambda: self.on_fetch_weather(True))):
            WUI.button(row, text=text, command=cmd, kind="secondary",
                       padx=10, pady=4, font=WUI.FONT_SMALL).pack(
                side="left", padx=(0, 6))
        self.cfg_status = WUI.label(row, "", font=WUI.FONT_SMALL)
        self.cfg_status.pack(side="left", padx=6)

        WUI.label(body,
                  "Key 与城市保存在软件目录的 settings.ini，仅本机使用、不会上传。\n"
                  "免费注册：https://dev.qweather.com/",
                  muted=True, font=WUI.FONT_SMALL).pack(anchor="w", pady=(8, 0))

        # 和风天气开发者许可协议要求：展示其数据的产品必须注明来源
        WUI.label(body,
                  "天气数据来源：和风天气（QWeather）  https://www.qweather.com\n"
                  "天气图标：和风天气图标 QWeather Icons · © QWeather · CC BY 4.0",
                  muted=True, font=WUI.FONT_SMALL).pack(anchor="w", pady=(6, 0))

        # ---------- 推送控制 ----------
        c, body = WUI.card(top, "推送控制", bg=app.COLOR_CARD)
        c.pack(side="left", fill="y")

        self.btn_push = WUI.button(body, text="推送一次（全部分区）",
                                   command=self.on_push_once, kind="primary",
                                   padx=12, pady=6)
        self.btn_push.pack(fill="x")

        self.btn_sched = WUI.button(body, text="启动自动刷新",
                                    command=self.on_toggle_scheduler,
                                    kind="dark", padx=12, pady=6)
        self.btn_sched.pack(fill="x", pady=(6, 0))

        WUI.button(body, text="清除残影（黑白交替全刷）",
                   command=self.on_clean_screen, kind="secondary",
                   padx=10, pady=5, font=WUI.FONT_SMALL).pack(
            fill="x", pady=(6, 0))

        self.push_status = WUI.label(body, "空闲", muted=True,
                                     font=WUI.FONT_SMALL)
        self.push_status.configure(wraplength=250, justify="left")
        self.push_status.pack(anchor="w", pady=(10, 0))

        self.stats_label = WUI.label(body, "", muted=True, font=WUI.FONT_SMALL)
        self.stats_label.configure(wraplength=250, justify="left")
        self.stats_label.pack(anchor="w", pady=(6, 0))

        # ---------- 分区与间隔 ----------
        c, body = WUI.card(self._p1body, "分区刷新设置",
                           "各区独立按自己的节奏局部刷新，互不干扰",
                           bg=app.COLOR_CARD)
        c.pack(fill="x", padx=24, pady=(12, 0))

        grid = tk.Frame(body, bg=app.COLOR_CARD)
        grid.pack(fill="x")
        self.region_enabled = {}
        self.region_partial = {}
        self.region_interval = {}

        for text, col in (("分区", 0), ("启用", 1), ("局部刷新", 2),
                          ("间隔(秒)", 3), ("说明", 4)):
            tk.Label(grid, text=text, bg=app.COLOR_CARD, fg=WUI.C_MUTED,
                     font=WUI.FONT_SMALL).grid(row=0, column=col, sticky="w",
                                               padx=(0, 14), pady=(0, 4))

        regions = [
            ("hw", "硬件信息 + 图标", "CPU 占用/频率、内存占用/可用"),
            ("clock", "时钟", "时:分，大字"),
            ("calendar", "日历", "日期 + 星期"),
            ("weather", "天气", "图标 + 温度 + 天气文字（需配置 Key）"),
        ]
        for i, (key, name, desc) in enumerate(regions):
            r = i + 1
            tk.Label(grid, text=name, bg=app.COLOR_CARD,
                     font=WUI.FONT_BODY).grid(row=r, column=0, sticky="w",
                                              pady=3)

            en = tk.BooleanVar(value=True)
            ttk.Checkbutton(grid, variable=en).grid(row=r, column=1,
                                                    sticky="w", pady=3)
            self.region_enabled[key] = en

            pa = tk.BooleanVar(value=DEFAULT_PARTIAL.get(key, True))
            ttk.Checkbutton(grid, variable=pa).grid(row=r, column=2,
                                                    sticky="w", pady=3)
            self.region_partial[key] = pa

            iv = ttk.Spinbox(grid, from_=1, to=86400, increment=1, width=9)
            iv.delete(0, "end")
            iv.insert(0, str(int(DEFAULT_INTERVALS[key])))
            iv.grid(row=r, column=3, sticky="w", pady=3)
            self.region_interval[key] = iv

            WUI.label(grid, desc, muted=True, font=WUI.FONT_SMALL).grid(
                row=r, column=4, sticky="w", padx=(14, 0))

        WUI.label(body,
                  "「局部刷新」不闪黑但会累积残影，建议天气区保持全刷"
                  "（每 30 分钟一次即顺带清屏）。\n"
                  "硬件信息区间隔过短会加速墨水屏老化，2 秒已是原软件默认值。",
                  muted=True, font=WUI.FONT_SMALL).pack(anchor="w", pady=(8, 0))

        # ---------- 预览 ----------
        c, body = WUI.card(self._p1body, "整屏预览", "128 × 296（放大 2 倍显示）",
                           bg=app.COLOR_CARD)
        c.pack(fill="x", padx=24, pady=(12, 14))

        row = tk.Frame(body, bg=app.COLOR_CARD)
        row.pack(fill="x")
        WUI.button(row, text="刷新预览", command=self._refresh_preview,
                   kind="secondary", padx=10, pady=4,
                   font=WUI.FONT_SMALL).pack(side="left")
        ttk.Checkbutton(row, text="日历用中文星期", variable=self.chk_cn_cal,
                        command=self._refresh_preview).pack(
            side="left", padx=10)
        self.preview_status = WUI.label(row, "", muted=True,
                                        font=WUI.FONT_SMALL)
        self.preview_status.pack(side="left", padx=10)

        self.canvas = tk.Canvas(body, width=EK.SCREEN_W * 2 + 4,
                                height=EK.SCREEN_H * 2 + 4,
                                bg="#202020", highlightthickness=2,
                                highlightbackground="#8a8f98")
        self.canvas.pack(pady=(8, 0))

        if not self.assets.available:
            WUI.label(body, "⚠ 未找到素材目录：%s" % self.assets.dir,
                      font=WUI.FONT_SMALL).configure(fg=WUI.C_ERR)

        # ================= 第 2 页：MiMo 用量查询 =================
        self._build_page2()

        # 初始显示第 1 页
        self.page1.pack(fill="both", expand=True)

    # ================================================================== 翻页列表
    def _build_pages(self, parent):
        """翻页列表卡片 + 通知页卡片。"""
        app = self.app
        self._pages = self._read_pages()
        self._sel_page = 0 if self._pages else None
        self._thumbs = {}

        c, body = WUI.card(parent, bg=app.COLOR_CARD, pad=18)
        c.pack(fill="x", padx=24, pady=(8, 0))

        head = tk.Frame(body, bg=app.COLOR_CARD)
        head.pack(fill="x")
        self.pages_title = tk.Label(head, text="", bg=app.COLOR_CARD,
                                    fg=WUI.C_TEXT,
                                    font=("Microsoft YaHei UI", 13, "bold"))
        self.pages_title.pack(side="left")
        self.btn_save_pages = WUI.button(
            head, text="保存顺序与图片", kind="primary", command=self.on_save_pages,
            padx=14, pady=6, font=("Microsoft YaHei UI", 9))
        self.btn_save_pages.pack(side="right")

        self.pages_hint = tk.Label(
            body,
            text="第 1 屏 = 仪表盘，第 2 屏 = 大模型用量与余额，第 3 屏 = 未来 5 天天气。"
                 "固件没有页缓存，设备端同一时刻只有一张图（EinkImage.id 只被回显），"
                 "所以翻页由本软件代劳：开启下方「旋钮翻页」后，转一格换一屏。"
                 "每次整屏推送前会自动清屏 %d 次（黑白交替全刷）以消除上一屏残影，"
                 "因此换页约需 8~12 秒。缩略图由本软件本地渲染。" % CLEAN_ROUNDS,
            bg=app.COLOR_CARD, fg=WUI.C_MUTED, font=WUI.FONT_SMALL,
            anchor="w", justify="left", wraplength=1000)
        self.pages_hint.pack(fill="x", pady=(4, 10))

        # 缩略图行：左箭头 + 缩略图 + 右箭头
        crow = tk.Frame(body, bg=app.COLOR_CARD)
        crow.pack(fill="x")
        self.btn_page_prev = WUI.button(
            crow, text="‹", kind="ghost", padx=9, pady=4,
            font=("Microsoft YaHei UI", 12, "bold"),
            command=lambda: self.on_step_page(-1))
        self.btn_page_prev.pack(side="left", padx=(0, 6))
        self.btn_page_next = WUI.button(
            crow, text="›", kind="ghost", padx=9, pady=4,
            font=("Microsoft YaHei UI", 12, "bold"),
            command=lambda: self.on_step_page(1))
        self.btn_page_next.pack(side="right", padx=(6, 0))

        self.thumb_row = tk.Frame(crow, bg=app.COLOR_CARD)
        self.thumb_row.pack(side="left", fill="x", expand=True)

        ttk.Separator(body, orient="horizontal").pack(fill="x", pady=(14, 10))

        tools = tk.Frame(body, bg=app.COLOR_CARD)
        tools.pack(fill="x")
        self.sel_page_name = tk.Label(tools, text="", bg=app.COLOR_CARD,
                                      fg=WUI.C_TEXT,
                                      font=("Microsoft YaHei UI", 10, "bold"))
        self.sel_page_name.pack(side="left")

        trow = tk.Frame(tools, bg=app.COLOR_CARD)
        trow.pack(side="right")
        self.btn_push_all = WUI.button(
            trow, text="刷新当前屏", kind="primary", command=self.on_refresh_shown,
            padx=12, pady=5, font=("Microsoft YaHei UI", 9))
        self.btn_push_all.pack(side="left", padx=(0, 6))
        self.btn_push_page = WUI.button(
            trow, text="推送此页", kind="secondary", command=self.on_push_page,
            padx=12, pady=5, font=("Microsoft YaHei UI", 9))
        self.btn_push_page.pack(side="left", padx=(0, 6))
        self.btn_zoom = WUI.button(
            trow, text="放大预览", kind="secondary", command=self.on_zoom_page,
            padx=12, pady=5, font=("Microsoft YaHei UI", 9))
        self.btn_zoom.pack(side="left", padx=(0, 6))
        self.btn_left = WUI.button(
            trow, text="左移", kind="secondary",
            command=lambda: self.on_move_page(-1), padx=12, pady=5,
            font=("Microsoft YaHei UI", 9))
        self.btn_left.pack(side="left", padx=(0, 6))
        self.btn_right = WUI.button(
            trow, text="右移", kind="secondary",
            command=lambda: self.on_move_page(1), padx=12, pady=5,
            font=("Microsoft YaHei UI", 9))
        self.btn_right.pack(side="left", padx=(0, 6))
        self.btn_del = WUI.button(
            trow, text="删除", kind="secondary", command=self.on_delete_page,
            padx=12, pady=5, font=("Microsoft YaHei UI", 9))
        self.btn_del.pack(side="left")

        # 第 2/3 屏数据与自动刷新间隔
        drow = tk.Frame(body, bg=app.COLOR_CARD)
        drow.pack(fill="x", pady=(10, 0))
        self.btn_fetch_forecast = WUI.button(
            drow, text="获取未来天气", kind="secondary",
            command=lambda: self.on_fetch_forecast(True),
            padx=12, pady=4, font=WUI.FONT_SMALL)
        self.btn_fetch_forecast.pack(side="left")
        tk.Label(drow, text="第 2/3 屏自动刷新间隔(秒)：", bg=app.COLOR_CARD,
                 fg=WUI.C_MUTED, font=WUI.FONT_SMALL).pack(side="left",
                                                           padx=(14, 4))
        self.pages_iv = ttk.Spinbox(drow, from_=60, to=86400, increment=60,
                                    width=8)
        self.pages_iv.delete(0, "end")
        self.pages_iv.insert(0, str(int(self._pages_interval_cfg())))
        self.pages_iv.pack(side="left")

        self.clean_before_var = tk.BooleanVar(value=bool(self._clean_before))
        ttk.Checkbutton(drow, text="换页前自动清屏 %d 次" % CLEAN_ROUNDS,
                        variable=self.clean_before_var,
                        command=self.on_clean_before_toggle).pack(side="left",
                                                                  padx=(16, 0))

        self.pages_status = WUI.label(body, "", muted=True, font=WUI.FONT_SMALL)
        self.pages_status.pack(anchor="w", pady=(8, 0))

        # ---------- 旋钮翻页（电脑侧代翻） ----------
        c, body = WUI.card(parent, bg=app.COLOR_CARD, pad=18)
        c.pack(fill="x", padx=24, pady=(12, 0))

        frow = tk.Frame(body, bg=app.COLOR_CARD)
        frow.pack(fill="x")
        fcol = tk.Frame(frow, bg=app.COLOR_CARD)
        fcol.pack(side="left", fill="x", expand=True)
        tk.Label(fcol, text="旋钮翻页（电脑侧代翻）", bg=app.COLOR_CARD,
                 fg=WUI.C_TEXT,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        tk.Label(fcol,
                 text="固件里旋钮和模块按键都接不到墨水屏，设备端也不存页。"
                      "开启后软件把旋钮切到静默模式（不再向电脑发音量/滚轮等按键，"
                      "手感不变），自己读电机角度判断方向，转一格换一屏。"
                      "关闭后自动还原旋钮原有功能。",
                 bg=app.COLOR_CARD, fg=WUI.C_MUTED, font=WUI.FONT_SMALL,
                 anchor="w", justify="left", wraplength=900).pack(
            anchor="w", pady=(4, 0))
        self.flip_switch = WUI.Switch(frow, value=False,
                                      command=self.on_flip_toggle)
        self.flip_switch.pack(side="right", padx=(12, 0))

        opt = tk.Frame(body, bg=app.COLOR_CARD)
        opt.pack(fill="x", pady=(10, 0))
        tk.Label(opt, text="每格角度(度)：", bg=app.COLOR_CARD, fg=WUI.C_MUTED,
                 font=WUI.FONT_SMALL).pack(side="left")
        self.flip_step = ttk.Spinbox(opt, from_=5, to=360, increment=5, width=6)
        self.flip_step.delete(0, "end")
        self.flip_step.insert(0, "%g" % self._flip_cfg()[0])
        self.flip_step.pack(side="left")
        self.flip_invert = tk.BooleanVar(value=self._flip_cfg()[1])
        ttk.Checkbutton(opt, text="反转方向（顺时针改为上一页）",
                        variable=self.flip_invert,
                        command=self.on_flip_config).pack(side="left",
                                                          padx=(14, 0))
        WUI.button(opt, text="翻到下一页", kind="secondary",
                   command=lambda: self._flip_request(1),
                   padx=12, pady=4, font=WUI.FONT_SMALL).pack(side="right")
        WUI.button(opt, text="上一页", kind="secondary",
                   command=lambda: self._flip_request(-1),
                   padx=12, pady=4, font=WUI.FONT_SMALL).pack(side="right",
                                                             padx=(0, 6))

        self.flip_status = WUI.label(body, "未启用", muted=True,
                                     font=WUI.FONT_SMALL)
        self.flip_status.configure(wraplength=900, justify="left")
        self.flip_status.pack(anchor="w", pady=(8, 0))

        # ---------- 通知页 ----------
        c, body = WUI.card(parent, bg=app.COLOR_CARD, pad=18)
        c.pack(fill="x", padx=24, pady=(12, 0))

        nrow = tk.Frame(body, bg=app.COLOR_CARD)
        nrow.pack(fill="x")
        self.notice_thumb = tk.Label(nrow, bg=app.COLOR_CARD)
        self.notice_thumb.pack(side="left", padx=(0, 14))
        ncol = tk.Frame(nrow, bg=app.COLOR_CARD)
        ncol.pack(side="left", fill="x", expand=True)
        tk.Label(ncol, text="通知页", bg=app.COLOR_CARD, fg=WUI.C_TEXT,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        tk.Label(ncol,
                 text="应用出现角标时自动显示。全部清零后，回到通知前看的那一页。"
                      "\n需使用新版 Dynamic B 扩展固件；本软件暂不支持写入该开关，"
                      "请在官方助手内开启。",
                 bg=app.COLOR_CARD, fg=WUI.C_MUTED, font=WUI.FONT_SMALL,
                 anchor="w", justify="left").pack(anchor="w", pady=(4, 0))
        self.notice_switch = WUI.Switch(nrow, value=False,
                                        command=self.on_notice_toggle)
        self.notice_switch.pack(side="right", padx=(12, 0))

        # 缩略图要读 psutil，放到空闲后渲染，避免拖慢页面构建
        self.pages_title.configure(text="翻页列表 · %d 页" % len(self._pages))
        self.after(80, self._render_pages)

    # ---------- 页面数据 ----------
    def _read_pages(self):
        cfg = configparser.ConfigParser()
        try:
            cfg.read(writable("settings.ini"), encoding="utf-8")
            raw = cfg.get("eink", "pages", fallback="")
        except Exception:
            raw = ""
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, list) and data:
                    out = []
                    for p in data:
                        if not isinstance(p, dict):
                            continue
                        kind = p.get("kind")
                        if kind not in PAGE_KIND_NAMES:
                            continue
                        out.append({
                            "id": str(p.get("id") or kind),
                            "kind": kind,
                            "name": str(p.get("name") or PAGE_KIND_NAMES[kind]),
                            "text": str(p.get("text") or ""),
                            "value": p.get("value"),
                            "total": p.get("total"),
                            "path": str(p.get("path") or ""),
                        })
                    if out:
                        if _is_legacy_default(out):
                            return _default_pages()   # 旧版三页 → 升级为设备三屏
                        return out
            except Exception:
                pass
        return _default_pages()

    def _write_pages(self):
        cfg = configparser.ConfigParser()
        path = writable("settings.ini")
        try:
            cfg.read(path, encoding="utf-8")
        except Exception:
            pass
        if not cfg.has_section("eink"):
            cfg.add_section("eink")
        cfg.set("eink", "pages", json.dumps(self._pages, ensure_ascii=False))
        cfg.set("eink", "pages_interval", str(int(self._pages_interval())))
        with open(path, "w", encoding="utf-8") as f:
            cfg.write(f)

    def _pages_interval_cfg(self):
        """从 settings.ini 读第 2/3 屏自动刷新间隔（非法则用默认值）。"""
        cfg = configparser.ConfigParser()
        try:
            cfg.read(writable("settings.ini"), encoding="utf-8")
            v = float(cfg.get("eink", "pages_interval",
                              fallback=DEFAULT_PAGES_INTERVAL))
        except Exception:
            v = DEFAULT_PAGES_INTERVAL
        return max(60.0, min(86400.0, v))

    def _pages_interval(self):
        """读输入框（主线程），非法回退配置值。"""
        try:
            v = float(str(self.pages_iv.get()).strip())
        except (ValueError, AttributeError, tk.TclError):
            return self._pages_interval_cfg()
        return max(60.0, min(86400.0, v))

    # ---------- 渲染 ----------
    def _render_page_image(self, page):
        """把一个页面渲染成 128×296 的 PIL 图（推送/缩略图共用）。

        ⚠ 本方法会在 worker 线程调用：只读普通属性，**不得访问 Tk 变量**
          （中文星期开关用主线程 trace 同步的 self._cn_cal）。
        """
        kind = page.get("kind")
        t = time.localtime()
        try:
            if kind == "dashboard":
                return DB.render_full_dashboard(
                    self.assets, weather_info=self.cache.data,
                    hw_info=self._live_hw(), t=t,
                    chinese_calendar=self._cn_cal)
            if kind == "mimo":
                if not self._mimo_data:
                    return self._placeholder("尚未查询\n大模型用量")
                return EP.render_mimo_page(
                    self._mimo_data, self.assets,
                    updated=time.strftime("%H:%M",
                                          time.localtime(self._mimo_at)))
            if kind == "forecast":
                if not self.fcache.data:
                    return self._placeholder("尚未获取\n未来天气")
                return EP.render_forecast_page(
                    self.fcache.data, self.assets,
                    updated=time.strftime(
                        "%H:%M", time.localtime(self.fcache.fetched_at)))
            if kind in ("weather", "clock", "calendar", "hw"):
                canvas = DB.new_canvas(EK.SCREEN_W, EK.SCREEN_H)
                if kind == "weather":
                    if self.cache.data is None:
                        return self._placeholder("尚无天气数据")
                    r = DB.REGION_WEATHER
                    img = DB.render_weather(self.assets, self.cache.data)
                elif kind == "clock":
                    r = DB.REGION_CLOCK
                    img = DB.render_clock(self.assets)
                elif kind == "calendar":
                    r = DB.REGION_CALENDAR
                    img = DB.render_calendar(self.assets, t=t,
                                             chinese=self._cn_cal)
                else:
                    hw = self._live_hw()
                    if hw is None:
                        return self._placeholder("读取硬件信息失败")
                    r = DB.REGION_HW_ICONS
                    canvas.paste(DB.render_hw_icons(self.assets), (0, r["y"]))
                    ri = DB.REGION_HW_INFO
                    canvas.paste(DB.render_hw_info(self.assets, **hw),
                                 (ri["x"], ri["y"]))
                    return canvas
                canvas.paste(img.convert("1"), (r["x"], r["y"]))
                return canvas
            if kind == "text":
                lines = page.get("text") or "文本卡\n在此输入内容"
                return EK.make_text_card(lines).convert("1")
            if kind == "progress":
                v = page.get("value")
                total = page.get("total") or 100
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    v = 0.0
                try:
                    total = float(total)
                except (TypeError, ValueError):
                    total = 100.0
                return EK.make_progress(v, total,
                                        label=page.get("name")).convert("1")
            if kind == "image":
                path = page.get("path") or ""
                if not path or not os.path.exists(path):
                    return self._placeholder("图片不存在")
                img = Image.open(path).convert("L")
                scale = min(EK.SCREEN_W / img.width, EK.SCREEN_H / img.height)
                w = max(1, int(img.width * scale))
                h = max(1, int(img.height * scale))
                img = img.resize((w, h), Image.LANCZOS)
                canvas = Image.new("L", (EK.SCREEN_W, EK.SCREEN_H), 255)
                canvas.paste(img, ((EK.SCREEN_W - w) // 2,
                                   (EK.SCREEN_H - h) // 2))
                return canvas.convert("1")
        except Exception as e:  # noqa: BLE001 — 单页渲染失败不应影响列表
            return self._placeholder("渲染失败：%s" % e)
        return self._placeholder("未知页面类型")

    def _live_hw(self):
        """缩略图/推送用：读取真实硬件信息（2 秒内复用，失败回退零值）。"""
        now = time.time()
        if getattr(self, "_hw_cache", None) and now - self._hw_at < 2.0:
            return self._hw_cache
        try:
            hw = DB.read_system_info()
        except Exception:
            hw = {"cpu_percent": 0.0, "cpu_freq_ghz": 0.0,
                  "mem_used_percent": 0.0, "mem_avail_gb": 0.0}
        self._hw_cache, self._hw_at = hw, now
        return hw

    def _placeholder(self, text):
        from PIL import ImageDraw
        img = Image.new("1", (EK.SCREEN_W, EK.SCREEN_H), 0xFF)
        d = ImageDraw.Draw(img)
        try:
            font = EK.get_font(16, bold=True)
        except Exception:
            font = None
        lines = str(text).split("\n")
        y = EK.SCREEN_H // 2 - len(lines) * 12
        for line in lines:
            d.text((8, y), line, fill=0x00, font=font)
            y += 24
        return img

    def _thumb_of(self, page):
        img = self._render_page_image(page).convert("L")
        h = int(round(THUMB_W * EK.SCREEN_H / EK.SCREEN_W))
        return ImageTk.PhotoImage(img.resize((THUMB_W, h), Image.LANCZOS))

    def _render_pages(self):
        for child in self.thumb_row.winfo_children():
            child.destroy()
        self._thumbs.clear()
        n = len(self._pages)
        self.pages_title.configure(text="翻页列表 · %d 页" % n)

        for i, page in enumerate(self._pages):
            sel = (i == self._sel_page)
            card = tk.Frame(self.thumb_row, bg=theme.MINT_TINT if sel
                            else theme.PAPER,
                            highlightthickness=2 if sel else 1,
                            highlightbackground=theme.MINT if sel
                            else theme.LINE,
                            cursor="hand2")
            card.pack(side="left", padx=(0, 10))
            inner = tk.Frame(card, bg=card.cget("bg"))
            inner.pack(padx=12, pady=12)

            frame = tk.Frame(inner, bg="#ffffff", highlightthickness=1,
                             highlightbackground="#b8c8c3")
            frame.pack()
            try:
                photo = self._thumb_of(page)
                self._thumbs[page["id"]] = photo
                tk.Label(frame, image=photo, bg="#ffffff", bd=0).pack()
            except Exception:
                tk.Label(frame, text="尚无预览", bg="#ffffff", fg=WUI.C_MUTED,
                         font=WUI.FONT_SMALL, width=10, height=8).pack()

            tk.Label(inner, text=page.get("name", ""), bg=card.cget("bg"),
                     fg=WUI.C_TEXT,
                     font=("Microsoft YaHei UI", 10, "bold")).pack(pady=(8, 0))
            tk.Label(inner, text="第 %d 页 · 内置" % (i + 1),
                     bg=card.cget("bg"), fg=WUI.C_MUTED,
                     font=WUI.FONT_SMALL).pack(pady=(2, 0))
            for w in (card, inner):
                w.bind("<Button-1>", lambda e, idx=i: self.on_select_page(idx))

        # 虚线添加位
        add = tk.Canvas(self.thumb_row, bg=theme.PAPER, highlightthickness=0,
                        bd=0, width=THUMB_W + 24, height=250, cursor="hand2")
        add.pack(side="left")
        add.create_rectangle(2, 2, THUMB_W + 22, 248, outline=theme.LINE,
                             width=2, dash=(5, 4))
        add.create_text((THUMB_W + 24) / 2, 125, text="+", fill=WUI.C_MUTED,
                        font=("Microsoft YaHei UI", 22))
        add.bind("<Button-1>", lambda e: self.on_add_page())

        self._refresh_page_tools()

    def _refresh_page_tools(self):
        n = len(self._pages)
        i = self._sel_page
        if i is None or not (0 <= i < n):
            self.sel_page_name.configure(text="未选中页面")
            for b in (self.btn_push_page, self.btn_push_all, self.btn_zoom,
                      self.btn_left, self.btn_right, self.btn_del,
                      self.btn_page_prev, self.btn_page_next):
                b.configure(state="disabled")
            return
        page = self._pages[i]
        self.sel_page_name.configure(
            text="%s · 第 %d 页（%s）"
                 % (page.get("name", ""), i + 1,
                    PAGE_KIND_DESC.get(page.get("kind"), "")))
        self.btn_push_page.configure(state="normal")
        self.btn_push_all.configure(state="normal")
        self.btn_zoom.configure(state="normal")
        self.btn_left.configure(state="normal" if i > 0 else "disabled")
        self.btn_right.configure(state="normal" if i < n - 1 else "disabled")
        self.btn_del.configure(state="normal" if n > 1 else "disabled")
        self.btn_page_prev.configure(state="normal" if i > 0 else "disabled")
        self.btn_page_next.configure(
            state="normal" if i < n - 1 else "disabled")

    # ---------- 交互 ----------
    def on_select_page(self, idx):
        self._sel_page = idx
        self._render_pages()

    def on_step_page(self, delta):
        """轮播箭头：选中上一页/下一页。"""
        i = self._sel_page
        if i is None:
            return
        j = i + delta
        if 0 <= j < len(self._pages):
            self.on_select_page(j)

    def on_move_page(self, delta):
        i = self._sel_page
        j = i + delta
        if i is None or not (0 <= j < len(self._pages)):
            return
        self._pages[i], self._pages[j] = self._pages[j], self._pages[i]
        self._sel_page = j
        self._render_pages()
        self.pages_status.configure(text="顺序已调整，点「保存顺序与图片」生效。",
                                    fg=WUI.C_WARN)

    def on_delete_page(self):
        i = self._sel_page
        if i is None or len(self._pages) <= 1:
            return
        page = self._pages.pop(i)
        self._sel_page = min(i, len(self._pages) - 1)
        self._render_pages()
        self.pages_status.configure(text="已删除「%s」，记得保存。"
                                    % page.get("name", ""), fg=WUI.C_WARN)

    def on_add_page(self):
        dlg = tk.Toplevel(self)
        dlg.title("添加页面")
        dlg.configure(bg=WUI.C_BG)
        dlg.transient(self)
        dlg.grab_set()
        tk.Label(dlg, text="选择页面类型", bg=WUI.C_BG, fg=WUI.C_TEXT,
                 font=("Microsoft YaHei UI", 11, "bold")).pack(
            anchor="w", padx=18, pady=(16, 8))
        kind = tk.StringVar(value=PAGE_KINDS[0][0])

        def pick(k):
            kind.set(k)
            for kb, v in btns.items():
                kb.configure(bg=theme.MINT_SOFT if v == k else theme.PAPER,
                             fg=theme.MINT_SOFT_FG if v == k else WUI.C_TEXT,
                             highlightbackground=theme.MINT if v == k
                             else "#b1c1bf")

        btns = {}
        for k, name, desc in PAGE_KINDS:
            b = tk.Label(dlg, text="%s — %s" % (name, desc), bg=theme.PAPER,
                         fg=WUI.C_TEXT, font=WUI.FONT_SMALL, anchor="w",
                         padx=10, pady=7, cursor="hand2", highlightthickness=1,
                         highlightbackground="#b1c1bf")
            b.pack(fill="x", padx=18, pady=3)
            b.bind("<Button-1>", lambda e, kk=k: pick(kk))
            btns[b] = k
        pick(PAGE_KINDS[0][0])

        tk.Label(dlg, text="页面名称", bg=WUI.C_BG, fg=WUI.C_MUTED,
                 font=WUI.FONT_SMALL).pack(anchor="w", padx=18, pady=(10, 2))
        name_ent = ttk.Entry(dlg)
        name_ent.pack(fill="x", padx=18)

        tk.Label(dlg, text="文本内容 / 进度值 / 图片路径（按类型选填）",
                 bg=WUI.C_BG, fg=WUI.C_MUTED,
                 font=WUI.FONT_SMALL).pack(anchor="w", padx=18, pady=(10, 2))
        extra = ttk.Entry(dlg)
        extra.pack(fill="x", padx=18)

        row = tk.Frame(dlg, bg=WUI.C_BG)
        row.pack(fill="x", padx=18, pady=14)

        def ok():
            k = kind.get()
            page = {"id": "%s-%d" % (k, int(time.time() * 1000) % 100000),
                    "kind": k,
                    "name": (name_ent.get().strip() or PAGE_KIND_NAMES[k])}
            val = extra.get().strip()
            if k == "text":
                page["text"] = val or "文本卡"
            elif k == "progress":
                try:
                    page["value"] = float(val or 0)
                except ValueError:
                    page["value"] = 0
                page["total"] = 100
            elif k == "image":
                page["path"] = val
            dlg.destroy()
            self._pages.append(page)
            self._sel_page = len(self._pages) - 1
            self._render_pages()
            self.pages_status.configure(text="已添加「%s」，记得保存。"
                                        % page["name"], fg=WUI.C_OK)

        def browse():
            path = filedialog.askopenfilename(
                title="选择图片",
                filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp *.gif"),
                           ("所有文件", "*.*")])
            if path:
                extra.delete(0, "end")
                extra.insert(0, path)

        WUI.button(row, text="浏览图片…", kind="secondary", command=browse,
                   padx=10, pady=5, font=WUI.FONT_SMALL).pack(side="left")
        WUI.button(row, text="取消", kind="secondary", command=dlg.destroy,
                   padx=12, pady=5).pack(side="right")
        WUI.button(row, text="加入翻页列表", kind="primary", command=ok,
                   padx=14, pady=5).pack(side="right", padx=(0, 8))

    def on_save_pages(self):
        try:
            self._write_pages()
        except Exception as e:  # noqa: BLE001
            WUI.error(self, "保存失败：%s" % e)
            return
        self.pages_status.configure(
            text="✓ 已保存 %d 页的顺序与图片设置（第 2/3 屏刷新间隔 %d 秒）。"
                 % (len(self._pages), int(self._pages_interval())),
            fg=WUI.C_OK)
        self.app.log("墨水屏翻页列表已保存（%d 页）" % len(self._pages))

    # ---------- 第 2/3 屏数据 ----------
    def on_fetch_forecast(self, force=False, silent=False):
        """获取未来 5 天天气（第 3 屏数据）。"""
        if not self._weather_ready():
            if not silent:
                WUI.warn(self, "请先在上方填好和风天气 API Key 与城市并保存。")
            return

        def job():
            return self.fcache.get(force=force)

        def done(res):
            data, cached = res
            self.pages_status.configure(
                text="✓ 未来天气已%s（%s，%d 天）"
                     % ("刷新" if not cached else "命中缓存",
                        data.get("city") or "—", len(data.get("days") or [])),
                fg=WUI.C_OK)
            self.app.log("未来天气已获取：%s %d 天（%s）"
                         % (data.get("city"), len(data.get("days") or []),
                            data.get("source")))
            self._render_pages()

        def on_err(err):
            self.fcache.note_error(err)
            self.pages_status.configure(text="✗ 未来天气获取失败：%s" % err,
                                        fg=WUI.C_ERR)
            self.app.log("未来天气获取失败：%s" % err)

        self.pages_status.configure(text="正在获取未来天气…", fg=WUI.C_MUTED)
        self._submit(job, done, "正在获取未来天气…", on_err=on_err)

    def _ensure_page_data(self, page):
        """worker 线程：推送前补齐页面所需数据（失败不抛，页面显示占位）。"""
        kind = page.get("kind")
        try:
            if kind == "forecast" and not self.fcache.fresh():
                self.fcache.get()
            elif kind == "mimo":
                if (self._mimo_data is None
                        or time.time() - self._mimo_at > 900):
                    key = MO.read_config()["key"]
                    if key:
                        self._mimo_data = MO.query(key=key,
                                                   days=self._mimo_days)
                        self._mimo_at = time.time()
            elif kind == "weather" and self.cache.data is None:
                self.cache.get()
        except Exception as e:  # noqa: BLE001 — 数据缺失只影响该屏内容
            self.app.log("页面数据获取失败（%s）：%s" % (kind, e))

    # ---------- 按页号推送 ----------
    @staticmethod
    def _page_id(index):
        """列表序号 → 设备页号（EinkImage.id，从 1 开始）。"""
        return int(index) + 1

    def _push_pages_job(self, indexes):
        """构造「渲染 + 按页号整屏推送」任务（worker 线程执行）。

        每推一页之前先自动清屏 CLEAN_ROUNDS 次（黑白交替全刷），
        清除上一屏残留鬼影；由主线程快照 self._clean_before 决定是否执行。
        """
        items = [(i, dict(self._pages[i])) for i in indexes
                 if 0 <= i < len(self._pages)]
        clean = bool(self._clean_before)

        def job():
            client = get_client()
            pushed, errors = [], []
            for i, page in items:
                name = page.get("name", "第 %d 页" % (i + 1))
                try:
                    self._ensure_page_data(page)
                    img = self._render_page_image(page)
                    bits, bw, bh = DB.pack_bits(img)
                    if clean:
                        self._clean_job(client)
                    client.set_eink_image(bits, img_id=self._page_id(i),
                                          x=0, y=0, width=bw, height=bh,
                                          partial=False, timeout=25.0)
                    pushed.append(name)
                except Exception as e:  # noqa: BLE001 — 单页失败不中断其余页
                    errors.append("%s: %s" % (name, e))
            return {"pushed": pushed, "errors": errors,
                    "total": len(items), "cleaned": clean}

        return job

    @staticmethod
    def _clean_job(client):
        """推送前清屏：CLEAN_ROUNDS 次黑白交替全刷（worker 线程执行）。"""
        n = 0
        for img, partial in EK.clean_frames():
            if n >= CLEAN_ROUNDS:
                break
            bits, _w, _h = EK.pack_monochrome(img)
            client.set_eink_image(bits, partial=partial, timeout=25.0)
            n += 1
            time.sleep(0.15)
        return n

    def _push_pages_done(self, v, label="推送"):
        self._pushing = False
        self._after_push()
        for b in (self.btn_push_page, self.btn_push_all):
            try:
                b.configure(state="normal")
            except tk.TclError:
                pass
        for n in v["pushed"]:
            self._push_counts[n] = self._push_counts.get(n, 0) + 1
        msg = "✓ 已%s %d/%d 页：%s" % (label, len(v["pushed"]), v["total"],
                                     "、".join(v["pushed"]) or "无")
        if v.get("cleaned"):
            msg += "（推送前已清屏 %d 次）" % CLEAN_ROUNDS
        if v["errors"]:
            msg += "\n✗ 失败：%s" % "; ".join(v["errors"])
        self.pages_status.configure(
            text=msg, fg=WUI.C_ERR if v["errors"] else WUI.C_OK)
        self.app.log("墨水屏%s：%s%s"
                     % (label, "、".join(v["pushed"]) or "无",
                        ("；错误 " + "; ".join(v["errors"]))
                        if v["errors"] else ""))
        self._render_pages()

    def _push_pages_err(self, err):
        self._pushing = False
        self._after_push()
        for b in (self.btn_push_page, self.btn_push_all):
            try:
                b.configure(state="normal")
            except tk.TclError:
                pass
        self.pages_status.configure(text="✗ 推送失败：%s" % err,
                                    fg=WUI.C_ERR)
        self.app.log("墨水屏页面推送失败：%s" % err)

    # ---------- 旋钮翻页（电脑侧代翻） ----------
    def _clean_cfg(self):
        """读 settings.ini：换页推送前是否自动清屏（默认开）。"""
        cfg = configparser.ConfigParser()
        try:
            cfg.read(writable("settings.ini"), encoding="utf-8")
            v = cfg.get("eink", "clean_before_push", fallback="1")
        except Exception:
            v = "1"
        return v not in ("0", "false", "False", "no")

    def _save_clean_cfg(self):
        cfg = configparser.ConfigParser()
        path = writable("settings.ini")
        try:
            cfg.read(path, encoding="utf-8")
        except Exception:
            pass
        if not cfg.has_section("eink"):
            cfg.add_section("eink")
        cfg.set("eink", "clean_before_push",
                "1" if self._clean_before else "0")
        try:
            with open(path, "w", encoding="utf-8") as f:
                cfg.write(f)
        except Exception:
            pass

    def on_clean_before_toggle(self):
        """「换页前自动清屏」开关（主线程）。"""
        try:
            self._clean_before = bool(self.clean_before_var.get())
        except tk.TclError:
            return
        self._save_clean_cfg()
        self.app.log("换页前自动清屏：%s"
                     % ("开启（每次推送前清屏 %d 次）" % CLEAN_ROUNDS
                        if self._clean_before else "关闭"))

    def _flip_cfg(self):
        """读 settings.ini 里的旋钮翻页配置：(每格角度, 是否反转)。"""
        cfg = configparser.ConfigParser()
        try:
            cfg.read(writable("settings.ini"), encoding="utf-8")
            step = float(cfg.get("eink", "flip_step", fallback="30"))
            inv = cfg.get("eink", "flip_invert", fallback="0") in ("1", "true",
                                                                   "True")
        except Exception:
            step, inv = 30.0, False
        return max(5.0, min(360.0, step)), bool(inv)

    def _save_flip_cfg(self):
        try:
            step = self._flip_step_deg()
        except (ValueError, tk.TclError):
            return
        cfg = configparser.ConfigParser()
        path = writable("settings.ini")
        try:
            cfg.read(path, encoding="utf-8")
        except Exception:
            pass
        if not cfg.has_section("eink"):
            cfg.add_section("eink")
        cfg.set("eink", "flip_step", "%g" % step)
        cfg.set("eink", "flip_invert",
                "1" if bool(self.flip_invert.get()) else "0")
        try:
            with open(path, "w", encoding="utf-8") as f:
                cfg.write(f)
        except Exception:
            pass

    def _flip_step_deg(self):
        """读「每格角度」输入框（主线程）。"""
        try:
            v = float(str(self.flip_step.get()).strip())
        except (ValueError, AttributeError, tk.TclError):
            raise ValueError("每格角度不是合法数字")
        if not (5.0 <= v <= 360.0):
            raise ValueError("每格角度应在 5..360 度（当前 %g）" % v)
        return v

    def on_flip_config(self):
        """每格角度 / 反转方向改动：运行中即时生效并落盘。"""
        try:
            step = self._flip_step_deg()
        except ValueError as e:
            WUI.error(self, str(e))
            return
        if self._flip:
            self._flip.configure(step_deg=step,
                                 invert=bool(self.flip_invert.get()))
        self._save_flip_cfg()

    def on_flip_toggle(self, value):
        if value:
            self._flip_start()
        else:
            self._flip_stop()
        try:
            self.flip_switch.set(bool(self._flip_enabled))
        except tk.TclError:
            pass

    def _flip_start(self):
        if self._flip_enabled:
            return
        try:
            step = self._flip_step_deg()
        except ValueError as e:
            WUI.error(self, str(e))
            return
        if not self._require_device():
            return
        flip = KF.KnobFlipper(self._on_knob_step, self._on_knob_error)
        try:
            flip.start(step_deg=step, invert=bool(self.flip_invert.get()))
        except KF.KnobFlipError as e:
            WUI.error(self, "无法启用旋钮翻页：\n\n%s" % e)
            return
        except Exception as e:  # noqa: BLE001
            WUI.error(self, "无法启用旋钮翻页：\n\n%s: %s"
                      % (type(e).__name__, e))
            return
        self._flip = flip
        self._flip_enabled = True
        self._save_flip_cfg()
        self._ensure_poll()
        try:
            self.flip_status.configure(
                text="已启用：旋钮每转 %g° 翻一屏（顺时针 = 下一页）。"
                     "旋钮已停止向电脑发送按键。" % step, fg=WUI.C_OK)
        except tk.TclError:
            pass
        self.app.log("旋钮翻页已启用（每格 %g°，反转=%s）"
                     % (step, bool(self.flip_invert.get())))

    def _flip_stop(self):
        flip, self._flip = self._flip, None
        self._flip_enabled = False
        self._flip_pending = None
        if flip is not None:
            try:
                flip.stop()
            except Exception as e:  # noqa: BLE001 — 还原失败只记日志
                self.app.log("旋钮翻页停止异常：%s" % e)
        try:
            self.flip_status.configure(
                text="已关闭：旋钮已还原为原来的按键功能。", fg=WUI.C_MUTED)
        except tk.TclError:
            pass
        self.app.log("旋钮翻页已关闭，旋钮配置已还原")

    def _on_knob_step(self, direction):
        """KnobFlipper 轮询线程回调 → 投回主线程。"""
        self._q.put(("flip", direction, None, None))

    def _on_knob_error(self, msg):
        self._q.put(("flip_err", msg, None, None))

    def _flip_request(self, direction):
        """翻页请求：+1 下一页 / -1 上一页（循环）。推送中只记最后一次。"""
        n = len(self._pages)
        if not n:
            return
        cur = self._shown if 0 <= self._shown < n else 0
        idx = (cur + direction) % n
        if self._pushing or self._busy:
            self._flip_pending = idx
            return
        self._flip_go(idx)

    def _flip_go(self, idx):
        if not (0 <= idx < len(self._pages)):
            return
        if not self._require_device(silent=True):
            return
        self._pushing = True
        self._shown = idx
        self._flip_pending = None
        if self._flip:
            self._flip.pause()
        page = self._pages[idx]
        self.pages_status.configure(
            text=("清屏 %d 次 + 旋钮翻页 → 第 %d 页「%s」…"
                  % (CLEAN_ROUNDS, idx + 1, page.get("name", "")))
            if self._clean_before else
            ("旋钮翻页 → 第 %d 页「%s」…" % (idx + 1, page.get("name", ""))),
            fg=WUI.C_MUTED)
        self._submit(self._push_pages_job([idx]),
                     self._flip_done,
                     "旋钮翻页：第 %d 页…" % (idx + 1),
                     on_err=self._flip_err)

    def _flip_done(self, v):
        self._pushing = False
        self._after_push()
        name = v["pushed"][0] if v["pushed"] else "无"
        msg = "✓ 旋钮翻页 → 第 %d 页「%s」 %s" % (self._shown + 1, name,
                                              time.strftime("%H:%M:%S"))
        if v["errors"]:
            msg += "\n✗ " + "; ".join(v["errors"])
        self.pages_status.configure(
            text=msg, fg=WUI.C_ERR if v["errors"] else WUI.C_OK)
        self.app.log("旋钮翻页 → 第 %d 页「%s」" % (self._shown + 1, name))
        self._sel_page = self._shown
        self._render_pages()

    def _flip_err(self, err):
        self._pushing = False
        self._after_push()
        self.pages_status.configure(text="✗ 旋钮翻页失败：%s" % err,
                                    fg=WUI.C_ERR)
        self.app.log("旋钮翻页失败：%s" % err)

    def _after_push(self):
        """推送结束：恢复旋钮轮询，并处理排队中的翻页。"""
        if self._flip:
            self._flip.resume()
        pending, self._flip_pending = self._flip_pending, None
        if pending is not None and not (self._pushing or self._busy):
            self._flip_go(pending)

    def _shown_kind(self):
        """设备当前显示的页类型（用于判断能否做分区局部刷新）。"""
        if 0 <= self._shown < len(self._pages):
            return self._pages[self._shown].get("kind")
        return None

    def on_push_page(self):
        """把选中页面整屏推送到墨水屏（并记为设备当前屏）。"""
        i = self._sel_page
        if i is None:
            return
        if not self._require_device():
            return
        if self._pushing:
            WUI.warn(self, "上一次推送还没结束")
            return
        self._pushing = True
        self._shown = i
        if self._flip:
            self._flip.pause()
        self.btn_push_page.configure(state="disabled")
        self.pages_status.configure(
            text="清屏 %d 次 + 推送中…（第 %d 页）" % (CLEAN_ROUNDS, i + 1)
            if self._clean_before else "推送中…（第 %d 页）" % (i + 1),
            fg=WUI.C_MUTED)
        self._submit(self._push_pages_job([i]),
                     lambda v: self._push_pages_done(v, "推送"),
                     "正在推送第 %d 页…" % (i + 1),
                     on_err=self._push_pages_err)

    def on_refresh_shown(self):
        """刷新设备当前显示的那一屏。

        设备端只保留一张图（固件无页缓存），逐页推送没有意义，
        因此这里只重推当前屏；其余屏的数据由缩略图/自动刷新顺带更新。
        """
        if not self._require_device():
            return
        if self._pushing:
            WUI.warn(self, "上一次推送还没结束")
            return
        n = len(self._pages)
        if not n:
            return
        idx = self._shown if 0 <= self._shown < n else 0
        self._pushing = True
        self._shown = idx
        if self._flip:
            self._flip.pause()
        self.btn_push_page.configure(state="disabled")
        self.btn_push_all.configure(state="disabled")
        self.pages_status.configure(
            text=("清屏 %d 次 + 刷新当前屏…（第 %d 页）" % (CLEAN_ROUNDS, idx + 1))
            if self._clean_before else "刷新当前屏…（第 %d 页）" % (idx + 1),
            fg=WUI.C_MUTED)
        self._submit(self._push_pages_job([idx]),
                     lambda v: self._push_pages_done(v, "刷新"),
                     "正在刷新第 %d 页…" % (idx + 1),
                     on_err=self._push_pages_err)

    def on_zoom_page(self):
        i = self._sel_page
        if i is None:
            return
        page = self._pages[i]
        img = self._render_page_image(page).convert("L")
        big = img.resize((EK.SCREEN_W * 2, EK.SCREEN_H * 2), Image.NEAREST)
        dlg = tk.Toplevel(self)
        dlg.title("放大预览 · %s" % page.get("name", ""))
        dlg.configure(bg=WUI.C_BG)
        dlg.transient(self)
        photo = ImageTk.PhotoImage(big)
        lab = tk.Label(dlg, image=photo, bg="#ffffff", bd=0,
                       highlightthickness=1, highlightbackground="#b8c8c3")
        lab.pack(padx=18, pady=(18, 8))
        lab.image = photo
        WUI.button(dlg, text="关闭", kind="secondary", command=dlg.destroy,
                   padx=14, pady=5).pack(pady=(0, 16))

    def on_notice_toggle(self, value):
        self.pages_status.configure(
            text="通知页开关需在官方助手内设置（本软件暂不支持写入）。",
            fg=WUI.C_WARN)
        self.notice_switch.set(False)

    def _build_page2(self):
        """第 2 页：小米 MiMo 大模型 Token 用量与余额查询。"""
        app = self.app
        p = self.page2

        # ---------- API Key 配置 ----------
        c, body = WUI.card(p, "MiMo API Key 配置",
                           "sk- 按量付费 / tp- 套餐，按前缀自动识别，两种不可混用",
                           bg=app.COLOR_CARD)
        c.pack(fill="x", padx=24, pady=(8, 0))

        grid = tk.Frame(body, bg=app.COLOR_CARD)
        grid.pack(fill="x")
        tk.Label(grid, text="API Key：", bg=app.COLOR_CARD,
                 font=WUI.FONT_BODY).grid(row=0, column=0, sticky="e",
                                          padx=(0, 4), pady=4)
        self.e_mimo_key = ttk.Entry(grid, width=46, show="*")
        self.e_mimo_key.grid(row=0, column=1, sticky="w", pady=4)
        self.btn_mimo_show = ttk.Button(grid, text="显示", width=6,
                                        command=self._toggle_mimo_key)
        self.btn_mimo_show.grid(row=0, column=2, sticky="w", padx=(6, 0))

        row = tk.Frame(body, bg=app.COLOR_CARD)
        row.pack(fill="x", pady=(10, 0))
        WUI.button(row, text="保存 Key", command=self.on_save_mimo_key,
                   kind="secondary", padx=10, pady=4,
                   font=WUI.FONT_SMALL).pack(side="left")
        self.mimo_cfg_status = WUI.label(row, "", font=WUI.FONT_SMALL)
        self.mimo_cfg_status.pack(side="left", padx=8)

        WUI.label(body,
                  "Key 保存在软件目录 settings.ini 的 [mimo] 段，"
                  "与天气配置共存、仅本机使用、不会上传。\n"
                  "创建：https://platform.xiaomimimo.com/console/api-keys　"
                  "（sk-… 按量付费 / tp-… Token Plan 套餐）",
                  muted=True, font=WUI.FONT_SMALL).pack(anchor="w",
                                                        pady=(8, 0))

        # ---------- 查询 ----------
        c, body = WUI.card(p, "用量与余额查询",
                           "查询在后台线程执行，不阻塞界面",
                           bg=app.COLOR_CARD)
        c.pack(fill="x", padx=24, pady=(12, 0))

        row = tk.Frame(body, bg=app.COLOR_CARD)
        row.pack(fill="x")
        tk.Label(row, text="统计范围：", bg=app.COLOR_CARD,
                 font=WUI.FONT_BODY).pack(side="left")
        self.mimo_days = ttk.Combobox(
            row, width=9, state="readonly",
            values=[name for name, _ in MIMO_DAYS_OPTIONS])
        self.mimo_days.current(1)   # 默认近 7 天
        self.mimo_days.pack(side="left", padx=(0, 10))
        self.btn_mimo_query = WUI.button(
            row, text="查询用量与余额", command=self.on_mimo_query,
            kind="primary", padx=12, pady=6)
        self.btn_mimo_query.pack(side="left")
        self.mimo_status = WUI.label(row, "", muted=True,
                                     font=WUI.FONT_SMALL)
        self.mimo_status.pack(side="left", padx=10)

        WUI.label(body,
                  "按量付费（sk-）：显示账户余额与区间内每日 token 用量 / 消费 / "
                  "请求数；套餐（tp-）：显示套餐积分余量与计费周期。\n"
                  "用量按 UTC 自然日统计，最早可查 2026-09-01，单次跨度 ≤31 天。",
                  muted=True, font=WUI.FONT_SMALL).pack(anchor="w",
                                                        pady=(8, 0))

        # ---------- 结果 ----------
        self.mimo_result = tk.Frame(body, bg=app.COLOR_CARD)
        self.mimo_result.pack(fill="x", pady=(10, 0))
        WUI.label(self.mimo_result,
                  "尚未查询。填入 Key 并保存后，点「查询用量与余额」。",
                  muted=True, font=WUI.FONT_SMALL).pack(anchor="w")

    # ---------------------------------------------------------- 翻页
    def _show_page(self, n):
        """切换到第 n 页（1/2）。第 1 页功能与布局完全不变。"""
        n = 1 if n < 1 else (2 if n > 2 else int(n))
        if n == self._page:
            return
        if n == 1:
            self.page2.pack_forget()
            self.page1.pack(fill="both", expand=True)
            self.head_title.configure(text="墨水屏仪表盘")
            self.head_sub.configure(text=SUB_TITLE_1)
        else:
            self.page1.pack_forget()
            self.page2.pack(fill="both", expand=True)
            self.head_title.configure(text="大模型用量查询")
            self.head_sub.configure(text=SUB_TITLE_2)
        self._page = n
        self.page_label.configure(text="%d / 2" % n)
        self.btn_prev.configure(state="normal" if n > 1 else "disabled")
        self.btn_next.configure(state="normal" if n < 2 else "disabled")
        self.app.log("仪表盘切换到第 %d 页" % n)

    # ============================================================== 配置
    def _toggle_key(self):
        if self.e_key.cget("show"):
            self.e_key.configure(show="")
            self.btn_show_key.configure(text="隐藏")
        else:
            self.e_key.configure(show="*")
            self.btn_show_key.configure(text="显示")

    def _load_config_to_ui(self):
        cfg = W.read_config()
        self.e_key.delete(0, "end")
        self.e_key.insert(0, cfg["key"])
        self.e_loc.delete(0, "end")
        self.e_loc.insert(0, cfg["location"])
        self.e_city.delete(0, "end")
        name = cfg["city_name"]
        if not name and cfg["location"]:
            name = self.cities.get_name(cfg["location"]) or ""
        self.e_city.insert(0, name)
        if cfg["exists"] and cfg["key"]:
            self.cfg_status.configure(text="已载入本地配置", fg=WUI.C_OK)
        else:
            self.cfg_status.configure(
                text="尚未配置天气（时钟/日历/硬件信息仍可用）", fg=WUI.C_MUTED)

        # MiMo Key（第 2 页）：同一 settings.ini 的 [mimo] 段
        mimo = MO.read_config()
        self.e_mimo_key.delete(0, "end")
        self.e_mimo_key.insert(0, mimo["key"])
        if mimo["key"]:
            self.mimo_cfg_status.configure(
                text="已载入本地 Key（%s）"
                     % MO.key_kind_name(MO.classify_key(mimo["key"])),
                fg=WUI.C_OK)
        else:
            self.mimo_cfg_status.configure(text="尚未配置 MiMo Key",
                                           fg=WUI.C_MUTED)

    def on_save_config(self):
        key = self.e_key.get().strip()
        loc = self.e_loc.get().strip()
        city = self.e_city.get().strip()
        if not city and loc:
            city = self.cities.get_name(loc) or ""
        try:
            path = W.write_config(key=key or None, location=loc or None,
                                  city_name=city or None)
        except Exception as e:
            WUI.error(self, "保存失败：%s" % e)
            return
        self.cfg_status.configure(text="已保存到 %s" % os.path.basename(path),
                                  fg=WUI.C_OK)
        self.app.log("天气配置已保存（location=%s，key %s）"
                     % (loc or "空", "已设置" if key else "已清空"))

    def on_migrate(self):
        path = None
        for cand in (r"D:\UpdateWeather-局部刷新-封装版v0.0.3\config.ini",
                     r"D:\UpdateWeather-局部刷新-封装版\config.ini",
                     "config.ini"):
            if os.path.exists(cand):
                path = cand
                break
        chosen = filedialog.askopenfilename(
            title="选择原天气软件的 config.ini",
            initialfile=(path or "config.ini"),
            initialdir=(os.path.dirname(path) if path else None),
            filetypes=[("配置文件", "*.ini"), ("所有文件", "*.*")])
        if not chosen:
            return
        try:
            got = W.migrate_legacy_config(chosen)
        except Exception as e:
            WUI.error(self, "导入失败：%s: %s" % (type(e).__name__, e))
            return
        if not got:
            WUI.warn(self, "该文件里没有 key / location 字段，无法导入。")
            return
        self._load_config_to_ui()
        self.cfg_status.configure(
            text="已导入：%s" % (got.get("city_name") or got.get("location")
                                 or ""),
            fg=WUI.C_OK)
        self.app.log("从 %s 导入天气配置（location=%s）"
                     % (chosen, got.get("location")))

    def on_search_city(self):
        if not self.cities.available:
            WUI.warn(self, "未找到城市列表 CSV（assets/weather/）")
            return
        kw = self.e_city.get().strip()
        hits = self.cities.search(kw, limit=200)
        if not hits:
            WUI.warn(self, ("没有匹配『%s』的城市" % kw) if kw else "城市列表为空")
            return

        dlg = tk.Toplevel(self)
        dlg.title("选择城市%s"
                  % ("（关键词：%s，共 %d 项）" % (kw, len(hits)) if kw else ""))
        dlg.configure(bg=WUI.C_BG)
        dlg.geometry("640x460")
        dlg.transient(self)

        bar = ttk.Frame(dlg)
        bar.pack(fill="x", padx=10, pady=(10, 6))
        ttk.Label(bar, text="筛选：").pack(side="left")
        ent = ttk.Entry(bar, width=20)
        ent.insert(0, kw)
        ent.pack(side="left", padx=4)
        ent.focus_set()

        mid = ttk.Frame(dlg)
        mid.pack(fill="both", expand=True, padx=10)
        cols = ("id", "zh", "en", "adm")
        tree = ttk.Treeview(mid, columns=cols, show="headings", height=14)
        for key, text, w in (("id", "Location ID", 110), ("zh", "中文名", 110),
                             ("en", "英文名", 140), ("adm", "所属地区", 200)):
            tree.heading(key, text=text)
            tree.column(key, width=w,
                        anchor="w" if key != "id" else "center")
        vsb = ttk.Scrollbar(mid, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def fill(keyword):
            tree.delete(*tree.get_children())
            for h in self.cities.search(keyword, limit=500):
                adm = " ".join(x for x in (h["adm1"], h["adm2"]) if x)
                tree.insert("", "end", iid=h["id"],
                            values=(h["id"], h["name_zh"], h["name_en"], adm))

        def on_pick(event=None):
            sel = tree.selection()
            if not sel:
                return
            lid = sel[0]
            vals = tree.item(lid, "values")
            self.e_loc.delete(0, "end")
            self.e_loc.insert(0, lid)
            self.e_city.delete(0, "end")
            self.e_city.insert(0, vals[1])
            self.cfg_status.configure(
                text="已选择：%s %s（记得点「保存配置」）" % (vals[1], lid),
                fg=WUI.C_OK)
            dlg.destroy()

        tree.bind("<Double-1>", on_pick)
        ent.bind("<KeyRelease>", lambda e: fill(ent.get().strip()))

        bot = ttk.Frame(dlg)
        bot.pack(fill="x", padx=10, pady=8)
        WUI.label(bot, "双击选择城市", muted=True,
                  font=WUI.FONT_SMALL).pack(side="left")
        ttk.Button(bot, text="选择", command=on_pick).pack(side="right")
        ttk.Button(bot, text="取消", command=dlg.destroy).pack(
            side="right", padx=6)

        fill(kw)
        dlg.grab_set()

    # ============================================================== MiMo
    def _toggle_mimo_key(self):
        if self.e_mimo_key.cget("show"):
            self.e_mimo_key.configure(show="")
            self.btn_mimo_show.configure(text="隐藏")
        else:
            self.e_mimo_key.configure(show="*")
            self.btn_mimo_show.configure(text="显示")

    def on_save_mimo_key(self):
        key = self.e_mimo_key.get().strip()
        if key and MO.classify_key(key) is None:
            WUI.warn(self, "Key 格式无法识别（应以 tp- / ttp- / sk- 开头），"
                           "未保存。")
            return
        try:
            path = MO.write_config(key=key)   # 空串 = 清空已存 Key
        except Exception as e:
            WUI.error(self, "保存失败：%s" % e)
            return
        if key:
            kind = MO.key_kind_name(MO.classify_key(key))
            self.mimo_cfg_status.configure(
                text="已保存到 %s（%s）" % (os.path.basename(path), kind),
                fg=WUI.C_OK)
            self.app.log("MiMo Key 已保存（%s，%s…）"
                         % (kind, key[:6]))
        else:
            self.mimo_cfg_status.configure(text="已清空本地 Key",
                                           fg=WUI.C_MUTED)
            self.app.log("MiMo Key 已清空")

    def on_mimo_query(self):
        """查询 MiMo 用量/余额（走既有任务队列，worker 线程执行网络请求）。"""
        key = self.e_mimo_key.get().strip() or MO.read_config()["key"]
        days = dict(MIMO_DAYS_OPTIONS).get(self.mimo_days.get(), 7)
        self._mimo_days = days      # 供推送任务在 worker 线程复用
        if not key:
            WUI.warn(self, "请先填写 MiMo API Key 并点「保存 Key」。")
            return
        kind = MO.classify_key(key)
        if kind is None:
            WUI.warn(self, "Key 格式无法识别（应以 tp- / ttp- / sk- 开头）。")
            return

        self.btn_mimo_query.configure(state="disabled")
        self.mimo_status.configure(
            text="正在查询 %s…" % MO.key_kind_name(kind), fg=WUI.C_MUTED)

        def job():
            return MO.query(key=key, days=days)

        def done(data):
            self.btn_mimo_query.configure(state="normal")
            self._render_mimo_result(data)
            # 同步到第 2 屏缓存（推送/缩略图用）
            self._mimo_data = data
            self._mimo_at = time.time()
            try:
                self._render_pages()
            except Exception:
                pass
            stamp = time.strftime("%H:%M:%S")
            if data.get("kind") == "plan":
                self.mimo_status.configure(
                    text="✓ 套餐查询成功（%s）" % stamp, fg=WUI.C_OK)
                self.app.log("MiMo 套餐查询成功：%s 剩余 %s/%s 积分"
                             % (data.get("plan_code") or "—",
                                _fmt_int(data.get("remaining")),
                                _fmt_int(data.get("total"))))
            else:
                u = data.get("usage") or {}
                t = u.get("totals") or {}
                self.mimo_status.configure(
                    text="✓ 查询成功（%s）" % stamp, fg=WUI.C_OK)
                self.app.log("MiMo 查询成功：%s 区间 %s~%s，token %s，消费 %s"
                             % (MO.key_kind_name("payg"),
                                u.get("start_date"), u.get("end_date"),
                                _fmt_int(t.get("tokens")),
                                _fmt_amt(t.get("amount"))))

        def on_err(err):
            self.btn_mimo_query.configure(state="normal")
            self.mimo_status.configure(text="✗ %s" % err, fg=WUI.C_ERR)
            self.app.log("MiMo 查询失败：%s" % err)

        self._submit(job, done, "正在查询 MiMo…", on_err=on_err)

    def _render_mimo_result(self, data):
        """把查询结果渲染到第二页结果区（先清空再重建）。"""
        box = self.mimo_result
        for w in box.winfo_children():
            w.destroy()
        app = self.app

        def line(text, fg=None, font=None, pady=(2, 0)):
            lb = tk.Label(box, text=text, bg=app.COLOR_CARD,
                          fg=fg or WUI.C_TEXT, font=font or WUI.FONT_BODY,
                          anchor="w", justify="left")
            lb.pack(fill="x", pady=pady)
            return lb

        if data.get("kind") == "plan":
            total = int(data.get("total") or 0)
            used = int(data.get("used") or 0)
            rem = int(data.get("remaining") or 0)
            pct = (used * 100.0 / total) if total else 0.0
            fg = (WUI.C_ERR if pct >= 90 else
                  WUI.C_WARN if pct >= 70 else WUI.C_OK)
            line("套餐剩余积分  %s / %s（已用 %.2f%%）"
                 % (_fmt_int(rem), _fmt_int(total), pct),
                 fg=fg, font=WUI.FONT_H2)
            line("套餐标识：%s　·　自动续费：%s"
                 % (data.get("plan_code") or "—",
                    "已开启" if data.get("auto_renew") else "未开启"),
                 fg=WUI.C_MUTED, font=WUI.FONT_SMALL)
            if data.get("period_start") or data.get("period_end"):
                line("计费周期（UTC）：%s ~ %s"
                     % (data.get("period_start") or "—",
                        data.get("period_end") or "—"),
                     fg=WUI.C_MUTED, font=WUI.FONT_SMALL)
            line("套餐积分按 Token 消耗换算（Credits），不等于 Token 数本身；"
                 "夜间 00:00–08:00（UTC+8）按 0.8 倍消耗。",
                 fg=WUI.C_MUTED, font=WUI.FONT_SMALL, pady=(8, 0))
            return

        # ---- 按量付费：余额 + 用量 ----
        for b in data.get("balances") or []:
            line("%s 总可用  %s"
                 % (b.get("currency") or "CNY", _fmt_money(b.get("total"))),
                 fg=WUI.C_OK, font=WUI.FONT_H2)
            line("现金 %s ｜ 赠金 %s ｜ 可用授信 %s ｜ 冻结 %s"
                 % (_fmt_money(b.get("cash")), _fmt_money(b.get("gift")),
                    _fmt_money(b.get("credit")),
                    _fmt_money(b.get("frozen"))),
                 fg=WUI.C_MUTED, font=WUI.FONT_SMALL)

        usage = data.get("usage") or {}
        days = usage.get("days") or []
        totals = usage.get("totals") or {}
        end = usage.get("end_date") or ""
        today = next((d for d in days if d.get("date") == end), None) or {}
        line("", pady=(6, 0))
        line("今日（%s UTC）　token %s ｜ 消费 %s ｜ 请求 %d 次"
             % (end or "—", _fmt_int(today.get("tokens", 0)),
                _fmt_amt(today.get("amount", 0.0)),
                int(today.get("requests", 0) or 0)))
        line("区间（%s ~ %s）　token %s ｜ 消费 %s ｜ 请求 %d 次"
             % (usage.get("start_date") or "—", end or "—",
                _fmt_int(totals.get("tokens", 0)),
                _fmt_amt(totals.get("amount", 0.0)),
                int(totals.get("requests", 0) or 0)))

        if days:
            line("")
            line("每日明细（UTC 自然日）：", fg=WUI.C_MUTED,
                 font=WUI.FONT_SMALL, pady=(4, 0))
            for d in days[-14:]:
                line("%s　token %-12s 消费 %-13s 请求 %d 次"
                     % (d.get("date", ""), _fmt_int(d.get("tokens", 0)),
                        _fmt_amt(d.get("amount", 0.0)),
                        int(d.get("requests", 0) or 0)),
                     fg=WUI.C_MUTED, font=WUI.FONT_SMALL, pady=(1, 0))
            if len(days) > 14:
                line("　…（共 %d 天，仅列最近 14 天）" % len(days),
                     fg=WUI.C_MUTED, font=WUI.FONT_SMALL)
        else:
            line("该区间内没有用量记录。", fg=WUI.C_MUTED,
                 font=WUI.FONT_SMALL, pady=(8, 0))

    # ============================================================== 天气
    def on_test_weather(self):
        key = self.e_key.get().strip()
        loc = self.e_loc.get().strip()
        if not key or not loc:
            WUI.warn(self, "请先填写 API Key 和 Location ID"
                           "（可点「搜索城市」）")
            return
        self.cfg_status.configure(text="正在请求天气…", fg=WUI.C_MUTED)

        def job():
            return W.fetch_weather(key=key, location=loc)

        def done(d):
            self.cfg_status.configure(
                text="✓ %s  %s  %s℃（%s~%s℃）"
                     % (d.get("city", ""),
                        d.get("text_now") or d.get("textDay", ""),
                        d.get("tempnow", ""), d.get("tempmin", ""),
                        d.get("tempmax", "")),
                fg=WUI.C_OK)
            self.cache._data = d
            self.cache._fetched_at = time.time()
            self.app.log("天气获取成功：%s %s %s℃ 湿度%s%% 风%s%s级"
                         % (d.get("city"), d.get("text_now"),
                            d.get("tempnow"), d.get("humidity"),
                            d.get("windDir"), d.get("windScale")))
            self._refresh_preview()

        self._submit(job, done, "正在获取天气…")

    def on_fetch_weather(self, force=False, silent=False):
        """后台取天气（带缓存）。"""

        def job():
            try:
                data, from_cache = self.cache.get(force=force)
                return {"data": data, "cached": from_cache}
            except W.WeatherError as e:
                self.cache.note_error(e)
                return {"error": str(e)}

        def done(v):
            if "error" in v:
                if not silent:
                    self.preview_status.configure(text="天气：%s" % v["error"],
                                                  fg=WUI.C_WARN)
                self.app.log("天气获取失败：%s" % v["error"])
                return
            if not silent:
                d = v["data"]
                self.preview_status.configure(
                    text="天气已更新（%s）：%s %s℃"
                         % ("缓存" if v["cached"] else "联网",
                            d.get("city", ""), d.get("tempnow", "")),
                    fg=WUI.C_OK)
            self._refresh_preview()

        self._submit(job, done, "正在获取天气…")

    # ============================================================== 预览
    def _current_hw(self):
        if self._sysinfo and (time.time() - self._sysinfo_at) < 10:
            return self._sysinfo
        return {"cpu_percent": 0.0, "cpu_freq_ghz": 0.0,
                "mem_used_percent": 0.0, "mem_avail_gb": 0.0}

    def _refresh_preview(self):
        try:
            hw = self._current_hw() if self.region_enabled["hw"].get() else None
            winfo = (self.cache.data
                     if (self.cache.data
                         and self.region_enabled["weather"].get()) else None)
            img = DB.render_full_dashboard(
                self.assets, weather_info=winfo, hw_info=hw,
                chinese_calendar=self.chk_cn_cal.get())
            big = img.resize((img.width * 2, img.height * 2), Image.NEAREST)
            self._preview_img = ImageTk.PhotoImage(big)
            self.canvas.delete("all")
            self._canvas_img = self.canvas.create_image(
                2, 2, anchor="nw", image=self._preview_img)
            tip = ""
            if winfo is None and self.region_enabled["weather"].get():
                tip = "天气区为空（未配置或未获取）"
            if self.assets.missing:
                tip += (("；" if tip else "") + "缺素材 %d 个，已用文字占位"
                        % len(self.assets.missing))
            if tip:
                self.preview_status.configure(text=tip, fg=WUI.C_WARN)
        except Exception as e:
            self.preview_status.configure(text="预览失败：%s" % e, fg=WUI.C_ERR)
            self.app.log("仪表盘预览生成失败：%s: %s" % (type(e).__name__, e))

    def _start_preview_sysinfo(self):
        """后台定期读系统信息供预览（psutil 会阻塞 0.5s，不能放 UI 线程）。"""
        if self._preview_thread and self._preview_thread.is_alive():
            return
        self._stop_preview.clear()

        def loop():
            while not self._stop_preview.wait(8.0):
                try:
                    si = DB.read_system_info()
                except Exception:
                    si = None
                if si:
                    self._sysinfo = si
                    self._sysinfo_at = time.time()
                    self._q.put(("preview", None, None, None))

        self._preview_thread = threading.Thread(target=loop, daemon=True,
                                                name="DashSysInfo")
        self._preview_thread.start()

    # ============================================================== 推送
    def _enabled_regions(self):
        out = []
        for key, var in self.region_enabled.items():
            if var.get():
                out.extend(PARTIAL_MAP_KEYS.get(key, [key]))
        return out

    def _partial_for(self, region_name):
        for key, names in PARTIAL_MAP_KEYS.items():
            if region_name in names:
                return bool(self.region_partial[key].get())
        return DEFAULT_PARTIAL.get(region_name, True)

    def _intervals(self):
        out = {}
        for key, sp in self.region_interval.items():
            try:
                v = float(str(sp.get()).strip())
            except (ValueError, AttributeError):
                raise ValueError("%s 间隔不是合法数字" % key)
            if not (1.0 <= v <= 86400.0):
                raise ValueError("%s 间隔应在 1..86400 秒（当前 %g）" % (key, v))
            out[key] = v
        return out

    def _make_push_job(self, regions=None, t=None):
        """构造「渲染 + 推送」任务。渲染放在 worker 线程，避免 psutil 阻塞 UI。

        ⚠ 所有 Tk 变量必须在**主线程创建任务时**读完并快照，
          worker 线程里再碰 Tk 变量会抛 "main thread is not in main loop"。
        """
        t = t or time.localtime()
        want = set(regions) if regions else set(self._enabled_regions())
        include = {
            "hw": bool(want & {"hw_icons", "hw_info"}),
            "clock": "clock" in want,
            "calendar": "calendar" in want,
            "weather": "weather" in want,
        }
        cn = self.chk_cn_cal.get()
        # 快照 partial 策略（原实现里在 worker 线程读 BooleanVar，会崩）
        partials = {name: self._partial_for(name)
                    for name in ("hw_icons", "hw_info", "clock",
                                 "calendar", "weather")}

        def job():
            hw = DB.read_system_info() if include["hw"] else None
            winfo, err = None, None
            if include["weather"]:
                try:
                    winfo, _ = self.cache.get()
                except W.WeatherError as e:
                    winfo, err = None, str(e)

            items = DB.regions_for_push(
                self.assets, weather_info=winfo, hw_info=hw, t=t,
                chinese_calendar=cn,
                include_hw=include["hw"], include_clock=include["clock"],
                include_calendar=include["calendar"],
                include_weather=include["weather"])

            client = get_client()
            pushed, errors = [], []
            for name, canvas, x, y, w, h, _dp in items:
                partial = partials.get(name, DEFAULT_PARTIAL.get(name, True))
                bits, bw, bh = DB.pack_bits(canvas)
                try:
                    client.set_eink_image(bits, x=x, y=y, width=bw, height=bh,
                                          partial=partial, timeout=20.0)
                    pushed.append(name)
                except Exception as e:
                    errors.append("%s: %s" % (name, e))
            return {"pushed": pushed, "errors": errors,
                    "weather_error": err, "sysinfo": hw}

        return job

    def on_push_once(self):
        if self._pushing:
            WUI.warn(self, "上一次推送还没结束")
            return
        if not self._require_device():
            return
        try:
            self._intervals()
        except ValueError as e:
            WUI.error(self, str(e))
            return

        # 天气区启用但无数据时先联网取一次
        if ("weather" in self.region_enabled
                and self.region_enabled["weather"].get()
                and self.cache.data is None):
            self.on_fetch_weather(force=True, silent=True)

        self._pushing = True
        if self._flip:
            self._flip.pause()
        self.btn_push.configure(state="disabled")
        self.push_status.configure(text="推送中…", fg=WUI.C_MUTED)

        def done(v):
            self._pushing = False
            self._after_push()
            self.btn_push.configure(state="normal")
            for n in v["pushed"]:
                self._push_counts[n] = self._push_counts.get(n, 0) + 1
            if v.get("sysinfo"):
                self._sysinfo = v["sysinfo"]
                self._sysinfo_at = time.time()
            msg = "✓ 已推送 %d 区：%s" % (len(v["pushed"]),
                                          ", ".join(v["pushed"]))
            if v["errors"]:
                msg += "\n✗ 失败：%s" % "; ".join(v["errors"])
            if v.get("weather_error"):
                msg += "\n天气：%s" % v["weather_error"]
            self.push_status.configure(
                text=msg, fg=WUI.C_ERR if v["errors"] else WUI.C_OK)
            self.app.log("仪表盘推送：%s%s"
                         % (", ".join(v["pushed"]) or "无",
                            ("；错误 " + "; ".join(v["errors"]))
                            if v["errors"] else ""))
            self._update_stats()
            self._refresh_preview()

        def on_err(err):
            self._pushing = False
            self._after_push()
            self.btn_push.configure(state="normal")
            self.push_status.configure(text="✗ %s" % err, fg=WUI.C_ERR)
            self.app.log("仪表盘推送失败：%s" % err)

        self._submit(self._make_push_job(), done, "正在推送仪表盘…",
                     on_err=on_err)

    def on_clean_screen(self):
        if not self._require_device():
            return
        if not WUI.confirm(self, "将执行 4 次黑白交替全刷以清除残影，"
                                 "约需 5~10 秒。\n期间屏幕会反复闪黑，"
                                 "属正常现象。\n\n继续吗？"):
            return

        def job():
            client = get_client()
            n = 0
            for img, partial in EK.clean_frames():
                bits, _w, _h = EK.pack_monochrome(img)
                client.set_eink_image(bits, partial=partial, timeout=25.0)
                n += 1
                time.sleep(0.15)
            return n

        def done(n):
            self._after_push()
            self.push_status.configure(text="✓ 清屏完成（%d 帧）" % n,
                                       fg=WUI.C_OK)
            self.app.log("清屏完成（%d 帧）" % n)

        def on_err(err):
            self._after_push()
            self.push_status.configure(text="✗ 清屏失败：%s" % err,
                                       fg=WUI.C_ERR)
            self.app.log("清屏失败：%s" % err)

        self.push_status.configure(text="清屏中…", fg=WUI.C_MUTED)
        if self._flip:
            self._flip.pause()
        self._submit(job, done, "正在清除残影…", on_err=on_err)

    # ============================================================== 调度
    def on_toggle_scheduler(self):
        if self._sched_running:
            self.stop_scheduler()
        else:
            self.start_scheduler()

    def try_auto_start(self):
        """打开软件即自动刷新（silent 路径，由 App 启动时调用）。

        用户手动停过之后不再自动拉起，避免覆盖用户意图。
        """
        if self._sched_running or self._user_stopped:
            return self._sched_running
        return self.start_scheduler(silent=True)

    def on_device_ready(self):
        """Dynamic 模块（重新）连接时由 App 回调：等待中则自动开启刷新。"""
        if (self._auto_pending and not self._sched_running
                and not self._user_stopped):
            self.app.log("Dynamic 模块已连接，自动启动仪表盘刷新")
            self.start_scheduler(silent=True)

    def _require_device(self, silent=False):
        try:
            get_client()
        except UsbCommError as e:
            if silent:
                self.app.log("自动刷新暂不可用（设备未连接）：%s" % e)
            else:
                WUI.warn(self, "Dynamic 模块未连接，无法推送墨水屏。\n\n%s" % e)
            return False
        except Exception as e:
            if silent:
                self.app.log("自动刷新暂不可用（无法连接 Dynamic）：%s" % e)
            else:
                WUI.warn(self, "无法连接 Dynamic 模块：\n\n%s" % e)
            return False
        return True

    def _weather_ready(self):
        cfg = W.read_config()
        return bool(cfg["key"] and cfg["location"])

    def _snapshot_enabled(self, skip_weather=False):
        """主线程快照各分区启用状态（调度线程不得读 Tk 变量）。"""
        out = {k: bool(v.get()) for k, v in self.region_enabled.items()}
        if skip_weather:
            out["weather"] = False
        return out

    def start_scheduler(self, silent=False):
        """启动自动刷新。

        silent=True 是「打开软件即自动刷新」路径：设备未连接 / 天气未配置
        / 间隔非法时一律不弹对话框——分别转为等待设备、跳过天气区、回退默认间隔。
        """
        if self._sched_running:
            return True
        # 显式启动（含 silent）即代表要跑：清除「用户手动停过」标记。
        # 自动拉起路径（try_auto_start / on_device_ready）会先检查该标记。
        self._user_stopped = False
        if not self._require_device(silent=silent):
            if silent:
                self._auto_pending = True
                try:
                    self.push_status.configure(
                        text="等待 Dynamic 模块连接，连接后将自动开始刷新…",
                        fg=WUI.C_MUTED)
                except tk.TclError:
                    pass
            return False
        try:
            intervals = self._intervals()
        except ValueError as e:
            if silent:
                self.app.log("自动刷新间隔配置无效，回退默认值：%s" % e)
                intervals = dict(DEFAULT_INTERVALS)
            else:
                WUI.error(self, str(e))
                return False

        weather_ok = True
        if self.region_enabled["weather"].get():
            weather_ok = self._weather_ready()
            if not weather_ok and not silent:
                if not WUI.confirm(self, "天气区已启用，但尚未配置 API Key / 城市。"
                                         "\n继续启动将只刷新时钟、日历与硬件信息。"
                                         "\n\n继续吗？"):
                    return False

        self._push_counts = {}
        self._fail_count = 0
        # ⚠ 线程不能碰 Tk 变量：在主线程把「启用」状态快照下来；
        # silent 且天气未配置时静默跳过天气区（等价于手动点「继续」但不弹窗）。
        enabled = self._snapshot_enabled(skip_weather=silent and not weather_ok)
        self._sched_stop.clear()
        self._sched_running = True
        self._auto_pending = False
        self.btn_sched.configure(text="停止自动刷新")
        self.push_status.configure(text="自动刷新运行中…", fg=WUI.C_OK)
        self._start_preview_sysinfo()
        self._ensure_poll()
        self.app.log("仪表盘自动刷新已启动%s，间隔：%s"
                     % ("（自动）" if silent else "",
                        {k: "%gs" % v for k, v in intervals.items()}))

        self._sched_thread = threading.Thread(target=self._sched_loop,
                                              args=(intervals, enabled,
                                                    self._pages_interval()),
                                              daemon=True,
                                              name="DashScheduler")
        self._sched_thread.start()
        return True

    def stop_scheduler(self, keep_auto=False):
        """停止自动刷新。keep_auto=True 保留「等待设备自动重启」标记
        （供连续失败后设备重连时恢复；用户手动停止则清除）。"""
        self._sched_stop.set()
        t = self._sched_thread
        self._sched_thread = None
        self._sched_running = False
        if not keep_auto:
            self._auto_pending = False
            self._user_stopped = True
        try:
            self.btn_sched.configure(text="启动自动刷新")
            self.push_status.configure(
                text="已停止。本次共推送 %d 次"
                     % sum(self._push_counts.values()), fg=WUI.C_MUTED)
        except tk.TclError:
            pass
        if t and t.is_alive():
            t.join(timeout=2.0)
        self.app.log("仪表盘自动刷新已停止")

    def _sched_loop(self, intervals, enabled, pages_iv=None):
        """调度线程：只做计时，把到期请求投给主线程（Tk 调用必须在主线程）。

        `enabled` 是启动时在主线程快照的 {分组键: 是否启用}，
        本线程全程不得读取任何 Tk 变量。
        pages_iv：第 2/3 屏（全部页面整屏）自动刷新间隔，None 表示不启用。
        """
        last = {k: 0.0 for k in intervals}
        last_pages = time.time() if pages_iv else 0.0
        while not self._sched_stop.is_set():
            now = time.time()
            due = []
            for key, iv in intervals.items():
                if not enabled.get(key, True):
                    continue
                if now - last[key] >= iv:
                    due.append(key)
                    last[key] = now
            if due and not self._pushing and not self._busy:
                regions = []
                for key in due:
                    regions.extend(PARTIAL_MAP_KEYS.get(key, [key]))
                self._q.put(("due", regions, None, None))
            if pages_iv and now - last_pages >= pages_iv:
                if not self._pushing and not self._busy and self._pages:
                    last_pages = now
                    self._q.put(("pages", None, None, None))
            self._sched_stop.wait(0.5)

    # ============================================================== 任务队列
    def _submit(self, fn, done, label="处理中…", on_err=None):
        """入队一个任务；队列串行执行，避免并发访问同一 HID 句柄。"""
        self._jobs.append((fn, done, label, on_err))
        self._ensure_poll()
        self._pump()

    def _ensure_poll(self):
        if not self._polling and self.winfo_exists():
            self._polling = True
            self._poll()

    def _pump(self):
        if self._busy or not self._jobs:
            return
        fn, done, label, on_err = self._jobs.popleft()
        self._busy = True
        self._set_busy(label)

        def worker():
            try:
                result = fn()
                self._q.put(("ok", done, result, on_err))
            except UsbCommError as e:
                self._q.put(("err", done, str(e), on_err))
            except Exception as e:  # noqa: BLE001 — 任何异常都回主线程
                self._q.put(("err", done, "%s: %s" % (type(e).__name__, e),
                             on_err))

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        """主线程轮询：消费 worker 结果与调度请求。轮询链必须无条件续期。"""
        try:
            while True:
                kind, a, b, c = self._q.get_nowait()
                if kind == "ok":
                    self._busy = False
                    try:
                        a(b)
                    except Exception as e:  # noqa: BLE001
                        self.app.log("仪表盘回调错误: %s" % e)
                elif kind == "err":
                    self._busy = False
                    if c is not None:
                        try:
                            c(b)
                        except Exception as e:  # noqa: BLE001
                            self.app.log("仪表盘错误回调异常: %s" % e)
                    else:
                        self.push_status.configure(text="✗ %s" % b,
                                                   fg=WUI.C_ERR)
                        self.app.log("仪表盘任务失败：%s" % b)
                elif kind == "due":
                    # 调度到期 → 在主线程入队推送
                    # 当前屏不是仪表盘时，分区局部刷新会画到别的页面上，直接跳过
                    if self._shown_kind() != "dashboard":
                        pass
                    elif not self._pushing and not self._busy:
                        self._pushing = True
                        if self._flip:
                            self._flip.pause()
                        self.btn_push.configure(state="disabled")
                        regions = a
                        self._submit(
                            self._make_push_job(regions),
                            lambda v, r=regions: self._sched_done(v, r),
                            "自动刷新 %s…" % ", ".join(regions),
                            on_err=lambda e, r=regions: self._sched_error(e, r))
                elif kind == "pages":
                    # 周期刷新：只重推设备当前显示的那一屏（固件不存页）
                    if not self._pages:
                        pass
                    elif self._pushing or self._busy:
                        # 正在推送分区 → 放回队列稍后重试（不与分区推送抢）
                        self._q.put(("pages", None, None, None))
                        break
                    else:
                        n = len(self._pages)
                        idx = self._shown if 0 <= self._shown < n else 0
                        self._pushing = True
                        if self._flip:
                            self._flip.pause()
                        self._submit(
                            self._push_pages_job([idx]),
                            lambda v: self._push_pages_done(v, "自动刷新"),
                            "自动刷新第 %d 页…" % (idx + 1),
                            on_err=self._push_pages_err)
                elif kind == "flip":
                    self._flip_request(a)
                elif kind == "flip_err":
                    try:
                        self.flip_status.configure(
                            text="⚠ 旋钮读取异常（自动重试中）：%s" % a,
                            fg=WUI.C_WARN)
                    except tk.TclError:
                        pass
                elif kind == "preview":
                    self._refresh_preview()
        except queue.Empty:
            pass
        except Exception as e:  # noqa: BLE001 — 兜底：任何处理异常都不得中断轮询链
            # 轮询链一旦断掉（_polling 仍为 True 但无 after 排程），
            # 队列结果将无人消费 → _busy 卡死 → 整页任务系统死锁。
            self.app.log("仪表盘轮询异常: %s: %s" % (type(e).__name__, e))

        if self._jobs and not self._busy:
            self._pump()

        if self.winfo_exists():
            # 仍在工作 / 调度中 / 旋钮翻页启用中 → 继续轮询；否则停链，避免空转
            if (self._jobs or self._busy or self._sched_running
                    or self._flip_enabled):
                self.after(80, self._poll)
                return
            # 队列空但结果可能稍后到达（worker 还在跑）
            if not self._q.empty():
                self.after(80, self._poll)
                return
            self._polling = False
        else:
            self._polling = False

    def _set_busy(self, text):
        try:
            self.push_status.configure(text=text or "", fg=self.app.ACCENT)
        except Exception:
            pass

    def _sched_done(self, v, regions):
        self._pushing = False
        self._after_push()
        try:
            self.btn_push.configure(state="normal")
        except tk.TclError:
            return
        self._fail_count = 0
        for n in v["pushed"]:
            self._push_counts[n] = self._push_counts.get(n, 0) + 1
        if v.get("sysinfo"):
            self._sysinfo = v["sysinfo"]
            self._sysinfo_at = time.time()
        txt = "自动刷新 %s：%s" % (time.strftime("%H:%M:%S"),
                                  ", ".join(v["pushed"]) or "无")
        if v["errors"]:
            txt += "\n✗ %s" % "; ".join(v["errors"])
        if v.get("weather_error"):
            txt += "\n天气：%s" % v["weather_error"]
        self.push_status.configure(text=txt,
                                   fg=WUI.C_ERR if v["errors"] else WUI.C_OK)
        self._update_stats()
        self._refresh_preview()

    def _sched_error(self, err, regions):
        self._pushing = False
        self._after_push()
        try:
            self.btn_push.configure(state="normal")
        except tk.TclError:
            return
        self.push_status.configure(text="✗ 自动刷新失败：%s" % err,
                                   fg=WUI.C_ERR)
        self.app.log("自动刷新失败：%s" % err)
        self._fail_count += 1
        if self._fail_count >= 3 and self._sched_running:
            self.push_status.configure(
                text="✗ 连续 3 次失败，已自动停止（设备恢复连接后将自动重启）",
                fg=WUI.C_ERR)
            # 保留自动标记：设备重连（状态边沿回调 on_device_ready）时恢复刷新
            self._auto_pending = True
            self.stop_scheduler(keep_auto=True)

    def _update_stats(self):
        if not self._push_counts:
            self.stats_label.configure(text="")
            return
        total = sum(self._push_counts.values())
        parts = " ".join("%s×%d" % (REGION_LABELS.get(k, k), v)
                         for k, v in sorted(self._push_counts.items()))
        self.stats_label.configure(text="累计推送 %d 次：%s" % (total, parts))

    # ============================================================== 生命周期
    def on_show(self):
        self._ensure_poll()
        if self.assets.available:
            self._refresh_preview()

    def on_hide(self):
        """离开本页**不停止**调度——自动刷新跨页面常驻（打开软件即刷新）。

        调度仅在以下情况停止：用户手动点击停止、连续 3 次失败自动停止、
        程序退出（shutdown）。
        """
        pass

    def shutdown(self):
        self._sched_stop.set()
        self._stop_preview.set()
        if self._flip is not None:
            try:
                self._flip.stop()      # 还原旋钮（demo=false + 各层手感）
            except Exception:
                pass
            self._flip = None
            self._flip_enabled = False
        for t in (self._sched_thread, self._preview_thread):
            if t and t.is_alive():
                t.join(timeout=1.5)
