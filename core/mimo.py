# -*- coding: utf-8 -*-
"""小米 MiMo 开放平台：Token 用量与余额查询。

按 API Key 前缀自动分流（官方要求两种 Key **不可混用**）：
    tp- / ttp-   Token Plan 套餐 → GET /v1/platform/token_plan
    sk-          按量付费        → GET /v1/platform/balance      （余额）
                                 + GET /v1/platform/usage/daily   （token 用量）

端点与响应字段依据 mimo.mi.com 官方文档核实（2026-11 版）：
    · token_plan:  plan_code、period.{start_at,end_at}（UTC）、
                   quota.{total_credits,used_credits,remaining_credits}、auto_renew
    · balance:     is_available、balance_infos[].{currency, cash_balance,
                   gift_balance, frozen_balance, credit_limit,
                   credit_available, total_available}
                   （total_available = 现金 + 赠金 + 可用授信，已加回冻结部分）
    · usage/daily: data[].{date, resource_type, name, consumed_amount,
                   request_count, total_tokens}（total_tokens 仅 model 记录）

usage/daily 限制：最早可查 2026-09-01；区间跨度 ≤31 天；闭区间；
      end_date 晚于今天时按已有数据返回；区间无交集返回空列表不报错。

鉴权：`Authorization: Bearer <key>` 与 `api-key: <key>` 皆可（本模块两头齐发）。

⚠ API Key 保存在本软件的 settings.ini [mimo] 段，仅本机使用、不外传。
"""
import datetime
import json
import os
import urllib.error
import urllib.parse
import urllib.request

# 端点（官方文档；Token Plan 国内集群）
API_TOKEN_PLAN = "https://token-plan-cn.xiaomimimo.com/v1/platform/token_plan"
API_BALANCE = "https://api.xiaomimimo.com/v1/platform/balance"
API_USAGE_DAILY = "https://api.xiaomimimo.com/v1/platform/usage/daily"

DEFAULT_TIMEOUT = 15.0
USER_AGENT = "HanwenHW75Console/1.0"

# usage/daily 可查询的最早日期（官方限制）
EARLIEST_DATE = datetime.date(2026, 9, 1)
# 单次查询最大跨度（官方限制 ≤31 天）
MAX_SPAN_DAYS = 31


class MimoError(Exception):
    """MiMo 查询相关错误的基类。"""


class MimoConfigError(MimoError):
    """配置缺失或 Key 格式无法识别。"""


class MimoNetworkError(MimoError):
    """网络层失败（DNS、超时、连接被拒）。"""


class MimoAPIError(MimoError):
    """API 返回了业务错误（HTTP 4xx/5xx 或响应结构异常）。"""

    def __init__(self, code, message=""):
        super().__init__("MiMo 接口错误 %s%s"
                         % (code, ("：%s" % message) if message else ""))
        self.code = code
        self.message = message


# 常见 HTTP 状态的可操作提示
HTTP_HINTS = {
    401: "鉴权失败，请检查 API Key 是否正确",
    402: "余额不足，请先到控制台充值",
    403: "无权限访问该接口（Key 类型与接口是否匹配？两种 Key 不可混用）",
    429: "请求过于频繁，请稍后再试",
}


# ==========================================================================
# 配置（settings.ini [mimo] 段）
# ==========================================================================
def default_settings_path():
    """settings.ini 与软件同目录（打包运行时 = exe 同目录，可持久写入）。"""
    from . import paths
    paths.migrate("settings.ini")
    return paths.writable("settings.ini")


def read_config(path=None):
    """读取 [mimo] 段，返回 {key, path, exists}。"""
    import configparser
    path = path or default_settings_path()
    cp = configparser.ConfigParser()
    if os.path.exists(path):
        cp.read(path, encoding="utf-8")
    sec = "mimo"
    if not cp.has_section(sec):
        return {"key": "", "path": path, "exists": False}
    return {"key": cp.get(sec, "key", fallback="").strip(),
            "path": path, "exists": True}


def write_config(key=None, path=None):
    """写入 [mimo] 段，只更新传入的字段（key=None 保留原值）。"""
    import configparser
    path = path or default_settings_path()
    cp = configparser.ConfigParser()
    if os.path.exists(path):
        cp.read(path, encoding="utf-8")
    sec = "mimo"
    if not cp.has_section(sec):
        cp.add_section(sec)
    if key is not None:
        cp.set(sec, "key", str(key).strip())
    with open(path, "w", encoding="utf-8") as f:
        cp.write(f)
    return path


# ==========================================================================
# Key 分类
# ==========================================================================
def classify_key(key):
    """按前缀识别 Key 类型：'plan'（tp-/ttp-）、'payg'（sk-）、None（无法识别）。

    官方硬性要求两种 Key 不可混用，因此这里必须先分流再选端点。
    """
    k = (key or "").strip().lower()
    if k.startswith("tp-") or k.startswith("ttp-"):
        return "plan"
    if k.startswith("sk-"):
        return "payg"
    return None


def key_kind_name(kind):
    return {"plan": "Token Plan 套餐", "payg": "按量付费"}.get(kind, "未知类型")


# ==========================================================================
# HTTP
# ==========================================================================
def _http_get_json(url, params=None, key="", timeout=DEFAULT_TIMEOUT):
    """GET + Bearer/api-key 双鉴权头，返回解析后的 dict。"""
    if params:
        qs = urllib.parse.urlencode(params)
        url = url + ("&" if "?" in url else "?") + qs
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        # 不声明压缩：MiMo 为标准 API，未声明即返回明文，省去解压分支
        "Authorization": "Bearer %s" % key,
        "api-key": key,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        hint = HTTP_HINTS.get(e.code, "")
        raise MimoAPIError(str(e.code),
                           ("%s（%s）" % (body, hint)) if hint else body) from e
    except urllib.error.URLError as e:
        raise MimoNetworkError("网络请求失败：%s"
                               % getattr(e, "reason", e)) from e
    except Exception as e:
        raise MimoNetworkError("网络请求失败：%s: %s"
                               % (type(e).__name__, e)) from e

    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise MimoAPIError("parse", "响应不是合法 JSON：%s（前 16 字节 %s）"
                           % (e, raw[:16].hex())) from e


# ==========================================================================
# 响应解析（纯函数，便于离线自检）
# ==========================================================================
def _num(v, default=0.0):
    """金额/积分为字符串（6 位或 2 位小数），容错转 float。"""
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def parse_token_plan(payload):
    """解析 token_plan 响应 → dict。结构异常抛 MimoAPIError。"""
    if not isinstance(payload, dict) or not payload.get("quota"):
        raise MimoAPIError("shape", "token_plan 响应结构异常（缺少 quota）")
    q = payload["quota"]
    period = payload.get("period") or {}
    return {
        "kind": "plan",
        "plan_code": str(payload.get("plan_code") or ""),
        "period_start": str(period.get("start_at") or ""),
        "period_end": str(period.get("end_at") or ""),
        "total": _int(q.get("total_credits")),
        "used": _int(q.get("used_credits")),
        "remaining": _int(q.get("remaining_credits")),
        "auto_renew": bool(payload.get("auto_renew")),
    }


def parse_balance(payload):
    """解析 balance 响应 → {is_available, balances:[...]}。"""
    if not isinstance(payload, dict) or "balance_infos" not in payload:
        raise MimoAPIError("shape", "balance 响应结构异常（缺少 balance_infos）")
    out = []
    for info in payload.get("balance_infos") or []:
        if not isinstance(info, dict):
            continue
        out.append({
            "currency": str(info.get("currency") or "CNY"),
            "cash": _num(info.get("cash_balance")),
            "gift": _num(info.get("gift_balance")),
            "frozen": _num(info.get("frozen_balance")),
            "credit_limit": _num(info.get("credit_limit")),
            "credit": _num(info.get("credit_available")),
            # 官方定义：现金 + 赠金 + 可用授信（已加回冻结部分）
            "total": _num(info.get("total_available")),
        })
    if not out:
        raise MimoAPIError("shape", "balance 响应里没有可用的余额记录")
    return {"is_available": payload.get("is_available", True),
            "balances": out}


def parse_usage_daily(payload):
    """解析 usage/daily 响应 → {days:[...], totals:{...}}。

    token 只累计 model 记录（plugin 记录无 total_tokens 字段）；
    金额与请求数按全部记录累加（都是实际消费）。
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("data"),
                                                        list):
        raise MimoAPIError("shape", "usage/daily 响应结构异常（缺少 data）")
    by_day = {}
    totals = {"tokens": 0, "amount": 0.0, "requests": 0}
    for row in payload["data"]:
        if not isinstance(row, dict):
            continue
        date = str(row.get("date") or "")
        d = by_day.setdefault(date, {"date": date, "tokens": 0,
                                     "amount": 0.0, "requests": 0})
        amount = _num(row.get("consumed_amount"))
        reqs = _int(row.get("request_count"))
        d["amount"] += amount
        d["requests"] += reqs
        totals["amount"] += amount
        totals["requests"] += reqs
        if str(row.get("resource_type") or "") == "model":
            tok = _int(row.get("total_tokens"))
            d["tokens"] += tok
            totals["tokens"] += tok
    days = [by_day[k] for k in sorted(by_day)]
    return {"days": days, "totals": totals}


# ==========================================================================
# 日期范围（usage/daily 的官方限制）
# ==========================================================================
def usage_date_range(days=7, today=None):
    """计算 usage/daily 查询区间 (start, end)。

    · 跨度截到 ≤31 天（官方限制）
    · start 不早于 2026-09-01（官方最早可查日）
    · end 取今天（UTC 自然日）；end 超今天服务端按已有数据返回
    """
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    days = max(1, min(int(days), MAX_SPAN_DAYS))
    start = today - datetime.timedelta(days=days - 1)
    if start < EARLIEST_DATE:
        start = EARLIEST_DATE
    if start > today:
        start = today
    return (start.isoformat(), today.isoformat())


# ==========================================================================
# 主接口
# ==========================================================================
def fetch_token_plan(key, timeout=DEFAULT_TIMEOUT):
    """Token Plan 套餐余量（需 tp-/ttp- Key）。"""
    payload = _http_get_json(API_TOKEN_PLAN, key=key, timeout=timeout)
    return parse_token_plan(payload)


def fetch_balance(key, timeout=DEFAULT_TIMEOUT):
    """按量付费余额（需 sk- Key）。"""
    payload = _http_get_json(API_BALANCE, key=key, timeout=timeout)
    return parse_balance(payload)


def fetch_usage_daily(key, days=7, timeout=DEFAULT_TIMEOUT):
    """按量付费日用量（需 sk- Key）。days 截到 1..31。"""
    start, end = usage_date_range(days)
    payload = _http_get_json(
        API_USAGE_DAILY, params={"start_date": start, "end_date": end},
        key=key, timeout=timeout)
    out = parse_usage_daily(payload)
    out["start_date"] = start
    out["end_date"] = end
    return out


def query(key=None, days=7, timeout=DEFAULT_TIMEOUT):
    """统一查询入口。key 为空时从 settings.ini 读取。

    返回：
        tp-/ttp- Key → {kind:"plan", plan_code, period_*, total, used,
                        remaining, auto_renew}
        sk- Key      → {kind:"payg", is_available, balances:[...],
                        usage:{days, totals, start_date, end_date}}
    失败抛 MimoError 子类。
    """
    if not key:
        key = read_config()["key"]
    key = (key or "").strip()
    if not key:
        raise MimoConfigError(
            "尚未配置 MiMo API Key。\n"
            "到 https://platform.xiaomimimo.com/console/api-keys 创建：\n"
            "  sk-… 按量付费（余额 + token 用量）\n"
            "  tp-… Token Plan 套餐积分\n"
            "两种 Key 不可混用，然后在仪表盘第 2 页填入。")
    kind = classify_key(key)
    if kind is None:
        raise MimoConfigError(
            "无法识别的 Key 格式（应以 tp- / ttp- / sk- 开头）。\n"
            "请核对后重新粘贴。")
    if kind == "plan":
        return fetch_token_plan(key, timeout=timeout)
    return {
        "kind": "payg",
        "is_available": True,
        "balances": fetch_balance(key, timeout=timeout)["balances"],
        "usage": fetch_usage_daily(key, days=days, timeout=timeout),
    }


# ==========================================================================
# 自检（离线，不联网）
# ==========================================================================
def selftest():
    ok = True
    notes = []

    def fail(m):
        nonlocal ok
        ok = False
        notes.append("FAIL: " + m)

    # 1. Key 分类（两种 Key 不可混用，必须先分流）
    for k, want in [("tp-abc", "plan"), ("TP-ABC", "plan"),
                    ("ttp-team", "plan"), ("sk-xyz", "payg"),
                    ("sk-", "payg"), ("", None), ("  ", None),
                    ("qweather-key", None), ("Bearer sk-x", None)]:
        got = classify_key(k)
        if got != want:
            fail("classify_key(%r) = %r，应为 %r" % (k, got, want))
    notes.append("Key 前缀分流正常：tp-/ttp- → 套餐，sk- → 按量，其余拒绝")

    # 2. 配置读写往返（写临时文件，不碰真实 settings.ini）
    import tempfile
    tmp = os.path.join(tempfile.gettempdir(),
                       "hwc_mimo_test_%d.ini" % os.getpid())
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
        c0 = read_config(tmp)
        if c0["key"] != "" or c0["exists"]:
            fail("空配置读取异常: %r" % c0)
        write_config(key="sk-test123", path=tmp)
        c1 = read_config(tmp)
        if c1["key"] != "sk-test123":
            fail("配置读写往返失败: %r" % c1)
        # 写 [weather] 段不应破坏 [mimo] 段（同一 settings.ini 共存）
        import configparser
        cp = configparser.ConfigParser()
        cp.read(tmp, encoding="utf-8")
        cp.add_section("weather")
        cp.set("weather", "key", "QW")
        with open(tmp, "w", encoding="utf-8") as f:
            cp.write(f)
        if read_config(tmp)["key"] != "sk-test123":
            fail("与 weather 段共存时 mimo key 被破坏")
        notes.append("settings.ini [mimo] 段读写正常，与 [weather] 段共存")
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass

    # 3. token_plan 解析
    plan = parse_token_plan({
        "object": "token_plan", "plan_code": "lite",
        "period": {"start_at": "2026-12-01 00:00:00",
                   "end_at": "2026-12-31 23:59:59"},
        "quota": {"total_credits": 49200000000, "used_credits": 12345,
                  "remaining_credits": 49199987655},
        "auto_renew": True})
    if plan["kind"] != "plan" or plan["remaining"] != 49199987655:
        fail("token_plan 解析错误: %r" % plan)
    if plan["plan_code"] != "lite" or not plan["auto_renew"]:
        fail("token_plan 字段缺失: %r" % plan)
    try:
        parse_token_plan({"object": "token_plan"})
        fail("缺 quota 未被拒绝")
    except MimoAPIError:
        pass
    notes.append("token_plan 解析正常（积分/周期/套餐标识/自动续费）")

    # 4. balance 解析（字符串金额 → float）
    bal = parse_balance({
        "object": "balance", "is_available": True,
        "balance_infos": [{
            "currency": "CNY", "cash_balance": "100.50",
            "gift_balance": "20.00", "frozen_balance": "5.00",
            "credit_limit": "500.00", "credit_available": "380.00",
            "total_available": "500.50"}]})
    b = bal["balances"][0]
    if b["total"] != 500.50 or b["cash"] != 100.50 or b["gift"] != 20.0:
        fail("balance 金额解析错误: %r" % b)
    if b["currency"] != "CNY" or b["frozen"] != 5.0:
        fail("balance 币种/冻结字段错误: %r" % b)
    try:
        parse_balance({"object": "balance"})
        fail("缺 balance_infos 未被拒绝")
    except MimoAPIError:
        pass
    notes.append("balance 解析正常（现金/赠金/冻结/授信/总可用）")

    # 5. usage/daily 解析（token 只算 model 记录）
    usage = parse_usage_daily({
        "object": "list",
        "data": [
            {"date": "2026-12-07", "resource_type": "model",
             "name": "mimo-v2.6-flash", "consumed_amount": "0.123456",
             "request_count": 3, "total_tokens": 12000},
            {"date": "2026-12-07", "resource_type": "plugin",
             "name": "web-search", "consumed_amount": "0.010000",
             "request_count": 1},
            {"date": "2026-12-08", "resource_type": "model",
             "name": "mimo-v2.6-pro", "consumed_amount": "1.000000",
             "request_count": 2, "total_tokens": 8000},
        ]})
    if usage["totals"]["tokens"] != 20000:
        fail("token 汇总错误（plugin 不应计入）: %r" % usage["totals"])
    if abs(usage["totals"]["amount"] - 1.133456) > 1e-9:
        fail("金额汇总错误: %r" % usage["totals"])
    if usage["totals"]["requests"] != 6:
        fail("请求数汇总错误: %r" % usage["totals"])
    if len(usage["days"]) != 2 or usage["days"][0]["date"] != "2026-12-07":
        fail("按日分组/排序错误: %r" % usage["days"])
    if usage["days"][0]["tokens"] != 12000:
        fail("单日 token 统计错误: %r" % usage["days"][0])
    # 空区间（官方：无交集返回空列表，不报错）
    empty = parse_usage_daily({"object": "list", "data": []})
    if empty["days"] or empty["totals"]["tokens"] != 0:
        fail("空区间处理错误: %r" % empty)
    notes.append("usage/daily 解析正常（model/plugin 分离、按日分组、空区间）")

    # 6. 日期范围（官方限制：≤31 天跨度、最早 2026-09-01）
    s, e = usage_date_range(7, today=datetime.date(2026, 12, 8))
    if (s, e) != ("2026-12-02", "2026-12-08"):
        fail("近 7 日区间错误: %r" % ((s, e),))
    s, e = usage_date_range(365, today=datetime.date(2026, 12, 8))
    if (s, e) != ("2026-11-08", "2026-12-08"):
        fail("超 31 天未截断: %r" % ((s, e),))
    s, e = usage_date_range(31, today=datetime.date(2026, 9, 5))
    if (s, e) != ("2026-09-01", "2026-09-05"):
        fail("最早可查日未 clamp: %r" % ((s, e),))
    s, e = usage_date_range(0, today=datetime.date(2026, 12, 8))
    if s != e:
        fail("days=0 应退化为单日: %r" % ((s, e),))
    notes.append("日期区间正常（≤31 天截断、2026-09-01 下限、UTC 自然日）")

    # 7. 缺配置 / 坏 Key 的错误类型（不联网，应在请求前拒绝）
    for kw, expect in [({"key": ""}, MimoConfigError),
                       ({"key": "abc"}, MimoConfigError),
                       ({"key": "Bearer sk-x"}, MimoConfigError)]:
        try:
            query(**kw)
            fail("坏 Key 未被拒绝: %r" % kw)
        except expect:
            pass
        except Exception as ex:
            fail("坏 Key 抛了非预期异常 %s: %s" % (type(ex).__name__, ex))
    notes.append("空/无法识别的 Key 正确抛 MimoConfigError（请求前拒绝）")

    # 8. HTTP 错误提示表
    if "Key" not in HTTP_HINTS.get(401, ""):
        fail("401 提示缺失")
    if "混用" not in HTTP_HINTS.get(403, ""):
        fail("403 提示缺失（两种 Key 不可混用的引导）")
    notes.append("HTTP 错误提示覆盖 401/402/403/429")

    return ok, notes


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    passed, notes = selftest()
    for n in notes:
        print("  -", n)
    print("mimo selftest:", "PASS" if passed else "FAIL")
