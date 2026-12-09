# -*- coding: utf-8 -*-
"""
天气数据获取（和风天气 QWeather API）。

合并自 UpdateWeather-局部刷新-封装版 的 get_weather_info()。
改进点：
  · 用标准库 urllib 替代 requests，减少一个第三方依赖
  · 完整的错误分类（配置缺失 / 网络失败 / API 返回错误码）
  · 结果缓存与限流，避免频繁调用耗尽免费额度
    （和风免费版每日请求次数有限，原代码每 30 分钟查一次）
  · 城市列表查询（随包附带 China-City-List-latest.csv）

⚠ API Key 与城市 ID 保存在本软件的 settings.ini 中，不外传。
"""

import csv
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# 和风天气 API 端点
API_NOW = "https://devapi.qweather.com/v7/weather/now"
API_3D = "https://devapi.qweather.com/v7/weather/3d"
API_7D = "https://devapi.qweather.com/v7/weather/7d"
# 备用域名（和风提供多个接入点，devapi 不可用时可换）
API_NOW_ALT = "https://api.qweather.com/v7/weather/now"
API_3D_ALT = "https://api.qweather.com/v7/weather/3d"
API_7D_ALT = "https://api.qweather.com/v7/weather/7d"

DEFAULT_TIMEOUT = 10.0
USER_AGENT = "HanwenHW75Console/1.0 (+https://github.com/peng-zhihui/HelloWord-Keyboard)"


class WeatherError(Exception):
    pass


class WeatherConfigError(WeatherError):
    """配置缺失或非法（未填 key / location）。"""


class WeatherNetworkError(WeatherError):
    """网络层失败（DNS、超时、连接被拒）。"""


class WeatherAPIError(WeatherError):
    """API 返回了业务错误码。"""

    def __init__(self, code, message=""):
        super().__init__("和风天气返回错误码 %s%s" % (code, ("：%s" % message) if message else ""))
        self.code = code
        self.message = message


# 和风天气常见错误码含义（便于给用户可操作的提示）
API_CODE_HINTS = {
    "200": "成功",
    "204": "请求成功，但查询的城市暂无数据",
    "400": "请求错误，请检查参数（城市 ID 或 key 格式）",
    "401": "认证失败，请检查 API Key 是否正确",
    "402": "超过访问次数或余额不足（免费额度已用尽）",
    "403": "无访问权限，请检查 Key 的权限设置",
    "404": "查询的数据不存在",
    "429": "超过限流阈值，请降低请求频率",
    "456": "请求的 API 服务不存在",
    "500": "服务端内部错误，请稍后重试",
}


# ==========================================================================
# 城市列表
# ==========================================================================
class CityList:
    """从随包的 China-City-List-latest.csv 查询城市 Location ID。"""

    def __init__(self, csv_path=None):
        if csv_path is None:
            # 素材在项目根目录 assets/weather/（本模块位于 core/）
            csv_path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "assets", "weather", "China-City-List-latest.csv")
        self.csv_path = csv_path
        self._rows = None
        self._lock = threading.Lock()

    @property
    def available(self):
        return os.path.exists(self.csv_path)

    def _load(self):
        with self._lock:
            if self._rows is not None:
                return self._rows
            rows = []
            # 和风的城市列表 CSV 是 UTF-8
            with open(self.csv_path, encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    rows.append(row)
            self._rows = rows
            return rows

    def __len__(self):
        if not self.available:
            return 0
        return len(self._load())

    def search(self, keyword, limit=40):
        """
        按中文名 / 英文名 / Location ID 模糊搜索。
        返回 [{id, name_zh, name_en, adm1, adm2, lat, lon}, ...]
        """
        if not self.available:
            return []
        kw = (keyword or "").strip().lower()
        out = []
        for r in self._load():
            name_zh = r.get("Location_Name_ZH", "") or ""
            name_en = r.get("Location_Name_EN", "") or ""
            lid = r.get("Location_ID", "") or ""
            adm1 = r.get("Adm1_Name_ZH", "") or ""
            adm2 = r.get("Adm2_Name_ZH", "") or ""
            if not kw:
                hit = True
            elif kw == lid.lower():
                hit = True
            else:
                hit = (kw in name_zh.lower() or kw in name_en.lower()
                       or kw in adm2.lower() or kw in adm1.lower())
            if hit:
                out.append({
                    "id": lid, "name_zh": name_zh, "name_en": name_en,
                    "adm1": adm1, "adm2": adm2,
                    "lat": r.get("Latitude", ""), "lon": r.get("Longitude", ""),
                })
            if len(out) >= limit:
                break
        return out

    def get_name(self, location_id):
        """按 ID 反查城市名，找不到返回 None。"""
        if not self.available:
            return None
        for r in self._load():
            if (r.get("Location_ID") or "") == str(location_id):
                adm2 = r.get("Adm2_Name_ZH", "") or ""
                name = r.get("Location_Name_ZH", "") or ""
                return ("%s %s" % (adm2, name)).strip() if adm2 and adm2 != name else name
        return None


# ==========================================================================
# 配置
# ==========================================================================
def default_settings_path():
    """settings.ini 与软件同目录（打包运行时 = exe 同目录，可持久写入）。"""
    from . import paths
    paths.migrate("settings.ini")      # 打包首启：把随 exe 带的配置复制出来
    return paths.writable("settings.ini")


def read_config(path=None):
    """读取 [weather] 段，返回 {key, location, city_name}。"""
    import configparser
    path = path or default_settings_path()
    cp = configparser.ConfigParser()
    if os.path.exists(path):
        cp.read(path, encoding="utf-8")
    sec = "weather"
    if not cp.has_section(sec):
        return {"key": "", "location": "", "city_name": "", "path": path, "exists": False}
    return {
        "key": cp.get(sec, "key", fallback="").strip(),
        "location": cp.get(sec, "location", fallback="").strip(),
        "city_name": cp.get(sec, "city_name", fallback="").strip(),
        "path": path,
        "exists": True,
    }


def write_config(key=None, location=None, city_name=None, path=None):
    """写入 [weather] 段，只更新传入的字段。"""
    import configparser
    path = path or default_settings_path()
    cp = configparser.ConfigParser()
    if os.path.exists(path):
        cp.read(path, encoding="utf-8")
    sec = "weather"
    if not cp.has_section(sec):
        cp.add_section(sec)
    if key is not None:
        cp.set(sec, "key", str(key).strip())
    if location is not None:
        cp.set(sec, "location", str(location).strip())
    if city_name is not None:
        cp.set(sec, "city_name", str(city_name).strip())
    with open(path, "w", encoding="utf-8") as f:
        cp.write(f)
    return path


def migrate_legacy_config(legacy_ini, path=None):
    """
    从原天气软件的 config.ini 迁移 key / location。
    原文件格式：
        [DEFAULT]
        key = xxxx
        location = 101010100
    """
    if not legacy_ini or not os.path.exists(legacy_ini):
        return None
    import configparser
    cp = configparser.ConfigParser()
    cp.read(legacy_ini, encoding="utf-8")
    sec = cp.sections()[0] if cp.sections() else "DEFAULT"
    try:
        key = cp.get(sec, "key", fallback="").strip()
        loc = cp.get(sec, "location", fallback="").strip()
    except Exception:
        return None
    if not key and not loc:
        return None
    cities = CityList()
    name = cities.get_name(loc) or ""
    write_config(key=key or None, location=loc or None, city_name=name or None, path=path)
    return {"key": key, "location": loc, "city_name": name}


# ==========================================================================
# HTTP 请求
# ==========================================================================
def _decompress_body(raw, content_encoding=None):
    """
    解压响应体。

    ⚠ 和风天气的服务端会**无视** `Accept-Encoding: identity` 强制返回 gzip
      （实测响应以 1f 8b 08 开头）。requests 会自动解压，所以原软件没暴露这个
      问题；改用标准库 urllib 后必须自行处理，否则 JSON 解析必然失败。
    同时兼容 deflate 与未压缩的情况。
    """
    enc = (content_encoding or "").strip().lower()
    # 按魔数判断，不完全信任 Content-Encoding 头
    if raw[:2] == b"\x1f\x8b" or enc == "gzip":
        import gzip as _gzip
        try:
            return _gzip.decompress(raw)
        except Exception:
            # 退化到 zlib 宽松模式（容忍缺失头部）
            import zlib
            try:
                return zlib.decompress(raw, 16 + zlib.MAX_WBITS)
            except Exception:
                pass
    if raw[:2] == b"\x78\x01" or raw[:2] == b"\x78\x9c" or raw[:2] == b"\x78\xda" \
            or enc in ("deflate",):
        import zlib
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                return zlib.decompress(raw, wbits)
            except Exception:
                continue
    if enc == "br":
        try:
            import brotli  # 可选依赖，未安装则忽略
            return brotli.decompress(raw)
        except Exception:
            pass

    # 最后兜底：raw deflate（无 zlib 头）没有魔数字节，无法可靠识别。
    # 只有在「首字节明显不是 JSON/文本起始字符」时才尝试，
    # 避免把正常的未压缩 JSON 误当成压缩数据破坏掉。
    if raw and raw[0] not in _PLAIN_TEXT_FIRST_BYTES:
        import zlib
        try:
            out = zlib.decompress(raw, -zlib.MAX_WBITS)
            if out:
                return out
        except Exception:
            pass
    return raw


# JSON / XML / 纯文本响应的常见首字节，命中即认为未压缩，不做兜底解压
_PLAIN_TEXT_FIRST_BYTES = frozenset(
    list(b"{}[]\"'<0123456789") + list(b" \t\r\n") + list(b"tfn")  # true/false/null
)


def _http_get_json(url, params, timeout=DEFAULT_TIMEOUT):
    qs = urllib.parse.urlencode(params)
    full = url + ("&" if "?" in url else "?") + qs
    req = urllib.request.Request(full, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        # 声明接受 gzip：服务端本来就会强制返回 gzip，如实声明更稳妥
        "Accept-Encoding": "gzip, deflate",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            enc = resp.headers.get("Content-Encoding") if resp.headers else None
    except urllib.error.HTTPError as e:
        body = ""
        try:
            ebody = e.read()
            ebody = _decompress_body(ebody, e.headers.get("Content-Encoding")
                                     if e.headers else None)
            body = ebody.decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise WeatherAPIError(str(e.code), body) from e
    except urllib.error.URLError as e:
        raise WeatherNetworkError("网络请求失败：%s" % getattr(e, "reason", e)) from e
    except Exception as e:
        raise WeatherNetworkError("网络请求失败：%s: %s" % (type(e).__name__, e)) from e

    raw = _decompress_body(raw, enc)
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise WeatherAPIError("parse", "响应不是合法 JSON：%s（原始 %d 字节，"
                                       "前 16 字节 %s）"
                                       % (e, len(raw), raw[:16].hex())) from e


def _check_code(payload, what):
    code = str(payload.get("code", ""))
    if code != "200":
        hint = API_CODE_HINTS.get(code, "")
        raise WeatherAPIError(code, ("%s（%s）" % (what, hint)) if hint else what)
    return code


# ==========================================================================
# 主接口
# ==========================================================================
def fetch_weather(key=None, location=None, timeout=DEFAULT_TIMEOUT, use_alt=False):
    """
    获取天气信息，返回与原软件兼容的 dict，并补充若干字段：

        today, tempmin, tempmax, tempnow,
        textDay, textNight, iconDay, iconNight,
        humidity, windDir, windScale, feelsLike, obsTime, updateTime, city

    key/location 为空时自动从 settings.ini 读取。
    """
    if key is None or location is None:
        cfg = read_config()
        key = key if key is not None else cfg["key"]
        location = location if location is not None else cfg["location"]

    key = (key or "").strip()
    location = (location or "").strip()
    if not key:
        raise WeatherConfigError("尚未配置和风天气 API Key。\n"
                                 "请到 https://dev.qweather.com/ 免费注册获取，"
                                 "然后在「仪表盘」页填入。")
    if not location:
        raise WeatherConfigError("尚未配置城市 Location ID。\n"
                                 "可在「仪表盘」页搜索城市名自动填入。")

    params = {"key": key, "location": location, "language": "zh", "unit": "m"}
    url3 = API_3D_ALT if use_alt else API_3D
    urlnow = API_NOW_ALT if use_alt else API_NOW

    last_err = None
    for attempt in range(2):
        try:
            daily = _http_get_json(url3, params, timeout=timeout)
            _check_code(daily, "3 天预报接口")
            now = _http_get_json(urlnow, params, timeout=timeout)
            _check_code(now, "实时天气接口")
            break
        except WeatherAPIError as e:
            # 4xx 配置类错误换域名也没用，直接抛出
            if e.code.isdigit() and 400 <= int(e.code) < 500:
                raise
            last_err = e
            if attempt == 0:
                url3, urlnow = API_3D_ALT, API_NOW_ALT
                continue
            raise
        except WeatherNetworkError as e:
            last_err = e
            if attempt == 0:
                url3, urlnow = API_3D_ALT, API_NOW_ALT
                continue
            raise
    else:
        raise last_err or WeatherError("天气请求失败")

    try:
        d0 = daily["daily"][0]
        n = now["now"]
    except (KeyError, IndexError, TypeError) as e:
        raise WeatherAPIError("shape", "响应结构异常，缺少字段：%s" % e)

    info = {
        # 与原软件完全兼容的字段名
        "today": d0.get("fxDate", ""),
        "tempmin": str(d0.get("tempMin", "")),
        "tempmax": str(d0.get("tempMax", "")),
        "tempnow": str(n.get("temp", "")),
        "textDay": d0.get("textDay", ""),
        "textNight": d0.get("textNight", ""),
        "iconDay": str(d0.get("iconDay", "")),
        "iconNight": str(d0.get("iconNight", "")),
        # 补充字段（仪表盘增强显示用）
        "humidity": n.get("humidity", ""),
        "windDir": n.get("windDir", ""),
        "windScale": n.get("windScale", ""),
        "feelsLike": n.get("feelsLike", ""),
        "text_now": n.get("text", ""),
        "obsTime": n.get("obsTime", ""),
        "updateTime": now.get("updateTime", ""),
        # 未来两天（可选显示）
        "day1": daily["daily"][1] if len(daily.get("daily", [])) > 1 else {},
        "day2": daily["daily"][2] if len(daily.get("daily", [])) > 2 else {},
    }
    cities = CityList()
    info["city"] = cities.get_name(location) or location
    info["location"] = location
    return info


class WeatherCache:
    """
    带最小间隔的缓存包装。

    和风免费额度有限，原软件每 30 分钟查一次是合理的。
    这里额外保证：即使 UI 频繁触发刷新，也不会突破 min_interval。
    """

    def __init__(self, min_interval=60.0):
        self.min_interval = min_interval
        self._data = None
        self._fetched_at = 0.0
        self._error = None
        self._lock = threading.Lock()

    @property
    def data(self):
        return self._data

    @property
    def error(self):
        return self._error

    @property
    def fetched_at(self):
        return self._fetched_at

    @property
    def age(self):
        return (time.time() - self._fetched_at) if self._fetched_at else None

    def fresh(self):
        return self._data is not None and self.age is not None and self.age < self.min_interval

    def get(self, force=False, **kwargs):
        """返回 (data, from_cache)。失败抛 WeatherError。"""
        with self._lock:
            if not force and self.fresh():
                return self._data, True
        data = fetch_weather(**kwargs)
        with self._lock:
            self._data = data
            self._fetched_at = time.time()
            self._error = None
        return data, False

    def note_error(self, err):
        with self._lock:
            self._error = str(err)


# ==========================================================================
# 未来多天预报（墨水屏第 3 屏用）
# ==========================================================================
def parse_forecast(payload, days=5):
    """解析 /v7/weather/{days}d 响应 → 每日记录列表（按日期升序）。

    每条记录：
        date（YYYY-MM-DD）、text_day / text_night、icon_day / icon_night、
        temp_max / temp_min（字符串）、wind_dir、wind_scale、humidity、precip
    """
    if not isinstance(payload, dict):
        raise WeatherAPIError("shape", "预报响应不是对象")
    daily = payload.get("daily")
    if not isinstance(daily, list) or not daily:
        raise WeatherAPIError("shape", "预报响应结构异常（缺少 daily）")
    try:
        want = max(1, int(days))
    except (TypeError, ValueError):
        want = 5
    out = []
    for d in daily[:want]:
        if not isinstance(d, dict):
            continue
        out.append({
            "date": str(d.get("fxDate") or ""),
            "text_day": str(d.get("textDay") or ""),
            "text_night": str(d.get("textNight") or ""),
            "icon_day": str(d.get("iconDay") or ""),
            "icon_night": str(d.get("iconNight") or ""),
            "temp_max": str(d.get("tempMax") or ""),
            "temp_min": str(d.get("tempMin") or ""),
            "wind_dir": str(d.get("windDirDay") or ""),
            "wind_scale": str(d.get("windScaleDay") or ""),
            "humidity": str(d.get("humidity") or ""),
            "precip": str(d.get("precip") or ""),
        })
    if not out:
        raise WeatherAPIError("shape", "预报响应里没有可用的每日记录")
    return out


def fetch_forecast(key=None, location=None, days=5, timeout=DEFAULT_TIMEOUT,
                   use_alt=False):
    """获取未来 N 天预报（默认 5 天）。

    和风免费开发版支持 /v7/weather/7d；先请求 7d 取前 N 天，
    失败（403/404 等）时回退 3d，保证至少能显示 3 天。
    返回 {"days": [...], "city", "location", "updateTime", "source"}。
    """
    if key is None or location is None:
        cfg = read_config()
        key = key if key is not None else cfg["key"]
        location = location if location is not None else cfg["location"]

    key = (key or "").strip()
    location = (location or "").strip()
    if not key:
        raise WeatherConfigError("尚未配置和风天气 API Key。\n"
                                 "请到 https://dev.qweather.com/ 免费注册获取，"
                                 "然后在「仪表盘」页填入。")
    if not location:
        raise WeatherConfigError("尚未配置城市 Location ID。\n"
                                 "可在「仪表盘」页搜索城市名自动填入。")

    params = {"key": key, "location": location, "language": "zh", "unit": "m"}

    def _try(url):
        payload = _http_get_json(url, params, timeout=timeout)
        _check_code(payload, "多天预报接口")
        return payload

    urls = [API_7D_ALT if use_alt else API_7D,
            API_7D_ALT if not use_alt else API_7D]
    last_err = None
    payload = None
    source = "7d"
    for url in urls:
        try:
            payload = _try(url)
            break
        except WeatherAPIError as e:
            # 4xx 里 403/404 可能是该 Key 无 7d 权限 → 试备用域名后再回退 3d
            last_err = e
            if e.code.isdigit() and 400 <= int(e.code) < 500 and e.code not in ("403", "404"):
                raise
        except WeatherNetworkError as e:
            last_err = e
    if payload is None:
        try:
            payload = _try(API_3D_ALT if use_alt else API_3D)
            source = "3d"
        except (WeatherAPIError, WeatherNetworkError) as e:
            raise last_err or e

    out = parse_forecast(payload, days=days)
    cities = CityList()
    return {
        "days": out,
        "city": cities.get_name(location) or location,
        "location": location,
        "updateTime": str(payload.get("updateTime") or ""),
        "source": source,
    }


class ForecastCache:
    """多天预报缓存（默认 30 分钟最小间隔，避免耗尽免费额度）。"""

    def __init__(self, min_interval=1800.0):
        self.min_interval = min_interval
        self._data = None
        self._fetched_at = 0.0
        self._error = None
        self._lock = threading.Lock()

    @property
    def data(self):
        return self._data

    @property
    def error(self):
        return self._error

    @property
    def fetched_at(self):
        return self._fetched_at

    @property
    def age(self):
        return (time.time() - self._fetched_at) if self._fetched_at else None

    def fresh(self):
        return (self._data is not None and self.age is not None
                and self.age < self.min_interval)

    def get(self, force=False, **kwargs):
        """返回 (data, from_cache)。失败抛 WeatherError。"""
        with self._lock:
            if not force and self.fresh():
                return self._data, True
        data = fetch_forecast(**kwargs)
        with self._lock:
            self._data = data
            self._fetched_at = time.time()
            self._error = None
        return data, False

    def note_error(self, err):
        with self._lock:
            self._error = str(err)


# ==========================================================================
# 自检
# ==========================================================================
def selftest():
    """离线自检：不联网，验证配置读写、城市查询、错误分类、缓存逻辑。"""
    ok = True
    notes = []

    def fail(m):
        nonlocal ok
        ok = False
        notes.append("FAIL: " + m)

    # 1. 城市列表
    cities = CityList()
    if not cities.available:
        fail("城市列表 CSV 未随包提供")
    else:
        n = len(cities)
        if n < 3000:
            fail("城市列表条目异常少: %d" % n)
        hits = cities.search("苏州")
        if not hits:
            fail("搜索『苏州』无结果")
        else:
            notes.append("城市列表 %d 条，搜索『苏州』得 %d 项（首项 %s %s）"
                         % (n, len(hits), hits[0]["id"], hits[0]["name_zh"]))
        byid = cities.search("101190401")
        if not byid:
            notes.append("⚠ 按 ID 精确查询未命中（测试 ID 101190401）")
        nm = cities.get_name("101010100")
        if nm != "北京" and not (nm or "").endswith("北京"):
            notes.append("⚠ 101010100 反查得到 %r" % nm)
        else:
            notes.append("ID 反查正常：101010100 -> %s" % nm)

    # 2. 配置读写往返（写到临时文件，不碰真实 settings.ini）
    import tempfile
    tmp = os.path.join(tempfile.gettempdir(), "hwc_weather_test_%d.ini" % os.getpid())
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
        c0 = read_config(tmp)
        if c0["key"] != "" or c0["exists"]:
            fail("空配置读取异常")
        write_config(key="TESTKEY123", location="101010100", city_name="北京", path=tmp)
        c1 = read_config(tmp)
        if c1["key"] != "TESTKEY123" or c1["location"] != "101010100":
            fail("配置读写往返失败: %r" % c1)
        else:
            notes.append("settings.ini 读写往返正常")
        # 只更新单字段，其它保留
        write_config(location="101010100", path=tmp)
        c2 = read_config(tmp)
        if c2["key"] != "TESTKEY123" or c2["location"] != "101010100":
            fail("单字段更新破坏了其它字段: %r" % c2)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass

    # 3. 缺配置时的错误类型
    for kwargs, expect in [({"key": "", "location": "101010100"}, WeatherConfigError),
                           ({"key": "K", "location": ""}, WeatherConfigError)]:
        try:
            fetch_weather(**kwargs)
            fail("缺配置未被拒绝: %r" % kwargs)
        except WeatherConfigError:
            pass
        except Exception as e:
            fail("缺配置抛了非预期异常 %s" % type(e).__name__)
    notes.append("缺 key / location 时正确抛 WeatherConfigError")

    # 4. 错误码提示表
    if API_CODE_HINTS.get("402", "").find("额度") < 0:
        fail("402 提示缺失")
    if API_CODE_HINTS.get("401", "").find("Key") < 0:
        fail("401 提示缺失")
    notes.append("API 错误码提示表覆盖 %d 项" % len(API_CODE_HINTS))

    # 5. 缓存逻辑（用假 fetch 替换，不联网）
    # ⚠ 必须定位「当前实际执行」的模块对象：
    #   `python -m core.weather` 时本文件以 __main__ 执行，
    #   `import core.weather as W` 会导入一份新拷贝，补丁打上去无效。
    this = sys.modules[__name__]
    calls = {"n": 0}
    orig = this.fetch_weather

    def fake_fetch(**kw):
        calls["n"] += 1
        return {"tempnow": "2%d" % calls["n"], "iconDay": "100"}

    try:
        this.fetch_weather = fake_fetch
        cache = WeatherCache(min_interval=60)
        d1, from1 = cache.get()
        d2, from2 = cache.get()
        d3, from3 = cache.get(force=True)
        if calls["n"] != 2:
            fail("缓存未按预期工作，实际请求 %d 次" % calls["n"])
        if from1 or not from2 or from3:
            fail("缓存命中标志错误: %r %r %r" % (from1, from2, from3))
        if d1["tempnow"] != "21" or d2["tempnow"] != "21" or d3["tempnow"] != "22":
            fail("缓存数据错误: %r %r %r" % (d1, d2, d3))
        notes.append("缓存生效：60s 内重复读取不再联网，force 可强制刷新")
    finally:
        this.fetch_weather = orig

    # 6. 响应解压（和风服务端会强制返回 gzip，必须能解）
    import gzip as _gzip
    import zlib as _zlib
    sample = json.dumps({"code": "200", "now": {"temp": "21", "text": "阴"}}).encode("utf-8")

    def _raw_deflate(data):
        # raw deflate（无 zlib 头）：compress 与 flush 必须来自同一个 compressobj
        co = _zlib.compressobj(9, _zlib.DEFLATED, -_zlib.MAX_WBITS)
        return co.compress(data) + co.flush()

    cases = [
        ("gzip", _gzip.compress(sample)),
        ("deflate", _zlib.compress(sample)),
        ("deflate-raw", _raw_deflate(sample)),
        ("identity", sample),
    ]
    for name, blob in cases:
        out = _decompress_body(blob)
        if out != sample:
            fail("解压 %s 失败" % name)
    # 声明了 Content-Encoding 但实际未压缩，也应正常返回
    if _decompress_body(sample, "gzip") != sample:
        fail("未压缩数据 + gzip 头时处理异常")
    # 头部声明缺失但内容是 gzip（和风真实行为）
    if _decompress_body(_gzip.compress(sample), None) != sample:
        fail("无头部 gzip 未按魔数识别")
    # 头部声明缺失但内容是 raw deflate
    if _decompress_body(_raw_deflate(sample), None) != sample:
        fail("无头部 raw deflate 未能解压")
    notes.append("响应解压正常：gzip / deflate / raw-deflate / 未压缩"
                 "（按魔数识别，不依赖响应头）")

    return ok, notes


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    passed, notes = selftest()
    for n in notes:
        print("  -", n)
    print("weather selftest:", "PASS" if passed else "FAIL")
