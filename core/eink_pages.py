# -*- coding: utf-8 -*-
"""
墨水屏第 2 / 第 3 屏渲染器（128×296 单色）。

  · render_mimo_page     —— 大模型（小米 MiMo）Token 用量与余额
  · render_forecast_page —— 未来 5 天天气

与 core/dashboard.py 同一套素材与像素字体（fusion-pixel），保证三屏观感一致。
渲染纯本地、不联网：数据由调用方（UI / 推送任务）准备好后传入。
"""

import datetime
import time

from PIL import Image, ImageDraw

from core import dashboard as DB
from core import eink as EK

SCREEN_W = EK.SCREEN_W
SCREEN_H = EK.SCREEN_H

HEADER_H = 22          # 顶部黑条高度
FOOTER_Y = SCREEN_H - 14

_WEEKDAY = "一二三四五六日"


# ==========================================================================
# 通用小工具
# ==========================================================================
def _font(assets, px, bold=False):
    """优先用随包像素字体（墨水屏上最清晰），缺失时回退系统字体。"""
    if assets is not None:
        try:
            f = assets.font(px)
            if f is not None:
                return f
        except Exception:
            pass
    return EK.get_font(px, bold=bold)


def _text_w(draw, text, font):
    try:
        return int(draw.textlength(text, font=font))
    except Exception:
        box = draw.textbbox((0, 0), text, font=font)
        return box[2] - box[0]


def _text_right(draw, text, font, right_x, y, fill=0x00):
    w = _text_w(draw, text, font)
    draw.text((right_x - w, y), text, font=font, fill=fill)
    return right_x - w


def _new_page():
    img = Image.new("1", (SCREEN_W, SCREEN_H), 0xFF)
    return img, ImageDraw.Draw(img)


def _header(img, draw, title, right=None, assets=None):
    """顶部黑底白字标题条（与参考图一致）。"""
    draw.rectangle((0, 0, SCREEN_W - 1, HEADER_H - 1), fill=0x00)
    f = _font(assets, 12)
    draw.text((5, 4), title, font=f, fill=0xFF)
    if right:
        _text_right(draw, right, f, SCREEN_W - 5, 4, fill=0xFF)


def _footer(draw, text, assets=None):
    if not text:
        return
    draw.text((5, FOOTER_Y), text, font=_font(assets, 10), fill=0x00)


def _dotted_h(draw, y, x0=4, x1=SCREEN_W - 5, step=3, fill=0x00):
    x = x0
    while x < x1:
        draw.point((x, y), fill=fill)
        x += step


def _compact(n):
    """大数字压缩：1234 → 1.2K，49,199,987,655 → 49.2B。"""
    try:
        v = float(n)
    except (TypeError, ValueError):
        return str(n)
    for unit, div in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(v) >= div:
            s = "%.1f" % (v / div)
            return s.rstrip("0").rstrip(".") + unit
    return "%d" % int(v)


def _money(v, symbol="¥"):
    try:
        return "%s%s" % (symbol, "{:,.2f}".format(float(v)))
    except (TypeError, ValueError):
        return "%s%s" % (symbol, v)


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _weekday_of(date_str):
    try:
        d = datetime.date.fromisoformat(str(date_str)[:10])
        return "周" + _WEEKDAY[d.weekday()]
    except Exception:
        return ""


def _md(date_str):
    s = str(date_str)
    return s[5:10].replace("-", "/") if len(s) >= 10 else s


def _stamp(updated=None):
    if updated:
        return str(updated)
    return time.strftime("%H:%M")


# ==========================================================================
# 第 3 屏：未来 5 天天气
# ==========================================================================
def render_forecast_page(forecast, assets=None, title="未来天气", max_days=5,
                         updated=None):
    """forecast 为 core.weather.fetch_forecast() 的返回值。"""
    assets = assets if assets is not None else DB.Assets()
    img, d = _new_page()
    days = list((forecast or {}).get("days") or [])[:max_days]
    city = str((forecast or {}).get("city") or "").replace(" ", "")
    if len(city) > 5:
        city = city[:5]
    _header(img, d, title, city, assets)

    if not days:
        f = _font(assets, 14)
        d.text((10, SCREEN_H // 2 - 10), "暂无预报数据", font=f, fill=0x00)
        _footer(d, "未获取 · %s" % _stamp(updated), assets)
        return img

    n = len(days)
    f10 = _font(assets, 10)
    f12 = _font(assets, 12)

    # ---------- 温度趋势折线 ----------
    tmax = [_num(x.get("temp_max"), 0.0) for x in days]
    tmin = [_num(x.get("temp_min"), 0.0) for x in days]
    lo, hi = min(tmin + tmax), max(tmin + tmax)
    span = max(hi - lo, 1.0)
    top, bottom = HEADER_H + 14, HEADER_H + 58
    if n > 1:
        xs = [14 + i * (SCREEN_W - 28) / float(n - 1) for i in range(n)]
    else:
        xs = [SCREEN_W / 2.0]

    def y_of(v):
        return bottom - (v - lo) / span * (bottom - top)

    for series, solid in ((tmax, True), (tmin, False)):
        pts = [(xs[i], y_of(series[i])) for i in range(n)]
        for i in range(n - 1):
            if solid:
                d.line((pts[i], pts[i + 1]), fill=0x00, width=1)
            else:  # 最低温用虚线区分
                (x0, y0), (x1, y1) = pts[i], pts[i + 1]
                steps = 6
                for s in range(0, steps, 2):
                    a = s / float(steps)
                    b = (s + 1) / float(steps)
                    d.line(((x0 + (x1 - x0) * a, y0 + (y1 - y0) * a),
                            (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)),
                           fill=0x00, width=1)
        for (px, py) in pts:
            d.rectangle((px - 1, py - 1, px + 1, py + 1), fill=0x00)

    for i in range(n):
        d.text((xs[i] - 8, y_of(tmax[i]) - 12), "%d" % tmax[i], font=f10,
               fill=0x00)
        d.text((xs[i] - 8, y_of(tmin[i]) + 3), "%d" % tmin[i], font=f10,
               fill=0x00)

    # ---------- 每日一行 ----------
    rows_top = HEADER_H + 74
    row_h = max(30, min(38, (FOOTER_Y - 6 - rows_top) // n))
    for i, day in enumerate(days):
        y = rows_top + i * row_h
        if i:
            _dotted_h(d, y - 2)
        d.text((5, y + 1), _md(day.get("date")), font=f12, fill=0x00)
        d.text((5, y + 16), _weekday_of(day.get("date")), font=f10, fill=0x00)

        icon = assets.image(str(day.get("icon_day") or "") + ".jpg")
        if icon is not None:
            try:
                small = icon.resize((26, 26), Image.LANCZOS).convert("1")
                img.paste(small, (48, y + 3))
            except Exception:
                pass
        else:
            d.text((50, y + 8), (day.get("text_day") or "?")[:2], font=f10,
                   fill=0x00)

        d.text((80, y + 1), (day.get("text_day") or "")[:4], font=f12,
               fill=0x00)
        d.text((80, y + 16), "%d~%d°" % (tmin[i], tmax[i]), font=f12,
               fill=0x00)

    # 页脚含和风天气署名：其开发者许可协议要求展示数据处注明来源
    _footer(d, "更新 %s · 和风天气" % _stamp(updated), assets)
    return img


# ==========================================================================
# 第 2 屏：大模型用量与余额
# ==========================================================================
def _mimo_payg(img, d, data, assets):
    f10 = _font(assets, 10)
    f12 = _font(assets, 12)
    f16 = _font(assets, 16)
    f20 = _font(assets, 20)

    balances = data.get("balances") or []
    b = balances[0] if balances else {}
    cur = str(b.get("currency") or "CNY")
    symbol = "¥" if cur.upper() in ("CNY", "RMB") else ""

    d.text((6, HEADER_H + 6), "可用余额", font=f12, fill=0x00)
    d.text((6, HEADER_H + 22), _money(b.get("total", 0.0), symbol),
           font=f20, fill=0x00)

    y = HEADER_H + 52
    for label, key in (("现金", "cash"), ("赠金", "gift"), ("授信", "credit")):
        d.text((6, y), label, font=f12, fill=0x00)
        _text_right(d, _money(b.get(key, 0.0), symbol), f12, SCREEN_W - 6, y)
        y += 16

    _dotted_h(d, y + 2)
    y += 8

    usage = data.get("usage") or {}
    days = list(usage.get("days") or [])
    totals = usage.get("totals") or {}
    d.text((6, y), "近 %d 天用量" % max(1, len(days)), font=f12, fill=0x00)
    y += 18
    d.text((6, y), "%s tokens" % _compact(totals.get("tokens", 0)),
           font=f16, fill=0x00)
    y += 22
    d.text((6, y), "请求 %s 次" % "{:,}".format(int(_num(
        totals.get("requests", 0)))), font=f12, fill=0x00)
    y += 16
    d.text((6, y), "消费 %s" % _money(totals.get("amount", 0.0), symbol),
           font=f12, fill=0x00)
    y += 20

    # 最近 7 天 token 柱状图
    recent = days[-7:]
    if recent:
        peak = max([_num(x.get("tokens")) for x in recent] + [1.0])
        base = min(FOOTER_Y - 20, y + 56)
        slot = (SCREEN_W - 12) / float(len(recent))
        bw = max(6, int(slot - 5))
        for i, day in enumerate(recent):
            v = _num(day.get("tokens"))
            h = int((base - y - 8) * (v / peak)) if peak else 0
            x = 6 + int(i * slot)
            d.rectangle((x, base - h, x + bw, base), fill=0x00)
            d.text((x, base + 2), _md(day.get("date"))[3:], font=f10,
                   fill=0x00)
        d.line((6, base, SCREEN_W - 6, base), fill=0x00, width=1)


def _mimo_plan(img, d, data, assets):
    f12 = _font(assets, 12)
    f20 = _font(assets, 20)

    code = str(data.get("plan_code") or "")
    if code:
        d.text((6, HEADER_H + 6), code[:20], font=f12, fill=0x00)

    d.text((6, HEADER_H + 26), "剩余积分", font=f12, fill=0x00)
    d.text((6, HEADER_H + 42), "{:,}".format(int(_num(
        data.get("remaining", 0)))), font=f20, fill=0x00)

    total = _num(data.get("total"), 0.0)
    used = _num(data.get("used"), 0.0)
    ratio = (used / total) if total > 0 else 0.0
    ratio = max(0.0, min(1.0, ratio))

    y = HEADER_H + 76
    d.rectangle((6, y, SCREEN_W - 7, y + 11), outline=0x00, width=1)
    if ratio > 0:
        d.rectangle((7, y + 1, 7 + int((SCREEN_W - 14) * ratio), y + 10),
                    fill=0x00)
    d.text((6, y + 16), "已用 %s / %s" % (_compact(used), _compact(total)),
           font=f12, fill=0x00)
    _text_right(d, "%d%%" % int(round(ratio * 100)), f12, SCREEN_W - 6,
                y + 16)

    y += 40
    ps = str(data.get("period_start") or "")[:10]
    pe = str(data.get("period_end") or "")[:10]
    if ps or pe:
        d.text((6, y), "周期 %s ~ %s" % (_md(ps), _md(pe)), font=f12,
               fill=0x00)
        y += 20
        # 周期时间进度（按自然日估算）
        try:
            d0 = datetime.date.fromisoformat(ps)
            d1 = datetime.date.fromisoformat(pe)
            today = datetime.date.today()
            span = max((d1 - d0).days, 1)
            passed = max(0, min(span, (today - d0).days))
            ratio2 = passed / float(span)
            d.rectangle((6, y, SCREEN_W - 7, y + 9), outline=0x00, width=1)
            if ratio2 > 0:
                d.rectangle((7, y + 1, 7 + int((SCREEN_W - 14) * ratio2),
                             y + 8), fill=0x00)
            d.text((6, y + 13), "本周期已过 %d 天" % passed, font=f12,
                   fill=0x00)
            _text_right(d, "%d%%" % int(round(ratio2 * 100)), f12,
                        SCREEN_W - 6, y + 13)
            y += 32
        except Exception:
            pass
    d.text((6, y), "自动续费：%s" % ("是" if data.get("auto_renew") else "否"),
           font=f12, fill=0x00)


def render_mimo_page(data, assets=None, title="大模型用量", updated=None):
    """data 为 core.mimo.query() 的返回值（sk- 按量 / tp- 套餐）。"""
    assets = assets if assets is not None else DB.Assets()
    img, d = _new_page()
    kind = (data or {}).get("kind")
    right = {"payg": "按量付费", "plan": "套餐积分"}.get(kind, "")
    _header(img, d, title, right, assets)

    if kind == "payg":
        _mimo_payg(img, d, data, assets)
    elif kind == "plan":
        _mimo_plan(img, d, data, assets)
    else:
        f = _font(assets, 14)
        d.text((10, SCREEN_H // 2 - 20), "尚未查询用量", font=f, fill=0x00)
        d.text((10, SCREEN_H // 2 + 2), "请在软件第 2 页查询", font=_font(
            assets, 12), fill=0x00)

    _footer(d, "更新 %s" % _stamp(updated), assets)
    return img


# ==========================================================================
# 自检（离线）
# ==========================================================================
def selftest():
    ok = True

    def check(cond, msg):
        nonlocal ok
        print(("[OK] " if cond else "[FAIL] ") + msg)
        ok = ok and bool(cond)

    assets = DB.Assets()
    payg = {
        "kind": "payg",
        "balances": [{"currency": "CNY", "cash": 500.5, "gift": 0.0,
                      "frozen": 0.0, "credit_limit": 0.0, "credit": 0.0,
                      "total": 500.5}],
        "usage": {"days": [{"date": "2026-12-0%d" % i, "tokens": i * 1000,
                            "amount": i * 0.5, "requests": i * 10}
                           for i in range(1, 8)],
                  "totals": {"tokens": 28000, "amount": 14.0,
                             "requests": 280}},
    }
    plan = {"kind": "plan", "plan_code": "TP-PRO", "period_start":
            "2026-12-01T00:00:00Z", "period_end": "2026-12-31T23:59:59Z",
            "total": 100000, "used": 42000, "remaining": 58000,
            "auto_renew": True}
    forecast = {"city": "苏州", "days": [
        {"date": "2026-12-0%d" % (9 + i), "text_day": "阴", "icon_day": "104",
         "temp_max": 9 + i, "temp_min": 3 + i} for i in range(5)]}

    for name, img in (("mimo/payg", render_mimo_page(payg, assets)),
                      ("mimo/plan", render_mimo_page(plan, assets)),
                      ("mimo/empty", render_mimo_page(None, assets)),
                      ("forecast", render_forecast_page(forecast, assets)),
                      ("forecast/empty", render_forecast_page(None, assets))):
        check(img.size == (SCREEN_W, SCREEN_H) and img.mode == "1",
              "%s 尺寸/模式 %s %s" % (name, img.size, img.mode))
        check(img.getbbox() is not None, "%s 非空白" % name)

    check(_compact(49199987655) == "49.2B", "大数压缩 %s"
          % _compact(49199987655))
    check(_md("2026-12-09") == "12/09", "日期缩写")
    check(_weekday_of("2026-12-09") == "周三", "星期 %s"
          % _weekday_of("2026-12-09"))
    print("SELFTEST", "PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    import sys
    from core.console import setup_console

    setup_console()
    sys.exit(0 if selftest() else 1)
