#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
免费手机版数据生成器（给 GitHub Actions 定时跑）
- 复用 watch.py 的抓取器（同程 + 携程）
- 生成 docs/data.json 给手机页面读取
- 滚动历史存 data/history.jsonl（不进 Pages 包，兼容旧 docs/history.jsonl 自动迁移），提醒存 docs/alerts.json
- 若配置了 PUSHPLUS_TOKEN 且有触发规则，直接推送微信

本地也可以直接跑：python web_fetch.py
"""

import bisect
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
import watch  # noqa: E402  复用抓取器与格式工具
from flight_core import config as config_tool, rules as domain_rules, notify, sources as source_http  # noqa: E402
from flight_core.airports import city_name, all_city_map  # noqa: E402

DOCS = BASE_DIR / "docs"
HISTORY_DIR = BASE_DIR / "data"
HISTORY_PATH = HISTORY_DIR / "history.jsonl"
LEGACY_HISTORY_PATH = DOCS / "history.jsonl"
LOOKBACK_DAYS = 60
TREND_POINTS = 300
CN_TZ = timezone(timedelta(hours=8))


def now_cn():
    """GitHub Actions 在 UTC，统一换成本地时间（无时区后缀，便于字符串比较）。"""
    return datetime.now(CN_TZ).replace(tzinfo=None)


def load_jsonl(path):
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def save_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def _ts_seconds(ts):
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _clean_direct_history(history, cfg):
    """给历史记录补/校正 direct 标记。

    同程条目视为直飞；携程条目与同一 (航线, 日期) 时间上最近的同程直飞价比较，
    低出一截（transit_gap_pct）就判为中转。每次都重算，旧的误判会自我校正。
    这样近 N 天区间、"新低"、买/等建议都只按直飞口径算。
    """
    gap = cfg["rules"].get("transit_gap_pct", 0.10)
    tc = {}
    for h in history:
        if h["source"] == "tongcheng":
            tc.setdefault((h["route"], h["date"]), []).append((h["ts"], h["price"]))
    for k in tc:
        tc[k].sort()
    tc_ts = {k: [x[0] for x in v] for k, v in tc.items()}
    for h in history:
        if h["source"] == "tongcheng":
            h["direct"] = True
            continue
        k = (h["route"], h["date"])
        seq = tc.get(k)
        if not seq:
            h["direct"] = True  # 没有同程基准，无从核实，暂按直飞
            continue
        ts_list = tc_ts[k]
        i = bisect.bisect_left(ts_list, h["ts"])
        cand = []
        if i < len(seq):
            cand.append(seq[i])
        if i > 0:
            cand.append(seq[i - 1])
        t = _ts_seconds(h["ts"])
        ref = min(cand, key=lambda x: abs(_ts_seconds(x[0]) - t))[1]
        h["direct"] = not (h["price"] < ref * (1 - gap))
    return history


def _cover_days(entries):
    """某日期历史覆盖了多少个不同自然日。"""
    return len({h["ts"][:10] for h in entries})


def _run_fetch():
    base_cfg = watch.load_config(BASE_DIR / "config.json")
    cfg, cfg_notes = config_tool.apply_env_overrides(base_cfg, today=now_cn().date())
    for n in cfg_notes:
        print(f"[配置] {n}")
    DOCS.mkdir(exist_ok=True)
    ts = now_cn().isoformat(timespec="seconds")
    hist_read_path = HISTORY_PATH if HISTORY_PATH.exists() else LEGACY_HISTORY_PATH
    active_route_keys = {domain_rules.route_key(r) for r in cfg["routes"]}
    history = [h for h in load_jsonl(hist_read_path)
               if h.get("price", 0) > 0 and h.get("route") in active_route_keys]
    history = _clean_direct_history(history, cfg)
    history_cut = (now_cn() - timedelta(days=180)).isoformat(timespec="seconds")
    alerts_log = json.loads((DOCS / "alerts.json").read_text(encoding="utf-8")) if (DOCS / "alerts.json").exists() else []
    # 0 价是接口空值，历史上误触发过假提醒，加载时清掉
    alerts_log = [a for a in alerts_log if a.get("kind") == "gone" or a.get("price", 0) > 0]
    # 单航班航线：携程在非直飞日只给中转组合价，历史和提醒里的这类记录一并清掉
    single = {domain_rules.route_key(r) for r in cfg["routes"] if r.get("single_flight")}
    direct_pairs = {(h["route"], h["date"]) for h in history if h["source"] == "tongcheng"}
    history = [h for h in history
               if not (h["route"] in single and h["source"] == "ctrip"
                       and (h["route"], h["date"]) not in direct_pairs)]
    alerts_log = [a for a in alerts_log
                  if not (a["route"] in single and a["source"] == "ctrip"
                          and (a["route"], a["date"]) not in direct_pairs)]
    # 同一航线同一天同一类型只留最新一条（清掉历史上按平台重复的提醒）
    seen_ak = set()
    dedup_alerts = []
    for a in alerts_log:
        ak = (a["route"], a["date"], a["kind"])
        if ak in seen_ak:
            continue
        seen_ak.add(ak)
        dedup_alerts.append(a)
    alerts_log = dedup_alerts
    # 提醒去重：按 航线+日期+类型 聚合，同一航线同一天同一类型只发一条
    #（避免两个平台各发一遍、"新低"随价格反复触发）
    alert_keys = {(a["route"], a["date"], a["kind"]) for a in alerts_log}
    seen_alert_keys = set()
    prev_alert_prices = {}
    for _a in alerts_log:
        _pk = (_a.get("route"), _a.get("date"), _a.get("kind"))
        if all(_pk):
            prev_alert_prices.setdefault(_pk, []).append(_a.get("price") or 0)

    def emit_alert(k, price):
        """同一轮内同键只发一次；跨轮仅在更低价/更高涨幅等有效变化时再次提醒。"""
        if not domain_rules.should_emit_alert(
                k[2], price, prev_alert_prices.get(k), k in seen_alert_keys):
            return False
        seen_alert_keys.add(k)
        alert_keys.add(k)
        prev_alert_prices.setdefault(k, []).append(price)
        return True

    prev_routes = {}
    prev_push = {}
    prev_runs = []
    prev_tracking = {}
    prev_generated_at = None
    data_path = DOCS / "data.json"
    if data_path.exists():
        try:
            prev_data = json.loads(data_path.read_text(encoding="utf-8"))
            prev_routes = {r["key"]: r for r in prev_data.get("routes", [])}
            prev_push = prev_data.get("push_state", {}) or {}
            prev_runs = prev_data.get("runs", []) or []
            prev_tracking = prev_data.get("tracking", {}) or {}
            prev_generated_at = prev_data.get("generated_at")
        except (json.JSONDecodeError, OSError):
            prev_routes = {}

    out = {
        "generated_at": ts,
        "brand": cfg.get("brand_name") or "票价雷达",
        "site_url": (cfg.get("site_url") or "").strip(),
        "window": cfg["monitor_window"],
        "cities": all_city_map(),
        "config_template": config_tool.clean_for_save(cfg),
        "below_price": cfg["rules"]["below_price"],
        "flight_mode": cfg["rules"].get("flight_mode", "direct"),
        "lookback_days": cfg["rules"].get("lookback_days", 60),
        "low_min_cover_days": cfg["rules"].get("low_min_cover_days", 7),
        "fee_as_of": cfg["rules"].get("fee_as_of"),
        "routes": [],
        "alerts": [],
        "health": {"ok": True, "failed": []},
        "push_state": dict(prev_push),
        "runs": [],
    }
    cooldown_path = DOCS / "source_cooldown.json"
    cooldown_state = json.loads(cooldown_path.read_text(encoding="utf-8")) if cooldown_path.exists() else {}
    fp = cfg.get("fetch_policy") or {}
    cooling = source_http.source_cooldown_snapshot(cooldown_state, time.time())
    out["cooldown"] = cooling
    src_stats = {"tongcheng": {"ok": 0, "fail": 0}, "ctrip": {"ok": 0, "fail": 0}}
    logged_cooldown = set()

    gone_dates = dict(prev_tracking.get("gone_dates") or {})
    out["tracking"] = {"gone_dates": gone_dates}

    new_history = []
    new_alerts = []
    failures = []

    for route in cfg["routes"]:
        if not route.get("enabled", True):
            continue
        key = domain_rules.route_key(route)
        srcs = route.get("sources", ["tongcheng"])
        below = route.get("below_price", cfg["rules"]["below_price"])
        latest = {}
        tongcheng_dates = set()
        seen = {}

        for source in srcs:
            if cooling.get(source, 0) > 0:
                if source not in logged_cooldown:
                    logged_cooldown.add(source)
                    print(f"[防风控退避] {domain_rules.source_name(source)} 接口处于冷却期（约剩 {cooling[source]} 分钟），"
                          f"本次自动跳过该源，优先用其他源数据，冷却结束后自动恢复")
                continue
            try:
                source_http.polite_sleep(fp.get("polite_min_s", 1.5), fp.get("polite_max_s", 3.5))
                if source == "tongcheng":
                    raw = watch.fetch_tongcheng(route, cfg)
                    tongcheng_dates = {r.get("flydate") for r in raw if r.get("flydate")}
                elif source == "ctrip":
                    raw = watch.fetch_ctrip(route, cfg)
                    win = cfg["monitor_window"]
                    direct = tongcheng_dates or {h["date"] for h in history
                                                 if h["route"] == key and h["source"] == "tongcheng"
                                                 and win["begin"] <= h["date"] <= win["end"]}
                    if route.get("single_flight") and not direct:
                        msg = "无法确认直飞日，跳过（避免把中转价当直飞）"
                        print(f"[携程] {route['label']}：{msg}")
                        failures.append({"route": key, "source": source, "error": msg})
                        continue
                    raw = [r for r in raw if win["begin"] <= r["flydate"] <= win["end"]
                           and (not direct or r["flydate"] in direct)]
                else:
                    continue
                src_stats[source]["ok"] += 1
            except Exception as e:  # noqa: BLE001
                if source in src_stats:
                    src_stats[source]["fail"] += 1
                print(f"[{domain_rules.source_name(source)}] {e}")
                failures.append({"route": key, "source": source, "error": str(e)})
                continue

            window = {}
            seen[source] = {r.get("flydate") for r in raw if r.get("flydate")}
            for r in raw:
                d = r.get("flydate")
                p = domain_rules.parse_price(r.get("price"))
                if not d or p is None:
                    continue
                window[d] = {
                    "date": d,
                    "week": r.get("week") or domain_rules.week_cn(d),
                    "flightno": r.get("flightno", ""),
                    "dep": domain_rules.clock(r.get("flytime")),
                    "arr": domain_rules.clock(r.get("arrtime")),
                    "price": p,
                    "discount": domain_rules.discount_text(r.get("discount")),
                    "direct": domain_rules.is_tongcheng_direct(route, r, cfg) if source == "tongcheng" else True,
                }
            if source == "ctrip":
                domain_rules.classify_ctrip(window, latest.get("tongcheng", {}), cfg)
            if window:
                latest[source] = window

        # ---- 历史与提醒比较（只看监控窗口内的日期）----
        win = cfg["monitor_window"]
        for source, window in latest.items():
            prev_entries = [h for h in history
                            if h["route"] == key and h["source"] == source and h.get("direct", True)]
            prev_ts = max((h["ts"] for h in prev_entries), default=None)
            prev = {h["date"]: h["price"] for h in prev_entries if h["ts"] == prev_ts}
            baseline = prev is None or not prev_entries
            if baseline:
                prev = {}

            for d, it in window.items():
                if not (win["begin"] <= d <= win["end"]):
                    continue
                if not it.get("direct", True):
                    continue  # 中转价不参与提醒
                p = it["price"]
                # 恢复有票：上次（或历史某轮）标记为查不到航班，这次重新有直飞报价
                gk = f"{key}|{d}|{source}"
                if gk in gone_dates:
                    gone_dates.pop(gk, None)
                    rk_key = (key, d, "restored")
                    if rk_key not in seen_alert_keys:
                        seen_alert_keys.add(rk_key)
                        new_alerts.append({"ts": ts, "route": key, "source": source, "date": d,
                                           "kind": "restored", "price": p,
                                           "desc": f"恢复有票：重新查到航班，当前最低裸票 ¥{p}"})
                if not baseline:
                    if domain_rules.match_target(p, below):
                        k = (key, d, "target")
                        if emit_alert(k, p):
                            new_alerts.append({"ts": ts, "route": key, "source": source, "date": d,
                                               "kind": "target", "price": p,
                                               "desc": f"低于目标价 ¥{below}"})
                    if domain_rules.match_near_target(p, below, cfg["rules"].get("near_target_pct", 0)):
                        k = (key, d, "near_target")
                        if emit_alert(k, p):
                            new_alerts.append({"ts": ts, "route": key, "source": source, "date": d,
                                               "kind": "near_target", "price": p,
                                               "desc": f"接近心理价 ¥{below}，仅差 ¥{p - below}（临近提醒）"})
                    if domain_rules.match_drop(prev.get(d), p, cfg["rules"]):
                        k = (key, d, "drop")
                        if emit_alert(k, p):
                            new_alerts.append({"ts": ts, "route": key, "source": source, "date": d,
                                               "kind": "drop", "price": p,
                                               "desc": f"较上次下降 ¥{prev[d] - p}（原 ¥{prev[d]}）"})
                    if domain_rules.match_rise(prev.get(d), p, cfg["rules"]):
                        k = (key, d, "rise")
                        if emit_alert(k, p):
                            new_alerts.append({"ts": ts, "route": key, "source": source, "date": d,
                                               "kind": "rise", "price": p,
                                               "desc": f"较上次上涨 ¥{p - prev[d]}（原 ¥{prev[d]}）"})
                    d_entries = [h for h in prev_entries
                                 if h["date"] == d and h["ts"] >= history_cut]
                    low_rows = [h["price"] for h in d_entries]
                    if _cover_days(d_entries) >= cfg["rules"].get("low_min_cover_days", 7) \
                            and low_rows and p < min(low_rows):
                        k = (key, d, "low")
                        if emit_alert(k, p):
                            new_alerts.append({"ts": ts, "route": key, "source": source, "date": d,
                                               "kind": "low", "price": p, "desc": "近段历史新低"})
                    if len(low_rows) >= 5 and _cover_days(d_entries) >= cfg["rules"].get("low_min_cover_days", 7):
                        pct_h, _ = domain_rules.price_percentile(low_rows, p)
                        if domain_rules.match_low_percentile(pct_h, cfg["rules"].get("alert_percentile", 20)):
                            k = (key, d, "low_pct")
                            if emit_alert(k, p):
                                new_alerts.append({"ts": ts, "route": key, "source": source, "date": d,
                                                   "kind": "low_pct", "price": p,
                                                   "desc": f"进入历史低分位（分位 {pct_h}%，越低越便宜）"})

            if not baseline and window:  # 本次该来源没拿到任何数据，不能当成"航班消失"
                today = now_cn().date().isoformat()
                for d in prev:
                    if d < today or d in window or d in seen.get(source, ()):
                        continue
                    if not (win["begin"] <= d <= win["end"]):
                        continue
                    gone_dates[f"{key}|{d}|{source}"] = ts
                    k = (key, d, "gone")
                    if emit_alert(k, 0):
                        new_alerts.append({"ts": ts, "route": key, "source": source, "date": d,
                                           "kind": "gone", "price": 0,
                                           "desc": "该日期已查不到航班（可能售罄或调整）"})

        # ---- 组装页面数据（只保留监控窗口内的日期）----
        merged = {d: m for d, m in domain_rules.merge_sources(latest).items()
                  if cfg["monitor_window"]["begin"] <= d <= cfg["monitor_window"]["end"]}
        days = []
        for d, m in merged.items():
            offers = []
            for s in srcs:
                if s not in m["prices"]:
                    continue
                det = latest.get(s, {}).get(d) or {}
                fno = det.get("flightno") or ""
                dep = det.get("dep") or ""
                arr = det.get("arr") or ""
                disc = det.get("discount") or ""
                star = ""
                if not fno and route.get("single_flight") and d in latest.get("tongcheng", {}):
                    fb = latest["tongcheng"][d]
                    fno, dep, arr, disc = fb["flightno"], fb["dep"], fb["arr"], fb.get("discount", "")
                    star = "*"
                offers.append({
                    "source": s, "name": domain_rules.source_name(s),
                    "price": m["prices"][s],
                    "total": domain_rules.est_total(route, m["prices"][s]),
                    "flightno": fno, "dep": dep, "arr": arr,
                    "discount": disc, "star": star,
                    "transit": not det.get("direct", True),
                    "inferred": bool(det.get("direct_inferred")) and not det.get("flightno"),
                    "inferred_no_ref": bool(det.get("inferred_no_ref")) and not det.get("flightno"),
                })
            if not offers:
                continue
            direct_offers = [o for o in offers if not o["transit"]]
            transit_offers = [o for o in offers if o["transit"]]
            pool = direct_offers or offers  # 全是中转时退回全部，避免当天没价格
            minp = min(o["price"] for o in pool)
            maxp = max(o["price"] for o in pool)
            for o in offers:
                o["diff"] = o["price"] - minp
                o["best"] = (o in pool) and o["price"] == minp
            winners = [o["name"] for o in pool if o["price"] == minp]
            transit_min = min((o["price"] for o in transit_offers), default=None)
            deal_pct = cfg["rules"].get("transit_deal_pct", 0.25)
            transit_deal = bool(transit_min is not None and direct_offers
                                 and transit_min <= minp * (1 - deal_pct))
            # 两个平台价差超过 35%：可能是不同航班或中转组合，页面提示核对
            all_min = min(o["price"] for o in offers)
            all_max = max(o["price"] for o in offers)
            suspect = len(offers) > 1 and all_min <= all_max * 0.65
            days.append({
                "date": d, "week": m["week"], "offers": offers,
                "min": minp, "total_min": domain_rules.est_total(route, minp),
                "min_sources": winners,
                "suspect": suspect,
                "has_transit": bool(transit_offers),
                "transit_min": transit_min,
                "transit_deal": transit_deal,
                "summary": f"窗口最低 ¥{minp}（{d[5:]} {m['week']} · {'/'.join(winners)}），"
                           f"总价约 ¥{domain_rules.est_total(route, minp)}",
            })

        for source, window in latest.items():
            for d, it in window.items():
                if not it.get("direct", True):
                    continue  # 中转价不进历史，避免污染走势与近 60 天区间
                new_history.append({"ts": ts, "route": key, "source": source,
                                    "date": d, "price": it["price"], "direct": True,
                                    "flightno": it.get("flightno") or "",
                                    "dep": it.get("dep") or "",
                                    "arr": it.get("arr") or "",
                                    "discount": it.get("discount") or "",
                                    "surcharge": int(route.get("surcharge", 200) or 200),
                                    "connect_cost": int(route.get("connect_cost", 0) or 0)})

        if days:
            out["routes"].append({
                "key": key,
                "label": route["label"],
                "from": route["from"],
                "to": route["to"],
                "from_name": city_name(route["from"]),
                "to_name": city_name(route["to"]),
                "tag": route.get("tag", ""),
                "note": route.get("connect_note", ""),
                "connect_cost": route.get("connect_cost", 0),
                "surcharge": route.get("surcharge", 200),
                "single_flight": bool(route.get("single_flight")),
                "below_price": below,
                "stale": False,
                "days": days,
            })
        elif key in prev_routes:
            stale = dict(prev_routes[key])
            stale["stale"] = True
            out["routes"].append(stale)
            print(f"[{route['label']}] 本次没有数据，沿用上次结果并标记为过期")

    # ---- 价格走势与近 N 天区间：每个日期按快照取当日最低裸票价（只算直飞） ----
    series = {}
    direct_all = [h for h in history + new_history if h.get("direct", True)]
    for h in direct_all:
        series.setdefault((h["route"], h["date"]), {}).setdefault(h["ts"], []).append(h["price"])
    all_ts = [h["ts"] for h in direct_all]
    out["data_start"] = min(all_ts)[:10] if all_ts else None
    range_cut = (now_cn() - timedelta(days=cfg["rules"].get("lookback_days", 60))).isoformat(timespec="seconds")
    yesterday = (now_cn() - timedelta(days=1)).date().isoformat()
    for r in out["routes"]:
        if r.get("stale"):
            continue
        for d in r["days"]:
            snaps = series.get((r["key"], d["date"]), {})
            d["trend"] = [{"t": t[5:16].replace("T", " "), "p": min(ps)}
                          for t, ps in sorted(snaps.items())[-TREND_POINTS:]]
            recent = [min(ps) for t, ps in snaps.items() if t >= range_cut]
            if recent:
                d["low60"] = min(recent)
                d["high60"] = max(recent)
            # 该日期历史覆盖天数：不足 7 天时，页面不点亮"近 N 天最低/新低"
            d["cover_days"] = len({t[:10] for t in snaps})
            # 昨日价：取昨天最后一次快照的当日最低裸票价，用来算"较昨日"涨跌
            yday_snaps = [(t, min(ps)) for t, ps in snaps.items() if t[:10] == yesterday]
            d["yday"] = max(yday_snaps)[1] if yday_snaps else None
            # 昨日最低：昨天所有快照里的当日最低裸票价（直飞），供"今日价 vs 昨日最低"对比
            d["yday_low"] = min(v for _, v in yday_snaps) if yday_snaps else None
            # 近 7 天最低：最近 7 天监控里的当日最低裸票价（直飞）
            week_cut = (now_cn() - timedelta(days=7)).isoformat(timespec="seconds")
            week_ps = [min(ps) for t, ps in snaps.items() if t >= week_cut]
            d["week_low"] = min(week_ps) if week_ps else None
            pct_now, hist_min = domain_rules.price_percentile(recent, d["min"])
            d["pct_rank"] = pct_now
            d["hist_low"] = hist_min
            d["diff_low"] = (d["min"] - hist_min) if hist_min is not None else None

    for r in out["routes"]:
        ranks = [d["pct_rank"] for d in (r.get("days") or []) if d.get("pct_rank") is not None]
        r["pct_min"] = min(ranks) if ranks else None

    # 短名动态生成：默认取到达城市名；多条航线到达同一城市时带上出发地避免混淆
    from collections import Counter
    to_counts = Counter(r.get("to_name") or city_name(r["key"].split("-")[1]) for r in out["routes"])
    for r in out["routes"]:
        tn = r.get("to_name") or city_name(r["key"].split("-")[1])
        r["short"] = tn if to_counts[tn] <= 1 else r["label"]

    if src_stats["tongcheng"]["ok"] or src_stats["tongcheng"]["fail"]:
        cooldown_state = source_http.update_source_cooldown(
            cooldown_state, "tongcheng",
            ok=(src_stats["tongcheng"]["ok"] > 0 and src_stats["tongcheng"]["fail"] == 0),
            now_ts=time.time(), base_min=int(fp.get("backoff_base_min", 30)))
    if src_stats["ctrip"]["ok"] or src_stats["ctrip"]["fail"]:
        cooldown_state = source_http.update_source_cooldown(
            cooldown_state, "ctrip",
            ok=(src_stats["ctrip"]["ok"] > 0 and src_stats["ctrip"]["fail"] == 0),
            now_ts=time.time(), base_min=int(fp.get("backoff_base_min", 30)))
    save_json(cooldown_path, cooldown_state)
    out["cooldown"] = source_http.source_cooldown_snapshot(cooldown_state, time.time())
    if any(v.get("ok", 0) > 0 for v in src_stats.values()):
        out["push_state"]["last_success_ts"] = ts
    elif not out["push_state"].get("last_success_ts"):
        out["push_state"]["last_success_ts"] = prev_generated_at or prev_push.get("last_push") or ts
    today_iso = now_cn().date().isoformat()
    win_b, win_e = cfg["monitor_window"]["begin"], cfg["monitor_window"]["end"]
    out["tracking"]["gone_dates"] = {
        k: v for k, v in gone_dates.items()
        if len(k.split("|")) == 3 and today_iso <= k.split("|")[1] and win_b <= k.split("|")[1] <= win_e
    }

    out["health"] = {"ok": not failures, "failed": failures}
    out["runs"] = (prev_runs + [{"ts": ts, "ok": not failures, "failed": len(failures)}])[-24:]
    out["push_configured"] = bool(
        os.environ.get(cfg["push"].get("pushplus_env", "PUSHPLUS_TOKEN"), "").strip()
        or os.environ.get(cfg["push"].get("wecom_webhook_env", "WECOM_WEBHOOK"), "").strip()
    )

    # 裸票价长期波动序列：监控窗口内直飞最低裸票价，按抓取时刻聚合且不按次数截断
    _bs = domain_rules.build_bare_series(direct_all, out.get("window"))
    out["bare_series"] = {r["key"]: _bs.get(r["key"], []) for r in out["routes"]}

    # ---- 落盘 ----
    out["alerts"] = (new_alerts[::-1] + alerts_log)[:30]
    save_json(DOCS / "data.json", out)

    kept_history = [h for h in history if h["ts"] >= history_cut] + new_history
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_h = HISTORY_PATH.with_name(HISTORY_PATH.name + ".tmp")
    with open(tmp_h, "w", encoding="utf-8") as f:
        for h in kept_history:
            f.write(json.dumps(h, ensure_ascii=False) + "\n")
    os.replace(tmp_h, HISTORY_PATH)
    if LEGACY_HISTORY_PATH.exists() and LEGACY_HISTORY_PATH.resolve() != HISTORY_PATH.resolve():
        try:
            LEGACY_HISTORY_PATH.unlink()
            print("[历史迁移] 已将历史库迁移到 data/history.jsonl，并移出 Pages 目录")
        except OSError as e:
            print(f"[历史迁移] 清理旧 docs/history.jsonl 失败（不影响新库写入）: {e}")
    save_json(DOCS / "alerts.json", (new_alerts[::-1] + alerts_log)[:200])

    print(f"数据已生成：{DOCS / 'data.json'}")
    print(f"本次新增历史 {len(new_history)} 条，新增提醒 {len(new_alerts)} 条")

    # ---- 推送（支持 PushPlus + 企业微信群机器人）----
    token = os.environ.get(cfg["push"].get("pushplus_env", "PUSHPLUS_TOKEN"), "").strip()
    wecom = os.environ.get(cfg["push"].get("wecom_webhook_env", "WECOM_WEBHOOK"), "").strip()
    out["push_configured"] = bool(token or wecom)
    save_json(DOCS / "data.json", out)
    # ---- 统一推送（单次运行最多发一条消息；普通提醒 + 失联告警 + 晨报/周报合并）----
    if token or wecom:
        now = now_cn()
        rules = cfg["rules"] or {}
        today = now.date().isoformat()
        site_url = (cfg.get("site_url") or "").strip()
        route_names = {r["key"]: (r.get("short") or r["label"]) for r in out["routes"]}
        quiet = cfg.get("quiet_hours") or []
        in_quiet = len(quiet) == 2 and (now.hour >= quiet[0] or now.hour < quiet[1])
        brand = cfg.get("brand_name") or "票价雷达"
        pstate = out["push_state"]

        # 1) 失联判断：距上次成功抓到源数据超过 stale_alert_hours 小时，且距上次失联推送超过间隔
        last_ok_s = pstate.get("last_success_ts")
        stale_hours = float(rules.get("stale_alert_hours", 3) or 3)
        hours_since_ok = None
        if last_ok_s:
            try:
                hours_since_ok = (now - datetime.fromisoformat(last_ok_s)).total_seconds() / 3600
            except ValueError:
                pass
        stale_due = bool(hours_since_ok is not None and hours_since_ok >= stale_hours)
        if stale_due and pstate.get("last_stale_alert"):
            try:
                gap_h = (now - datetime.fromisoformat(pstate["last_stale_alert"])).total_seconds() / 3600
                stale_interval = float(rules.get("stale_alert_interval_hours", 6) or 6)
                if gap_h < stale_interval:
                    stale_due = False
            except ValueError:
                pass

        # 2) 晨报/周报时间判断（受免打扰时段约束）
        daily_due, weekly_due, monday_s = domain_rules.digest_due(
            now, bool(cfg.get("push_daily")), rules.get("daily_digest_time", ""),
            pstate.get("last_daily"), bool(rules.get("weekly_digest", True)),
            rules.get("weekly_digest_day", 1), rules.get("weekly_digest_time", "09:00"),
            pstate.get("last_weekly"))
        if in_quiet:
            daily_due = weekly_due = False

        sections = []
        kind_cn = {"target": "目标价", "drop": "降价", "rise": "涨价", "low": "新低", "low_pct": "低分位",
                   "gone": "无航班", "restored": "恢复有票", "near_target": "临近心理价"}

        # 普通提醒段
        has_alert_sec = bool(new_alerts or failures)
        if has_alert_sec:
            lines = [f"**机票提醒 {now.strftime('%m-%d %H:%M')}**", "",
                     "| 类型 | 航线 | 日期 | 裸票价 | 说明 |", "|---|---|---|---|---|"]
            for a in new_alerts[:10]:
                price_txt = "—" if a["kind"] == "gone" else f"¥{a['price']}"
                desc = str(a["desc"]).replace("|", "/").replace("\n", " ")
                lines.append(f"| {kind_cn.get(a['kind'], a['kind'])} | {route_names.get(a['route'], a['route'])} "
                             f"| {a['date'][5:]} | {price_txt} | {desc} |")
            for f in failures[:3]:
                lines.append(f"| 抓取失败 | {route_names.get(f['route'], f['route'])} "
                             f"| — | — | {domain_rules.source_name(f['source'])}接口异常 |")
            if len(new_alerts) > 10:
                lines.append(f"\n其余 {len(new_alerts) - 10} 条提醒已合并写入看板，点击查看完整列表。")
            # 每条提醒附「直达详情」链接（| 已编码为 %7C，点开后自动弹出该航线该日详情）
            links_added = 0
            for a in new_alerts[:10]:
                lnk = domain_rules.date_deep_link(site_url, a["route"], a["date"])
                if lnk:
                    if links_added == 0:
                        lines.append("\n**点链接直达当天报价详情：**")
                    lines.append(f"- [{route_names.get(a['route'], a['route'])} {a['date'][5:]} · {kind_cn.get(a['kind'], a['kind'])}]({lnk})")
                    links_added += 1
            if site_url:
                lines.append(f"\n[查看完整看板]({site_url})")
            sections.append("\n".join(lines))

        # 失联 / 抓取异常段
        if stale_due:
            slines = ["**⚠️ 监控健康提醒**"]
            if hours_since_ok is not None and hours_since_ok >= stale_hours:
                slines.append(f"已约 **{hours_since_ok:.1f} 小时** 未成功抓到最新价格（阈值 {stale_hours:g} 小时），请检查 Actions 是否被限流或接口风控。")
            cd = out.get("cooldown") or {}
            cd_on = [f"{domain_rules.source_name(k)} 冷却剩余约 {int(v)} 分钟" for k, v in cd.items() if v > 0]
            if cd_on:
                slines.append("防风控退避中：" + "、".join(cd_on))
            if failures:
                slines.append(f"本轮有 {len(failures)} 个航线/平台源抓取失败。")
            if site_url:
                slines.append(f"[查看运行记录]({site_url})")
            sections.append("\n".join(slines))
        has_stale_sec = (len(sections) - (1 if has_alert_sec else 0)) > 0

        # 晨报 / 周报段（与提醒合并成一条消息，避免连发）
        if daily_due or weekly_due:
            dlines = []
            if daily_due:
                dlines.append(f"**{brand}每日摘要 {now.strftime('%m-%d %H:%M')}**")
            if weekly_due:
                dlines.append(f"**{brand}每周价格周报（{monday_s[5:]} 当周）**")
            dlines += ["", f"监控窗口 {cfg['monitor_window']['begin'][5:]}–{cfg['monitor_window']['end'][5:]}",
                       "", "| 航线 | 最便宜日期 | 含税总价 | 裸票价 | 历史分位 |", "|---|---|---|---|---|"]
            drows = domain_rules.digest_rows(out, site_url)
            for dr in drows:
                pct_s = f"{dr['pct']}%" if dr["pct"] is not None else "样本积累中"
                target_s = f"¥{dr['total']}" if dr["total"] is not None else "—"
                bare_s = f"¥{dr['bare']}" if dr["bare"] is not None else "—"
                dlines.append(f"| {dr['label']} | {dr['date'][5:]} {dr['week']} | {target_s} | {bare_s} | {pct_s} |")
            tlines = []
            for dr in drows:
                extras = []
                if dr["target"]:
                    extras.append(f"心理价 ¥{dr['target']}")
                if dr["transit_min"] is not None:
                    extras.append(f"中转裸票低至 ¥{dr['transit_min']}")
                if dr["ydiff"]:
                    extras.append(f"较昨日最低{'降' if dr['ydiff'] < 0 else '涨'} ¥{abs(dr['ydiff'])}")
                extra_txt = ("（" + "；".join(extras) + "）") if extras else ""
                link_txt = f" [直达详情]({dr['link']})" if dr["link"] else ""
                tlines.append(f"- {dr['label']} 最便宜日 {dr['date'][5:]}{extra_txt}{link_txt}")
            if tlines:
                dlines += ["", "**分航线明细与直达：**"] + tlines
            if site_url:
                dlines.append(f"\n[打开看板]({site_url})")
            sections.append("\n".join(dlines))

        if sections:
            if has_alert_sec and daily_due:
                title = "机票提醒 · 每日摘要"
            elif has_alert_sec:
                title = "机票提醒"
            elif daily_due:
                title = f"{brand}每日摘要"
            elif weekly_due:
                title = f"{brand}每周价格周报"
            else:
                title = "⚠️ 监控健康提醒"
            text = "\n\n".join(sections)

            min_interval = rules.get("push_min_interval_min", 0)
            last_push_s = pstate.get("last_push")
            # 普通事件提醒受最小间隔限制；晨报/周报和失联健康告警有各自独立去重节奏，不被吞掉
            if text and not (daily_due or weekly_due or has_stale_sec) and min_interval and last_push_s:
                try:
                    elapsed_min = (now - datetime.fromisoformat(last_push_s)).total_seconds() / 60
                    if elapsed_min < min_interval:
                        print(f"[推送降噪] 距上次推送仅 {elapsed_min:.1f} 分钟（设定最小间隔 {min_interval} 分钟），"
                              f"本次提醒已合并记录到看板，暂不重复推送微信")
                        text = None
                except ValueError:
                    pass

            if text:
                sent_ok = False
                if token:
                    try:
                        print("PushPlus:", watch.push_pushplus(token, title, text))
                        sent_ok = True
                    except Exception as e:  # noqa: BLE001
                        print("PushPlus 推送失败:", e)
                if wecom:
                    try:
                        print("企业微信:", notify.push_wecom(wecom, text))
                        sent_ok = True
                    except Exception as e:  # noqa: BLE001
                        print("企业微信推送失败:", e)
                if sent_ok:
                    if daily_due:
                        pstate["last_daily"] = today
                    if weekly_due:
                        pstate["last_weekly"] = monday_s
                    if has_stale_sec:
                        pstate["last_stale_alert"] = ts
                    pstate["last_push"] = ts
                    pstate["last_push_title"] = title
                    save_json(DOCS / "data.json", out)
                save_json(DOCS / "data.json", out)


def main():
    """对外入口：跨进程文件锁保证手动抓取、驻留定时与系统计划任务不会同时写 data.json/history。"""
    from flight_core.locks import FileLock, FetchLockBusy
    lock_path = Path(__file__).resolve().parent / "data" / ".fetch.lock"
    try:
        with FileLock(lock_path, blocking=False):
            return _run_fetch()
    except FetchLockBusy:
        print("[跳过] 已有一个抓取任务正在运行，本次不重复抓取（防止并发覆盖数据）。")
        raise SystemExit(3)


if __name__ == "__main__":
    main()