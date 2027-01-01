# -*- coding: utf-8 -*-
"""纯函数领域规则：不碰网络、文件、数据库，本地 CLI 与网页抓取共用同一口径。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

WEEK_CN = "一二三四五六日"
SOURCE_NAMES = {"tongcheng": "同程", "ctrip": "携程"}


def source_name(source):
    return SOURCE_NAMES.get(source, source)


def week_cn(iso_date):
    return "周" + WEEK_CN[date.fromisoformat(iso_date).weekday()]


def est_total(route, price):
    return price + int(route.get("surcharge", 200) or 0) + int(route.get("connect_cost", 0) or 0)


def price_percentile(hist_prices, cur_price):
    """当前价格在历史报价序列中的分位（数值越低越便宜）。

    分位定义：历史报价中严格低于当前价的比例(%)，0 表示低于全部历史记录、100 表示高于全部历史记录。
    样本数少于 5 个时不返回分位（pct 为 None，避免小样本误导），但仍返回历史最低裸票价 hist_min。
    返回 (pct_rank 或 None, hist_min 或 None)。
    """
    vals = [p for p in (hist_prices or []) if isinstance(p, (int, float)) and p > 0]
    if not vals:
        return None, None
    hist_min = min(vals)
    if len(vals) < 5 or not isinstance(cur_price, (int, float)):
        return None, hist_min
    pct = round(100.0 * sum(1 for v in vals if v < cur_price) / len(vals))
    return max(0, min(100, pct)), hist_min


def match_low_percentile(pct_rank, threshold):
    """是否达到历史低分位提醒条件（如 threshold=20 表示分位 <=20%，属于历史便宜区间）。"""
    return pct_rank is not None and pct_rank <= float(threshold)


def merge_sources(latest):
    """{source: window_dict} -> {date: {prices: {source: price}, ...}}"""
    merged = {}
    for source, window in latest.items():
        for d, it in window.items():
            m = merged.setdefault(d, {"date": d, "week": it["week"], "flightno": it["flightno"],
                                      "dep": it["dep"], "arr": it["arr"],
                                      "prices": {}, "discounts": {}})
            m["prices"][source] = it["price"]
            if it["discount"]:
                m["discounts"][source] = it["discount"]
            if source == "tongcheng":
                m.update({"week": it["week"], "flightno": it["flightno"],
                          "dep": it["dep"], "arr": it["arr"]})
    return dict(sorted(merged.items()))


def best_of(merged_item, sources):
    avail = [(merged_item["prices"][s], s) for s in sources if s in merged_item["prices"]]
    if not avail:
        return None, []
    low = min(p for p, _ in avail)
    return low, [s for p, s in avail if p == low]


def parse_price(value):
    try:
        p = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return p if p > 0 else None  # 0 价是接口空值/占位，不当真实报价


def discount_text(value):
    try:
        d = float(value)
    except (TypeError, ValueError):
        return ""
    if d > 10:
        d = d / 10.0
    return f"{d:.1f}折"


def clock(value):
    if not value:
        return ""
    parts = str(value).split()
    return parts[-1][:5] if parts else ""


def route_key(route):
    return f"{route['from']}-{route['to']}"


def minutes_between(dep, arr):
    """起飞/到达（"YYYY-MM-DD HH:MM"）算时长分钟数；解析不了返回 None。"""
    try:
        d1 = datetime.strptime(dep, "%Y-%m-%d %H:%M")
        d2 = datetime.strptime(arr, "%Y-%m-%d %H:%M")
        return int((d2 - d1).total_seconds() // 60)
    except (ValueError, TypeError):
        return None


def is_tongcheng_direct(route, r, cfg):
    """同程条目是否直飞：经停/中转时长为 0、单一航班号、时长不超阈值。"""
    if r.get("lowestflyspan") not in (0, None, "0", ""):
        return False
    fno = str(r.get("flightno") or "").strip()
    if not fno or any(sep in fno for sep in ("/", "+", " ", ",")):
        return False
    max_min = route.get("max_direct_minutes", cfg["rules"].get("max_direct_minutes", 360))
    mins = minutes_between(r.get("flytime"), r.get("arrtime"))
    return not (mins is not None and mins > max_min)


def classify_ctrip(window, ref_window, cfg):
    """携程不返回航班信息：比同程同日直飞价低出一截，就按中转处理（宁可保守）。"""
    gap = cfg["rules"].get("transit_gap_pct", 0.10)
    for d, it in window.items():
        ref = ref_window.get(d)
        has_ref = bool(ref and ref.get("direct"))
        if has_ref:
            it["direct"] = not (it["price"] < ref["price"] * (1 - gap))
        else:
            it["direct"] = True  # 没有可核对的直飞基准，暂按直飞处理
        # 携程接口不返回航班号与起降时刻，直飞身份是按价差推断的，供看板标「直飞待核」
        it["direct_inferred"] = bool(it["direct"])
        it["inferred_no_ref"] = not has_ref


def match_target(price, below):
    return price <= below


def match_drop(prev_p, p, rules):
    """较上次降价：降幅比例与绝对额同时达标（保留 prev_p > p 严格方向判断）。"""
    drop_min = rules.get("drop_min", 0)
    return prev_p is not None and prev_p > p and p <= prev_p * (1 - rules["drop_pct"]) and (prev_p - p) >= drop_min


def match_rise(prev_p, p, rules):
    """较上次涨价：涨幅比例与绝对额同时达标。"""
    rise_pct = rules.get("rise_pct")
    rise_min = rules.get("rise_min", 0)
    return bool(rise_pct and prev_p is not None and p >= prev_p * (1 + rise_pct) and (p - prev_p) >= rise_min)


def ctrip_date_ms(value):
    """携程时间戳（形如 /Date(176...)/）转北京日期字符串。"""
    try:
        ms = int(str(value).split("(")[1].split("+")[0])
        return datetime.fromtimestamp(ms / 1000, tz=timezone(timedelta(hours=8))).date().isoformat()
    except Exception:  # noqa: BLE001
        return None



REPEATABLE_DROP_KINDS = ("target", "drop", "low", "low_pct", "near_target")


def should_emit_alert(kind, price, prev_prices, seen_this_run=False):
    """提醒去重口径：同轮同一 (航线,日期,类型) 只发一次；跨轮同价不重复。

    旧式永久去重一旦 (route,date,kind) 提醒过就永不重发，会漏掉后来降得更低的票。
    改进：降价类只在跌破「历史已提醒最低价」时再发；rise 只在突破「历史已提醒最高价」时再发；
    gone 等事件类同航线同日期仍只发一次。prev_prices 为该键历史已提醒价格列表。
    """
    if seen_this_run:
        return False
    raw_list = list(prev_prices or [])
    if not raw_list:
        return True
    prices = []
    for x in raw_list:
        try:
            fx = float(x)
        except (TypeError, ValueError):
            continue
        if fx > 0:
            prices.append(fx)
    if kind == "rise" and prices:
        pass
    elif kind in REPEATABLE_DROP_KINDS and not prices:
        return True
    if kind in REPEATABLE_DROP_KINDS:
        return bool(price and price > 0 and price < min(prices))
    if kind == "rise":
        return bool(price is not None and price > max(prices))
    return False



def build_bare_series(direct_history, window=None):
    """按航线聚合监控窗口内的直飞最低裸票价时间序列（不按次数截断）。

    返回 {route_key: [["YYYY-MM-DD HH:MM", price], ...]}，每个抓取分钟只保留一个最低裸票价点。
    裸票价为未加机建燃油与接驳费的 price；排除中转与 0 价脏数据，按时间升序排列。
    """
    wb = (window or {}).get("begin") or ""
    we = (window or {}).get("end") or ""
    buckets = {}
    for h in direct_history or []:
        price = h.get("price")
        ts = (h.get("ts") or "")[:16].replace("T", " ")
        fd = h.get("date") or ""
        rk = h.get("route") or ""
        if not rk or len(ts) < 16 or not isinstance(price, (int, float)) or price <= 0:
            continue
        if h.get("direct", True) is False:
            continue
        if wb and we and not (wb <= fd <= we):
            continue
        buckets.setdefault(rk, {}).setdefault(ts, []).append(int(round(price)))
    return {rk: [[t, min(ps)] for t, ps in sorted(by_t.items())]
            for rk, by_t in buckets.items()}


# ---------- 新增：心理价预提醒 / 晨报周报 / 推送直达链接 纯函数 ----------

def valid_hhmm(s):
    """是否为合法 HH:MM 字符串。"""
    if not isinstance(s, str) or len(s) != 5 or s[2] != ":":
        return False
    try:
        h, m = int(s[:2]), int(s[3:])
    except ValueError:
        return False
    return 0 <= h <= 23 and 0 <= m <= 59


def match_near_target(price, below, near_pct):
    """接近心理价但尚未跌破：below < price <= below * (1 + near_pct)。near_pct<=0 时关闭。"""
    try:
        pct = float(near_pct or 0)
    except (TypeError, ValueError):
        return False
    if not price or not below or pct <= 0:
        return False
    return below < price <= below * (1 + pct)


def digest_due(now_dt, daily_enabled, daily_time, last_daily,
               weekly_enabled, weekly_day, weekly_time, last_weekly):
    """计算本轮是否该发晨报/周报（纯函数，不判静默时段，静默由调用方叠加）。

    daily_time 为空串时按 00:00 处理（即非静默期第一次抓取即发，兼容旧 push_daily 语义）。
    返回 (daily_due, weekly_due, monday_date_str)。
    """
    daily_t = daily_time if valid_hhmm(daily_time) else "00:00"
    weekly_t = weekly_time if valid_hhmm(weekly_time) else "09:00"
    try:
        wday = int(weekly_day)
    except (TypeError, ValueError):
        wday = 1
    today_s = now_dt.date().isoformat()
    from datetime import timedelta as _td
    monday_s = (now_dt - _td(days=now_dt.weekday())).date().isoformat()
    hm = now_dt.strftime("%H:%M")
    daily_due = bool(daily_enabled and hm >= daily_t and last_daily != today_s)
    weekly_due = bool(weekly_enabled and 1 <= wday <= 7 and (now_dt.weekday() + 1) == wday
                      and hm >= weekly_t and last_weekly != monday_s)
    return daily_due, weekly_due, monday_s


def date_deep_link(site_url, route_key, date_str):
    """生成直达某航线某日详情弹层的链接（| 编码为 %7C，避免破坏推送 markdown 表格）。"""
    base = (site_url or "").strip().rstrip("/")
    if not base or not route_key or not date_str:
        return ""
    return f"{base}/?open={quote(f'{route_key}|{date_str}', safe='')}"


def digest_rows(out, site_url=""):
    """按航线汇总看板摘要行（纯函数，供晨报/周报复用）。优先直飞口径，与看板一致。"""
    rows = []
    for r in out.get("routes") or []:
        days = [d for d in (r.get("days") or []) if d.get("min") is not None]
        if r.get("stale") or not days:
            continue
        best = min(days, key=lambda x: (x.get("total_min") or 10**9, x.get("min") or 10**9))
        best_date = best["date"]
        # 直飞口径最小值：优先用直飞池 min（后端 day.min 默认已是直飞优先池）
        bare = best.get("min")
        total = best.get("total_min")
        ylow = best.get("yday_low")
        ydiff = (bare - ylow) if (ylow is not None and bare is not None) else None
        tmin = best.get("transit_min")
        rows.append({
            "route": r["key"],
            "label": r.get("short") or r.get("label") or r["key"],
            "date": best_date,
            "week": best.get("week") or "",
            "bare": bare,
            "total": total,
            "pct": best.get("pct_rank"),
            "transit_min": tmin if (tmin is not None and (bare is None or tmin < bare)) else None,
            "target": r.get("below_price"),
            "ydiff": ydiff,
            "link": date_deep_link(site_url, r["key"], best_date),
        })
    return rows
