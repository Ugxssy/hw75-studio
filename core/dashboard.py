# -*- coding: utf-8 -*-
"""
墨水屏仪表盘渲染 —— 合并自 UpdateWeather-局部刷新-封装版。

原软件的核心思路：**分区局部刷新**。
屏幕 128×296 被切成几个功能区，各区按自己的节奏独立刷新，
互不干扰，从而避免整屏闪黑：

    y =   0 ..  50   硬件信息（CPU 占用/频率、内存占用/可用）+ 左上角图标
    y =  80 .. 130   时钟（时:分，每分钟刷新）
    y = 140 .. 180   日历（日期 + 星期，每天刷新）
    y = 185 .. 285   天气（图标 + 温度 + 天气文字，每 30 分钟刷新）

各区宽度均为 8 的倍数（固件要求 image_len == width*height/8，
且局部刷新宽度必须是 8 的倍数）。

与原实现的差异：
  · 渲染与推送解耦——本模块只负责「画出各区图像」，
    推送由调用方（GUI 页）经 hwc.device 走统一通道，
    因此自动获得重试、线程安全与错误分类。
  · 原代码用 sched 单线程串行；这里由 GUI 的调度线程驱动。
  · 天气图标/数字图片/字体从 hwc/assets/weather 加载。
"""

import os
import time

from PIL import Image, ImageDraw, ImageFont

# 素材在项目根目录 assets/weather/（本模块位于 core/）
ASSETS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "assets", "weather")

SCREEN_W = 128
SCREEN_H = 296

# --------------------------------------------------------------------------
# 分区布局（沿用原软件的偏移量）
# --------------------------------------------------------------------------
REGION_HW_ICONS = {"x": 0, "y": 0, "w": 16, "h": 50}     # 左上角 CPU/内存小图标
REGION_HW_INFO = {"x": 16, "y": 0, "w": 112, "h": 50}    # 硬件数值文本
REGION_CLOCK = {"x": 0, "y": 80, "w": 128, "h": 50}      # 时钟
REGION_CALENDAR = {"x": 0, "y": 140, "w": 128, "h": 40}  # 日历
REGION_WEATHER = {"x": 0, "y": 186, "w": 128, "h": 100}  # 天气

WEEKDAYS_EN = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY",
               "FRIDAY", "SATURDAY", "SUNDAY"]
WEEKDAYS_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


class AssetError(Exception):
    pass


# ==========================================================================
# 资源加载（带缓存）
# ==========================================================================
class Assets:
    """素材与字体加载器，带缓存，缺失时给出明确提示。"""

    def __init__(self, directory=None):
        self.dir = directory or ASSETS_DIR
        self._fonts = {}
        self._images = {}
        self._missing = []

    @property
    def directory(self):
        return self.dir

    @property
    def available(self):
        return os.path.isdir(self.dir)

    @property
    def missing(self):
        return list(self._missing)

    def _path(self, name):
        return os.path.join(self.dir, name)

    def font(self, px, ttf=None):
        """加载字体。ttf 为空时用 10px 融合像素字体（原软件的 font20/font48 都用它放大）。"""
        ttf = ttf or "fusion-pixel-10px-monospaced-zh_hans.ttf"
        key = (ttf, px)
        if key in self._fonts:
            return self._fonts[key]
        p = self._path(ttf)
        if not os.path.exists(p):
            if p not in self._missing:
                self._missing.append(p)
            # 回退到默认字体，保证不至于完全无法渲染
            f = ImageFont.load_default()
            self._fonts[key] = f
            return f
        try:
            f = ImageFont.truetype(p, px)
        except Exception:
            f = ImageFont.load_default()
        self._fonts[key] = f
        return f

    def font12(self):
        """原软件 font12 = fusion-pixel-12px @ 12pt。"""
        return self.font(12, "fusion-pixel-12px-monospaced-zh_hans.ttf")

    def image(self, name, convert="L"):
        """加载一张素材图，转为灰度（墨水屏是单色）。"""
        key = (name, convert)
        if key in self._images:
            return self._images[key]
        p = self._path(name)
        if not os.path.exists(p):
            if p not in self._missing:
                self._missing.append(p)
            return None
        try:
            im = Image.open(p)
            im.load()
            if convert and im.mode != convert:
                im = im.convert(convert)
            self._images[key] = im
            return im
        except Exception:
            if p not in self._missing:
                self._missing.append(p)
            return None

    def has(self, name):
        return os.path.exists(self._path(name))


# ==========================================================================
# 通用绘制工具
# ==========================================================================
def new_canvas(w, h, white=True):
    """新建单色画布。white=True 为白底（墨水屏默认）。"""
    return Image.new("1", (w, h), 0xFF if white else 0x00)


def draw_centered(draw, text, font, y, canvas_w, fill=0x00, x_offset=0, **kw):
    """水平居中绘制文本（对应原软件的 draw_text_on_canvas）。"""
    try:
        tw = draw.textlength(text, font=font)
    except Exception:
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
    x = x_offset + int((canvas_w - tw) / 2)
    draw.text((x, y), text, font=font, fill=fill, **kw)
    return x


def pack_bits(img):
    """把 'L'/'1' 图像打包为墨水屏 1bpp 字节流。"""
    if img.mode != "1":
        img = img.convert("1")
    return img.tobytes(), img.width, img.height


def paste_icon(canvas, assets, name, pos, fallback_text=None, draw=None, font=None):
    """
    粘贴一张素材图；素材缺失时用文字占位，保证整体布局不崩。
    返回是否成功粘贴。
    """
    im = assets.image(name)
    if im is not None:
        canvas.paste(im, pos)
        return True
    if fallback_text and draw is not None:
        draw.text(pos, fallback_text, font=font or ImageFont.load_default(), fill=0x00)
    return False


# ==========================================================================
# 各区渲染
# ==========================================================================
def render_hw_icons(assets):
    """
    左上角 CPU / 内存小图标（原 draw_hw_icons）。
    区域 16×50，图标 cpu.png / men.png 均为 14×14。
    """
    r = REGION_HW_ICONS
    canvas = new_canvas(r["w"], r["h"])
    draw = ImageDraw.Draw(canvas)
    v_gap = 5
    paste_icon(canvas, assets, "cpu.png", (0, 4), "C", draw, assets.font12())
    paste_icon(canvas, assets, "men.png", (0, v_gap + 26), "M", draw, assets.font12())
    return canvas


def render_hw_info(assets, cpu_percent, cpu_freq_ghz, mem_used_percent, mem_avail_gb):
    """
    硬件信息文本区（原 draw_hw_canvas）。
    区域 112×50，四行：CPU 占用 / CPU 频率 / 内存占用 / 内存可用
    """
    r = REGION_HW_INFO
    canvas = new_canvas(r["w"], r["h"])
    draw = ImageDraw.Draw(canvas)
    f = assets.font12()

    def pad(v, n=5):
        s = str(v)
        return (" " + s) if len(s) < n else s

    cpu_s = pad("%s%%" % cpu_percent)
    freq_s = pad(cpu_freq_ghz)
    mem_s = pad("%s%%" % mem_used_percent)
    avail_s = pad(mem_avail_gb, 4)

    draw.text((0, 0), "Used:" + cpu_s, font=f, fill=0x00)
    draw.text((0, 12), "Freq:" + freq_s + "G", font=f, fill=0x00)
    draw.text((0, 26), "Used:" + mem_s, font=f, fill=0x00)
    draw.text((0, 38), "Free:" + avail_s + "G", font=f, fill=0x00)
    return canvas


def render_clock(assets, hour=None, minute=None, show_seconds=False, second=None):
    """
    时钟区（原 draw_clock_canvas）。区域 128×50，48pt 大字。
    """
    if hour is None or minute is None:
        t = time.localtime()
        hour, minute = t.tm_hour, t.tm_min
        if second is None:
            second = t.tm_sec
    r = REGION_CLOCK
    canvas = new_canvas(r["w"], r["h"])
    draw = ImageDraw.Draw(canvas)
    f = assets.font(48)
    text = "%02d:%02d" % (int(hour), int(minute))
    if show_seconds and second is not None:
        text += ":%02d" % int(second)
    draw_centered(draw, text, f, 0, r["w"], stroke_width=1)
    return canvas


def render_calendar(assets, t=None, chinese=True):
    """
    日历区（原 draw_calendar_canvas）。区域 128×40。
    chinese=True 显示「10月15日 / 星期三」，否则显示英文星期（原软件行为）。
    """
    t = t or time.localtime()
    r = REGION_CALENDAR
    canvas = new_canvas(r["w"], r["h"])
    draw = ImageDraw.Draw(canvas)
    f = assets.font(20)
    date_text = "%d月%d日" % (t.tm_mon, t.tm_mday)
    week_text = WEEKDAYS_ZH[t.tm_wday] if chinese else WEEKDAYS_EN[t.tm_wday]
    draw_centered(draw, date_text, f, 0, r["w"])
    draw_centered(draw, week_text, f, 20, r["w"])
    return canvas


def _temp_offset_x(temp_str, half_offset=0, now_style=False):
    """复刻原软件的温度水平居中偏移计算。"""
    n = len(temp_str)
    if now_style:
        return (SCREEN_W - (12 * n + 8)) // 2 + 40
    return half_offset + (64 - (12 * n + 8)) // 2


def render_weather(assets, info):
    """
    天气区（原 draw_weather_canvas）。区域 128×100。

    info 需含：tempmin, tempmax, tempnow, iconDay, iconNight, textDay, textNight
    布局：
        y= 0..52   左右两个 52×52 天气图标（白天 / 夜间）
        y=45..64   左右两个中文天气名图片（54×19）
        y=65..79   最低温 / 最高温（数字图片 12×14 + 温度单位 8×14）
        y=69..75   中间的波浪分隔线（wave.png 12×6）
        y=80..99   nowtemp.png（72×19）+ 当前温度数字
    """
    r = REGION_WEATHER
    canvas = new_canvas(r["w"], r["h"])
    draw = ImageDraw.Draw(canvas)

    def digits(s):
        return [c for c in str(s) if c.isdigit() or c == "-"]

    tmin = "".join(digits(info.get("tempmin", ""))) or "0"
    tmax = "".join(digits(info.get("tempmax", ""))) or "0"
    tnow = "".join(digits(info.get("tempnow", ""))) or "0"

    # --- 天气图标（白天左 / 夜间右），52×52 ---
    icon_day = info.get("iconDay") or ""
    icon_night = info.get("iconNight") or ""
    if not paste_icon(canvas, assets, icon_day + ".jpg", (6, 0)):
        draw.text((6, 16), info.get("textDay", "?")[:4], font=assets.font12(), fill=0x00)
    if not paste_icon(canvas, assets, icon_night + ".jpg", (70, 0)):
        draw.text((70, 16), info.get("textNight", "?")[:4], font=assets.font12(), fill=0x00)

    # --- 中文天气名图片（54×19），y=45 ---
    td = info.get("textDay") or ""
    tn = info.get("textNight") or ""
    if not paste_icon(canvas, assets, td + ".png", (5, 45)):
        draw.text((5, 47), td[:4], font=assets.font12(), fill=0x00)
    if not paste_icon(canvas, assets, tn + ".png", (69, 45)):
        draw.text((69, 47), tn[:4], font=assets.font12(), fill=0x00)

    temp_unit = assets.image("temp_unit.png")
    minus = assets.image("minus.png")

    def draw_temp(s, x0, y0):
        """按字符粘贴数字图片，末尾贴温度单位。"""
        for i, ch in enumerate(s):
            if ch == "-":
                im = minus
            else:
                im = assets.image(ch + ".png")
            if im is None:
                draw.text((x0 + i * 12, y0), ch, font=assets.font12(), fill=0x00)
            else:
                canvas.paste(im, (x0 + i * 12, y0))
        if temp_unit is not None:
            canvas.paste(temp_unit, (x0 + len(s) * 12, y0))
        else:
            draw.text((x0 + len(s) * 12, y0), "C", font=assets.font12(), fill=0x00)

    # 最低温（左半区居中）/ 最高温（右半区居中），y=65
    draw_temp(tmin, _temp_offset_x(tmin), 65)
    draw_temp(tmax, _temp_offset_x(tmax, half_offset=64), 65)

    # 波浪分隔线，原代码贴在 (58, 69)
    paste_icon(canvas, assets, "wave.png", (58, 69))

    # nowtemp 标签图 (8, 80) + 当前温度
    paste_icon(canvas, assets, "nowtemp.png", (8, 80))
    draw_temp(tnow, _temp_offset_x(tnow, now_style=True), 83)

    return canvas


# ==========================================================================
# 整屏预览
# ==========================================================================
def render_full_dashboard(assets, weather_info=None, hw_info=None, t=None,
                          chinese_calendar=True):
    """
    把四个区合成一张 128×296 的完整图，用于 GUI 预览。
    实际推送到设备时应当分区局部刷新（见 regions_for_push）。
    """
    t = t or time.localtime()
    canvas = new_canvas(SCREEN_W, SCREEN_H)

    canvas.paste(render_hw_icons(assets), (REGION_HW_ICONS["x"], REGION_HW_ICONS["y"]))
    if hw_info:
        canvas.paste(render_hw_info(assets, **hw_info),
                     (REGION_HW_INFO["x"], REGION_HW_INFO["y"]))
    canvas.paste(render_clock(assets, hour=t.tm_hour, minute=t.tm_min),
                 (REGION_CLOCK["x"], REGION_CLOCK["y"]))
    canvas.paste(render_calendar(assets, t, chinese=chinese_calendar),
                 (REGION_CALENDAR["x"], REGION_CALENDAR["y"]))
    if weather_info:
        canvas.paste(render_weather(assets, weather_info),
                     (REGION_WEATHER["x"], REGION_WEATHER["y"]))
    return canvas


def regions_for_push(assets, weather_info=None, hw_info=None, t=None,
                     chinese_calendar=True, include_weather=True,
                     include_hw=True, include_clock=True, include_calendar=True):
    """
    生成分区推送列表：[(name, canvas, x, y, w, h, partial), ...]

    partial 策略（沿用原软件）：
      硬件信息 -> True （2 秒高频刷新，必须局刷避免闪屏）
      时钟     -> False（原代码用全刷，分钟级频率可接受）
      日历     -> True
      天气     -> False（原代码用全刷以「顺带清屏」，30 分钟一次）
    """
    t = t or time.localtime()
    out = []
    if include_hw:
        out.append(("hw_icons", render_hw_icons(assets),
                    REGION_HW_ICONS["x"], REGION_HW_ICONS["y"],
                    REGION_HW_ICONS["w"], REGION_HW_ICONS["h"], True))
        if hw_info:
            out.append(("hw_info", render_hw_info(assets, **hw_info),
                        REGION_HW_INFO["x"], REGION_HW_INFO["y"],
                        REGION_HW_INFO["w"], REGION_HW_INFO["h"], True))
    if include_clock:
        out.append(("clock", render_clock(assets, hour=t.tm_hour, minute=t.tm_min),
                    REGION_CLOCK["x"], REGION_CLOCK["y"],
                    REGION_CLOCK["w"], REGION_CLOCK["h"], False))
    if include_calendar:
        out.append(("calendar", render_calendar(assets, t, chinese=chinese_calendar),
                    REGION_CALENDAR["x"], REGION_CALENDAR["y"],
                    REGION_CALENDAR["w"], REGION_CALENDAR["h"], True))
    if include_weather and weather_info:
        out.append(("weather", render_weather(assets, weather_info),
                    REGION_WEATHER["x"], REGION_WEATHER["y"],
                    REGION_WEATHER["w"], REGION_WEATHER["h"], False))
    return out


# ==========================================================================
# 系统信息（psutil）
# ==========================================================================
def read_system_info():
    """
    读取 CPU / 内存信息，返回 render_hw_info 需要的 kwargs。
    psutil 未安装时返回 None（仪表盘仍可显示时钟/日历/天气）。
    """
    try:
        import psutil
    except ImportError:
        return None
    try:
        cpu_pct = psutil.cpu_percent(0.5)
        freq = psutil.cpu_freq()
        cpu_ghz = round(freq.current / 1000.0, 1) if freq else 0.0
        mem = psutil.virtual_memory()
        total_gb = round(float(mem.total) / 1024 / 1024 / 1024, 1)
        avail_gb = round(float(mem.available) / 1024 / 1024 / 1024, 1)
        used_pct = round((1 - mem.available / float(mem.total)) * 100, 1) if mem.total else 0.0
        return {
            "cpu_percent": cpu_pct,
            "cpu_freq_ghz": cpu_ghz,
            "mem_used_percent": used_pct,
            "mem_avail_gb": avail_gb,
        }
    except Exception:
        return None


# ==========================================================================
# 清屏（原 clean_screen）
# ==========================================================================
def make_clean_frames():
    """
    返回清屏用的帧序列 [(image, partial), ...]。
    原 clean_screen 的做法：黑 -> 白 -> 黑(全刷) -> 白(全刷)，
    用于清除局部刷新残留的鬼影。
    """
    black = Image.new("1", (SCREEN_W, SCREEN_H), 0x00)
    white = Image.new("1", (SCREEN_W, SCREEN_H), 0xFF)
    return [(black, True), (white, True), (black, False), (white, False)]


# ==========================================================================
# 自检
# ==========================================================================
def selftest():
    """离线自检：验证素材加载与各区渲染尺寸正确。"""
    ok = True
    notes = []

    def fail(m):
        nonlocal ok
        ok = False
        notes.append("FAIL: " + m)

    assets = Assets()
    if not assets.available:
        fail("素材目录不存在: %s" % assets.dir)
        return ok, notes

    # 1. 各区尺寸必须是 8 的倍数宽度，且符合固件约束
    for name, r in [("hw_icons", REGION_HW_ICONS), ("hw_info", REGION_HW_INFO),
                    ("clock", REGION_CLOCK), ("calendar", REGION_CALENDAR),
                    ("weather", REGION_WEATHER)]:
        if r["w"] % 8 != 0:
            fail("%s 宽度 %d 不是 8 的倍数" % (name, r["w"]))
        if r["x"] + r["w"] > SCREEN_W or r["y"] + r["h"] > SCREEN_H:
            fail("%s 区域越界: %r" % (name, r))
    notes.append("5 个分区尺寸合法（宽度均为 8 的倍数，不越界）")

    # 2. 各区渲染 + 打包长度校验（固件要求 len == w*h/8）
    t = time.localtime()
    fake_info = {"tempmin": "-5", "tempmax": "18", "tempnow": "12",
                 "iconDay": "100", "iconNight": "150",
                 "textDay": "晴", "textNight": "多云"}
    fake_hw = {"cpu_percent": 12.3, "cpu_freq_ghz": 3.6,
               "mem_used_percent": 54.2, "mem_avail_gb": 7.8}

    cases = [
        ("hw_icons", render_hw_icons(assets), REGION_HW_ICONS),
        ("hw_info", render_hw_info(assets, **fake_hw), REGION_HW_INFO),
        ("clock", render_clock(assets, 9, 5), REGION_CLOCK),
        ("calendar", render_calendar(assets, t, chinese=True), REGION_CALENDAR),
        ("calendar_en", render_calendar(assets, t, chinese=False), REGION_CALENDAR),
        ("weather", render_weather(assets, fake_info), REGION_WEATHER),
        ("full", render_full_dashboard(assets, fake_info, fake_hw, t), None),
    ]
    for name, canvas, region in cases:
        if region is None:
            ew, eh = SCREEN_W, SCREEN_H
        else:
            ew, eh = region["w"], region["h"]
        if canvas.size != (ew, eh):
            fail("%s 尺寸 %s 应为 %s" % (name, canvas.size, (ew, eh)))
            continue
        bits, w, h = pack_bits(canvas)
        if len(bits) != w * h // 8:
            fail("%s 打包长度 %d 应为 %d" % (name, len(bits), w * h // 8))
    notes.append("7 种画布渲染尺寸与 1bpp 打包长度全部正确")

    # 3. 分区推送列表
    regs = regions_for_push(assets, fake_info, fake_hw, t)
    names = [r[0] for r in regs]
    for expect in ("hw_icons", "hw_info", "clock", "calendar", "weather"):
        if expect not in names:
            fail("分区推送缺少 %s" % expect)
    for name, canvas, x, y, w, h, partial in regs:
        bits, bw, bh = pack_bits(canvas)
        if (bw, bh) != (w, h):
            fail("%s 画布尺寸与区域声明不符" % name)
        if len(bits) != w * h // 8:
            fail("%s 打包长度错误" % name)
    notes.append("分区推送列表 5 区齐全，partial 策略: %s"
                 % {r[0]: r[6] for r in regs})

    # 4. 素材完整性
    need = ["cpu.png", "men.png", "nowtemp.png", "wave.png", "minus.png",
            "temp_unit.png", "fusion-pixel-10px-monospaced-zh_hans.ttf",
            "fusion-pixel-12px-monospaced-zh_hans.ttf"]
    miss = [n for n in need if not assets.has(n)]
    if miss:
        fail("缺少素材: %s" % miss)
    digits = [d for d in "0123456789" if not assets.has(d + ".png")]
    if digits:
        fail("缺少数字图片: %s" % digits)
    if not miss and not digits:
        notes.append("素材完整：装饰图 6 张 + 数字 10 张 + 字体 2 个")

    # 5. 清屏帧
    frames = make_clean_frames()
    if len(frames) != 4:
        fail("清屏帧数应为 4")
    for im, partial in frames:
        b, w, h = pack_bits(im)
        if len(b) != SCREEN_W * SCREEN_H // 8:
            fail("清屏帧尺寸错误")
    notes.append("清屏序列 4 帧（黑白交替 + 全刷收尾）")

    # 6. 素材缺失时的降级
    broken = Assets(os.path.join(assets.dir, "_not_exist_"))
    c = render_weather(broken, fake_info)
    if c.size != (REGION_WEATHER["w"], REGION_WEATHER["h"]):
        fail("素材缺失时未正确降级")
    else:
        notes.append("素材缺失时降级为文字占位，布局不崩")

    # 7. psutil
    si = read_system_info()
    if si is None:
        notes.append("⚠ psutil 未安装或读取失败，硬件区将留空")
    else:
        notes.append("系统信息读取正常：CPU %s%% @ %sGHz，内存占用 %s%%，可用 %sGB"
                     % (si["cpu_percent"], si["cpu_freq_ghz"],
                        si["mem_used_percent"], si["mem_avail_gb"]))

    return ok, notes


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    passed, notes = selftest()
    for n in notes:
        print("  -", n)
    print("dashboard selftest:", "PASS" if passed else "FAIL")
