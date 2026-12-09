# -*- coding: utf-8 -*-
"""墨水屏图像转换：任意图片 → 128x296 单色位图（1bpp，行优先，每字节 8 像素）。

设备侧校验（eink_app.c）：image_len 必须等于 width*height/8，
屏幕逻辑分辨率 128x296（ssd1675a 296x128 + sw-rotate）。

本模块同时提供「模板渲染」能力（时钟 / 文字卡片 / 进度条 / 测试图案）
与「清屏帧序列」，供仪表盘与墨水屏页复用。
"""
import os

from PIL import Image, ImageDraw, ImageFont, ImageOps

SCREEN_W = 128
SCREEN_H = 296
FULL_BYTES = SCREEN_W * SCREEN_H // 8   # 4736


def image_to_bits(path, invert=False, threshold=128, fit=True):
    """把图片转成全屏 1bpp 位图。

    invert=True 时反转黑白（屏幕显示与预期相反时勾选）。
    fit=True 等比缩放居中留白，False 直接拉伸铺满。
    返回 (bits, preview_ppm_bytes)。
    """
    im = Image.open(path).convert("L")
    if fit:
        canvas = Image.new("L", (SCREEN_W, SCREEN_H), 255)
        scale = min(SCREEN_W / im.width, SCREEN_H / im.height)
        nw = max(1, int(im.width * scale))
        nh = max(1, int(im.height * scale))
        im = im.resize((nw, nh), Image.LANCZOS)
        canvas.paste(im, ((SCREEN_W - nw) // 2, (SCREEN_H - nh) // 2))
        im = canvas
    else:
        im = im.resize((SCREEN_W, SCREEN_H), Image.LANCZOS)

    # 阈值二值化：PIL "1" 模式 0=黑 255=白，tobytes 位 1=白
    bw = im.point(lambda p: 255 if p >= threshold else 0, mode="1")
    if invert:
        bw = ImageOps.invert(bw.convert("L")).convert("1")
    bits = bw.tobytes()          # 128/8 * 296 = 4736 字节
    assert len(bits) == SCREEN_W * SCREEN_H // 8, len(bits)

    preview = _to_ppm(bw.convert("L"))
    return bits, preview


def _to_ppm(img):
    """把 L 模式图转成二进制 PPM（tk.PhotoImage 可直接显示）。"""
    import io
    buf = io.BytesIO()
    img.save(buf, format="PPM")
    return buf.getvalue()


def solid_bits(black=True):
    """纯色全屏位图（黑或白），用于清屏/测试。

    位约定与 pack_monochrome / 设备端一致：bit=1(0xFF)=白，bit=0(0x00)=黑。
    """
    return (b"\x00" if black else b"\xff") * (SCREEN_W * SCREEN_H // 8)


def checker_bits(cell=8):
    """棋盘格测试图。"""
    bits = bytearray()
    for y in range(SCREEN_H):
        for xb in range(SCREEN_W // 8):
            # 该字节覆盖 8px，按起始像素奇偶决定黑白
            on = ((xb * 8 // cell) + (y // cell)) % 2 == 0
            bits.append(0xFF if on else 0x00)
    return bytes(bits)


def split_bits_black_right():
    """左半白右半黑的竖分割测试图（用于判断位序/方向）。

    位约定：bit=1(0xFF)=白，bit=0(0x00)=黑 → 左 0xFF、右 0x00。
    """
    half = (SCREEN_W // 8) // 2   # 每行 16 字节，前 8 字节为左半
    out = bytearray()
    for _y in range(SCREEN_H):
        out += b"\xff" * half + b"\x00" * (16 - half)
    return bytes(out)


# ==========================================================================
# 通用打包 / 还原（供模板与仪表盘复用）
# ==========================================================================
def pack_monochrome(img, dither=True):
    """把任意 PIL Image 转成墨水屏 1bpp 打包字节流，返回 (bits, w, h)。

    width 必须是 8 的倍数（固件约束）。位含义与 Pillow mode '1' 一致：
    bit=1 表示白色。
    """
    img = img.convert("L")
    mode_kw = {"dither": Image.FLOYDSTEINBERG} if dither else {"dither": Image.NONE}
    bw = img.convert("1", **mode_kw)
    w, h = bw.size
    if w % 8 != 0:
        raise ValueError("宽度必须是 8 的倍数（当前 %d）" % w)
    return bw.tobytes(), w, h


def unpack_monochrome(bits, width, height):
    """把打包字节流还原为 PIL 'L' 图像（用于预览）。"""
    if len(bits) != width * height // 8:
        raise ValueError("位图长度 %d 与 %dx%d 所需 %d 不符"
                         % (len(bits), width, height, width * height // 8))
    return Image.frombytes("1", (width, height), bytes(bits)).convert("L")


def img_to_bits(img, dither=True, invert=False):
    """PIL 图 → (bits, preview_ppm)。与 image_to_bits 返回格式一致。"""
    if invert:
        img = ImageOps.invert(img.convert("L"))
    bits, _w, _h = pack_monochrome(img, dither=dither)
    preview = _to_ppm(img.convert("L"))
    return bits, preview


# ==========================================================================
# 字体
# ==========================================================================
_FONT_CACHE = {}
_CJK_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",      # 微软雅黑
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",    # 黑体
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\Deng.ttf",
]
_LATIN_CANDIDATES = [
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\consola.ttf",
]


def get_font(size, bold=False, prefer_cjk=True):
    """获取字体（带缓存），优先支持中文。"""
    key = (size, bold, prefer_cjk)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    cands = (_CJK_CANDIDATES if prefer_cjk else _LATIN_CANDIDATES) + _LATIN_CANDIDATES
    font = None
    for p in cands:
        if os.path.exists(p):
            try:
                font = ImageFont.truetype(p, size)
                break
            except Exception:
                continue
    if font is None:
        font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def measure_text(text, font):
    """返回文本宽高 (w, h)。"""
    tmp = Image.new("1", (8, 8))
    d = ImageDraw.Draw(tmp)
    bbox = d.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


# ==========================================================================
# 模板：时钟 / 文字卡片 / 进度条 / 测试图案
# ==========================================================================
def make_blank(invert=False):
    """全白（或全黑）画布。"""
    return Image.new("L", (SCREEN_W, SCREEN_H), color=(0 if invert else 255))


def make_clock(hour, minute, second=None, date_text=None, title=None,
               invert=False):
    """大字时钟模板（全屏 128x296）。"""
    img = make_blank(invert)
    d = ImageDraw.Draw(img)
    fg = 0 if not invert else 255

    y = 8
    if title:
        f = get_font(18)
        tw, th = measure_text(title, f)
        d.text(((SCREEN_W - tw) // 2, y), title, font=f, fill=fg)
        y += th + 10

    time_text = "%02d:%02d" % (hour, minute)
    size = 46
    f_big = get_font(size)
    while size > 18:
        tw, th = measure_text(time_text, f_big)
        if tw <= SCREEN_W - 8:
            break
        size -= 2
        f_big = get_font(size)
    tw, th = measure_text(time_text, f_big)
    d.text(((SCREEN_W - tw) // 2, y), time_text, font=f_big, fill=fg)
    y += th + 12

    if second is not None:
        f = get_font(20)
        st = "%02d 秒" % second
        tw, th = measure_text(st, f)
        d.text(((SCREEN_W - tw) // 2, y), st, font=f, fill=fg)
        y += th + 14

    if date_text:
        d.line([(12, y), (SCREEN_W - 12, y)], fill=fg, width=1)
        y += 10
        f = get_font(16)
        tw, th = measure_text(date_text, f)
        d.text(((SCREEN_W - tw) // 2, y), date_text, font=f, fill=fg)
    return img


def _align_x(text_w, align, padding):
    if align == "left":
        return padding
    if align == "right":
        return SCREEN_W - padding - text_w
    return (SCREEN_W - text_w) // 2


def _wrap(text, font, max_w):
    """按像素宽度折行（支持中英文混排）。"""
    if not text:
        return [""]
    out, cur = [], ""
    for ch in text:
        trial = cur + ch
        w, _ = measure_text(trial, font)
        if w > max_w and cur:
            out.append(cur)
            cur = ch
        else:
            cur = trial
    if cur:
        out.append(cur)
    return out


def make_text_card(lines, font_size=16, invert=False, align="center",
                   padding=8, line_spacing=6, title=None):
    """多行文字卡片。lines 可以是字符串或字符串列表。"""
    if isinstance(lines, str):
        lines = lines.split("\n")
    img = make_blank(invert)
    d = ImageDraw.Draw(img)
    fg = 0 if not invert else 255
    f = get_font(font_size)

    y = padding
    if title:
        ft = get_font(font_size + 4)
        tw, th = measure_text(title, ft)
        d.text((_align_x(tw, align, padding), y), title, font=ft, fill=fg)
        y += th + 6
        d.line([(padding, y), (SCREEN_W - padding, y)], fill=fg, width=1)
        y += 8

    for line in lines:
        if not line:
            y += font_size // 2
            continue
        for seg in _wrap(line, f, SCREEN_W - padding * 2):
            tw, th = measure_text(seg, f)
            if y + th > SCREEN_H - padding:
                return img
            d.text((_align_x(tw, align, padding), y), seg, font=f, fill=fg)
            y += th + line_spacing
    return img


def make_progress(value, total=100, label=None, invert=False):
    """进度条模板（CPU / 音量 / 下载进度等）。"""
    img = make_blank(invert)
    d = ImageDraw.Draw(img)
    fg = 0 if not invert else 255
    ratio = 0.0 if total <= 0 else max(0.0, min(1.0, value / float(total)))

    y = SCREEN_H // 2 - 40
    if label:
        f = get_font(16)
        tw, th = measure_text(label, f)
        d.text(((SCREEN_W - tw) // 2, y), label, font=f, fill=fg)
        y += th + 16

    box = (14, y, SCREEN_W - 14, y + 26)
    d.rectangle(box, outline=fg, width=2)
    inner_w = int((box[2] - box[0] - 6) * ratio)
    if inner_w > 0:
        d.rectangle((box[0] + 3, box[1] + 3, box[0] + 3 + inner_w, box[3] - 3),
                    fill=fg)

    pct = "%d%%" % round(ratio * 100)
    f = get_font(20)
    tw, th = measure_text(pct, f)
    d.text(((SCREEN_W - tw) // 2, box[3] + 14), pct, font=f, fill=fg)
    return img


PATTERN_KINDS = ["checker", "stripes_h", "stripes_v", "grid", "border",
                 "all_black", "all_white"]


def make_pattern(kind="checker", block=16, invert=False):
    """测试图案（全屏），用于验证屏幕刷新是否正常。"""
    fg = 0 if not invert else 255
    if kind == "all_black":
        return Image.new("L", (SCREEN_W, SCREEN_H), color=(0 if not invert else 255))
    if kind == "all_white":
        return Image.new("L", (SCREEN_W, SCREEN_H), color=(255 if not invert else 0))

    img = make_blank(invert)
    d = ImageDraw.Draw(img)
    if kind == "checker":
        for by in range(0, SCREEN_H, block):
            for bx in range(0, SCREEN_W, block):
                if ((bx // block) + (by // block)) % 2 == 0:
                    d.rectangle([bx, by, bx + block - 1, by + block - 1], fill=fg)
    elif kind == "stripes_h":
        for by in range(0, SCREEN_H, block * 2):
            d.rectangle([0, by, SCREEN_W - 1, by + block - 1], fill=fg)
    elif kind == "stripes_v":
        for bx in range(0, SCREEN_W, block * 2):
            d.rectangle([bx, 0, bx + block - 1, SCREEN_H - 1], fill=fg)
    elif kind == "grid":
        for by in range(0, SCREEN_H, block):
            d.line([(0, by), (SCREEN_W, by)], fill=fg, width=1)
        for bx in range(0, SCREEN_W, block):
            d.line([(bx, 0), (bx, SCREEN_H)], fill=fg, width=1)
    elif kind == "border":
        d.rectangle([0, 0, SCREEN_W - 1, SCREEN_H - 1], outline=fg, width=3)
        f = get_font(14)
        t = "%dx%d" % (SCREEN_W, SCREEN_H)
        tw, th = measure_text(t, f)
        d.text(((SCREEN_W - tw) // 2, (SCREEN_H - th) // 2), t, font=f, fill=fg)
    return img


def clean_frames():
    """清屏帧序列 [(image, partial), ...]：黑→白→黑(全刷)→白(全刷)。

    用于清除局部刷新残留的鬼影（与参考项目 clean_screen 一致）。
    """
    black = Image.new("L", (SCREEN_W, SCREEN_H), 0)
    white = Image.new("L", (SCREEN_W, SCREEN_H), 255)
    return [(black, True), (white, True), (black, False), (white, False)]
