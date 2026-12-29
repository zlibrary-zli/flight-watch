#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
机票价格监控（自用，多平台）
数据源：
  - 同程：机票价格日历接口（直飞航线逐日最低价，一次请求覆盖整段日期）
  - 携程：H5 最低价日历接口（逐日最低价；非直飞日会是中转组合价，入库前会过滤）
存储：SQLite（data/prices.db），每条价格带 source 字段标明平台
推送：企业微信群机器人 / PushPlus（环境变量配置）

用法：
  python watch.py                 # 抓取一次 -> 入库 -> 分析 -> 控制台输出（可推送）
  python watch.py --report        # 不联网，看本地最新快照并刷新看板
  python watch.py --history HGH-YLX 2027-01-28   # 查看某天各平台价格历史
  python watch.py --no-push       # 本次只打印，不推送
  python watch.py --open          # 跑完自动打开看板
"""

import argparse
import json
import os
import sqlite3
import sys
import webbrowser
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
from flight_core import config as config_tool, rules as domain_rules, sources, notify, board  # noqa: E402
from flight_core.airports import city_name  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCHEMA = """
CREATE TABLE IF NOT EXISTS price_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    route      TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'tongcheng',
    fetched_at TEXT NOT NULL,
    fly_date   TEXT NOT NULL,
    price      INTEGER NOT NULL,
    flightno   TEXT,
    dep_time   TEXT,
    arr_time   TEXT,
    discount   REAL
);
CREATE INDEX IF NOT EXISTS idx_ph_route_date ON price_history(route, source, fly_date);
CREATE INDEX IF NOT EXISTS idx_ph_fetched ON price_history(fetched_at);

CREATE TABLE IF NOT EXISTS alerts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    route    TEXT NOT NULL,
    source   TEXT NOT NULL DEFAULT 'tongcheng',
    fly_date TEXT NOT NULL,
    kind     TEXT NOT NULL,
    price    INTEGER NOT NULL,
    sent_at  TEXT NOT NULL,
    UNIQUE(route, source, fly_date, kind, price)
);
"""


def log(msg=""):
    print(msg, flush=True)


def load_config(path, normalize=True, today=None):
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    if not normalize:
        return raw
    cfg, notes = config_tool.normalize_config(raw, today=today)
    for n in notes:
        log(f"  [配置提示] {n}")
    return cfg


def save_config(path, cfg, backup=True):
    """原子写入 config.json（先写临时文件再替换，避免写一半损坏）。"""
    path = Path(path)
    if backup and path.exists():
        (path.parent / (path.name + ".bak")).write_text(
            path.read_text(encoding="utf-8"), encoding="utf-8")
    clean = config_tool.clean_for_save(cfg)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def week_cn(iso_date):
    return domain_rules.week_cn(iso_date)


def fetch_tongcheng(route, cfg):
    return sources.fetch_tongcheng(route, cfg)


def fetch_ctrip(route, cfg):
    return sources.fetch_ctrip(route, cfg)


# ---------- 存储 ----------

def migrate(con):
    cols = [r[1] for r in con.execute("PRAGMA table_info(price_history)")]
    if "source" not in cols:
        con.execute("ALTER TABLE price_history ADD COLUMN source TEXT NOT NULL DEFAULT 'tongcheng'")
    acols = [r[1] for r in con.execute("PRAGMA table_info(alerts)")]
    if "source" not in acols:
        con.executescript("""
        ALTER TABLE alerts RENAME TO alerts_old;
        CREATE TABLE alerts (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            route    TEXT NOT NULL,
            source   TEXT NOT NULL DEFAULT 'tongcheng',
            fly_date TEXT NOT NULL,
            kind     TEXT NOT NULL,
            price    INTEGER NOT NULL,
            sent_at  TEXT NOT NULL,
            UNIQUE(route, source, fly_date, kind, price)
        );
        INSERT INTO alerts(route, source, fly_date, kind, price, sent_at)
            SELECT route, 'tongcheng', fly_date, kind, price, sent_at FROM alerts_old;
        DROP TABLE alerts_old;
        """)
    con.commit()


def db_connect(cfg, config_dir):
    db_path = Path(cfg.get("db_path", "data/prices.db"))
    if not db_path.is_absolute():
        db_path = config_dir / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    migrate(con)
    return con, db_path


def parse_price(value):
    return domain_rules.parse_price(value)


def store_rows(con, key, source, fetched_at, rows):
    payload = []
    for r in rows:
        p = parse_price(r.get("price"))
        if p is None or not r.get("flydate"):
            continue
        try:
            disc = float(r.get("discount")) if r.get("discount") not in (None, "") else None
        except (TypeError, ValueError):
            disc = None
        payload.append((key, source, fetched_at, r["flydate"], p, r.get("flightno"),
                        r.get("flytime"), r.get("arrtime"), disc))
    con.executemany(
        "INSERT INTO price_history(route, source, fetched_at, fly_date, price, flightno, dep_time, arr_time, discount) "
        "VALUES (?,?,?,?,?,?,?,?,?)", payload)
    con.commit()
    return len(payload)


def known_direct_dates(con, key, win):
    """同程历史里出现过的直飞日。携程在非直飞日只返回中转组合价，必须按直飞日过滤。"""
    cur = con.execute(
        "SELECT DISTINCT fly_date FROM price_history WHERE route=? AND source='tongcheng' "
        "AND fly_date BETWEEN ? AND ?", (key, win["begin"], win["end"]))
    return {d for d, in cur}


def previous_snapshot(con, key, source, before_ts):
    row = con.execute(
        "SELECT MAX(fetched_at) FROM price_history WHERE route=? AND source=? AND fetched_at<?",
        (key, source, before_ts)).fetchone()
    prev_ts = row[0]
    if not prev_ts:
        return {}
    cur = con.execute(
        "SELECT fly_date, MIN(price) FROM price_history "
        "WHERE route=? AND source=? AND fetched_at=? GROUP BY fly_date",
        (key, source, prev_ts))
    return {d: p for d, p in cur}


def historical_min(con, key, source, fly_date, lookback_days, before_ts):
    since = (datetime.now() - timedelta(days=lookback_days)).isoformat(timespec="seconds")
    row = con.execute(
        "SELECT MIN(price), COUNT(DISTINCT fetched_at) FROM price_history "
        "WHERE route=? AND source=? AND fly_date=? AND fetched_at>=? AND fetched_at<?",
        (key, source, fly_date, since, before_ts)).fetchone()
    return row[0], row[1] or 0


def record_alert(con, key, source, fly_date, kind, price):
    cur = con.execute(
        "INSERT OR IGNORE INTO alerts(route, source, fly_date, kind, price, sent_at) "
        "VALUES (?,?,?,?,?,?)",
        (key, source, fly_date, kind, price, datetime.now().isoformat(timespec="seconds")))
    con.commit()
    return cur.rowcount == 1


def analyze_route(con, route, source, data, fetched_at, cfg):
    """单一来源：记录基线并触发规则提醒，返回窗口内明细。"""
    key = domain_rules.route_key(route)
    win = cfg["monitor_window"]
    rules = cfg["rules"]
    prev = previous_snapshot(con, key, source, fetched_at)
    baseline = not prev

    by_date = {}
    seen = {r.get("flydate") for r in data if r.get("flydate")}
    for r in data:
        d = r.get("flydate")
        p = parse_price(r.get("price"))
        if not d or p is None:
            continue
        by_date[d] = {
            "date": d,
            "week": r.get("week") or week_cn(d),
            "flightno": r.get("flightno", ""),
            "dep": domain_rules.clock(r.get("flytime")),
            "arr": domain_rules.clock(r.get("arrtime")),
            "price": p,
            "discount": domain_rules.discount_text(r.get("discount")),
        }

    window = {d: v for d, v in sorted(by_date.items()) if win["begin"] <= d <= win["end"]}
    below = route.get("below_price", rules["below_price"])
    alerts = []
    alerted_dates = set()
    for d, item in (window.items() if not baseline else []):
        p = item["price"]
        if domain_rules.match_target(p, below):
            if record_alert(con, key, source, d, "target", p):
                alerts.append({**item, "source": source, "kind": "target",
                               "desc": f"低于目标价 ¥{below}"})
                alerted_dates.add(d)
        if domain_rules.match_drop(prev.get(d), p, rules):
            if record_alert(con, key, source, d, "drop", p):
                alerts.append({**item, "source": source, "kind": "drop",
                               "desc": f"较上次下降 ¥{prev[d] - p}（原 ¥{prev[d]}）"})
                alerted_dates.add(d)
        if domain_rules.match_rise(prev.get(d), p, rules):
            if record_alert(con, key, source, d, "rise", p):
                alerts.append({**item, "source": source, "kind": "rise",
                               "desc": f"较上次上涨 ¥{p - prev[d]}（原 ¥{prev[d]}）"})
                alerted_dates.add(d)
        low, samples = historical_min(con, key, source, d, rules["lookback_days"], fetched_at)
        if low is not None and p < low and samples >= 3 and d not in alerted_dates:
            if record_alert(con, key, source, d, "low", p):
                alerts.append({**item, "source": source, "kind": "low", "desc": "近段历史新低"})

    today = date.today().isoformat()
    for d in sorted(prev):
        if not by_date:  # 本次该来源没拿到任何数据，不能当成"航班消失"
            break
        if not (win["begin"] <= d <= win["end"]) or d < today or d in seen:
            continue
        if record_alert(con, key, source, d, "gone", 0):
            alerts.append({"date": d, "week": "", "flightno": "", "dep": "", "arr": "",
                           "price": 0, "discount": "", "source": source, "kind": "gone",
                           "desc": "该日期已查不到航班（可能售罄或调整）"})

    return window, alerts


# ---------- 汇总与展示 ----------

def est_total(route, price):
    return domain_rules.est_total(route, price)


def fmt_console(route, merged, alerts, cfg):
    win = cfg["monitor_window"]
    srcs = route.get("sources", ["tongcheng"])
    names = [domain_rules.source_name(s) for s in srcs]
    lines = [f"\n=== {route['label']}（{domain_rules.route_key(route)}） 窗口 {win['begin']} ~ {win['end']} ==="]
    if not merged:
        lines.append("  窗口期内没有可用航班。")
        return "\n".join(lines)
    head = "  日期       周几  航班      起飞   降落  " + "".join(f"{n:>7}" for n in names) + "   更低"
    lines.append(head)
    for d, m in merged.items():
        cells = "".join(
            f"{('¥' + str(m['prices'][s])) if s in m['prices'] else '—':>7}" for s in srcs)
        low, winners = domain_rules.best_of(m, srcs)
        if low is None:
            best_txt = "—"
        elif len(winners) == len(srcs) and len(srcs) > 1:
            best_txt = "持平"
        elif len(winners) > 1:
            best_txt = "持平(" + "/".join(domain_rules.source_name(s) for s in winners) + ")"
        else:
            best_txt = domain_rules.source_name(winners[0])
        lines.append(f"  {d}  {m['week']}  {(m['flightno'] or ''):<8} {m['dep'] or '--:--'}  "
                     f"{m['arr'] or '--:--'}  {cells}   {best_txt}")
    low_all = None
    for m in merged.values():
        p, winners = domain_rules.best_of(m, srcs)
        if p is not None and (low_all is None or p < low_all[0]):
            low_all = (p, winners, m["date"])
    if low_all:
        p, winners, d = low_all
        who = "/".join(domain_rules.source_name(s) for s in winners)
        note = f"  窗口最低：{d} ¥{p}（{who}），总价约 ¥{est_total(route, p)}"
        if route.get("connect_note"):
            note += f"，另加{route['connect_note']}约 ¥{route.get('connect_cost', 0)}"
        lines.append(note)
    if alerts:
        lines.append("  触发提醒：")
        for a in alerts:
            price_txt = f"¥{a['price']}  " if a["kind"] != "gone" else ""
            week_txt = f"（{a['week']}）" if a["week"] else ""
            lines.append(f"    - [{domain_rules.source_name(a['source'])}] {a['date']}{week_txt}{price_txt}{a['desc']}")
    else:
        lines.append("  本次无新提醒。")
    return "\n".join(lines)


def fmt_push(all_results, cfg):
    now = datetime.now().strftime("%m-%d %H:%M")
    lines = [f"### 机票监控 {now}"]
    any_alert = False
    for route, merged, alerts in all_results:
        srcs = route.get("sources", ["tongcheng"])
        lines.append(f"\n**{route['label']}**")
        if not merged:
            lines.append("窗口内无航班")
            continue
        low_all = None
        for m in merged.values():
            p, winners = domain_rules.best_of(m, srcs)
            if p is not None and (low_all is None or p < low_all[0]):
                low_all = (p, winners, m)
        if low_all:
            p, winners, m = low_all
            who = "/".join(domain_rules.source_name(s) for s in winners)
            lines.append(f"窗口最低 ¥{p}（{m['date']} {m['week']} · {who}，"
                         f"总价约 ¥{est_total(route, p)}）")
        for a in alerts[:6]:
            any_alert = True
            price_txt = f"¥{a['price']}，" if a["kind"] != "gone" else ""
            lines.append(f"> [{domain_rules.source_name(a['source'])}] {a['date']} {price_txt}{a['desc']}")
        if len(alerts) > 6:
            any_alert = True
            lines.append(f"> 另有 {len(alerts) - 6} 条提醒，用 --report 查看")
    if not any_alert:
        lines.append("\n（本次无触发规则的变动）")
    return "\n".join(lines)


# ---------- 推送 ----------

def push_pushplus(token, title, text):
    return notify.push_pushplus(token, title, text)


def maybe_push(cfg, text, has_alerts, no_push):
    if no_push:
        return
    if not has_alerts and not cfg.get("push_daily", False):
        return
    wecom = os.environ.get(cfg["push"].get("wecom_webhook_env", "WECOM_WEBHOOK"), "").strip()
    token = os.environ.get(cfg["push"].get("pushplus_env", "PUSHPLUS_TOKEN"), "").strip()
    title = "机票提醒"
    if wecom:
        try:
            log(f"  企业微信推送：{notify.push_wecom(wecom, text)}")
        except Exception as e:  # noqa: BLE001
            log(f"  企业微信推送失败：{e}")
    if token:
        try:
            log(f"  PushPlus 推送：{push_pushplus(token, title, text)}")
        except Exception as e:  # noqa: BLE001
            log(f"  PushPlus 推送失败：{e}")
    if not wecom and not token:
        log("  （未配置推送渠道，本次只打印。参见 README 配置 PUSHPLUS_TOKEN 或 WECOM_WEBHOOK）")


# ---------- HTML 看板 ----------






def _latest_two(con, key, source):
    ts = con.execute(
        "SELECT MAX(fetched_at) FROM price_history WHERE route=? AND source=?",
        (key, source)).fetchone()[0]
    if not ts:
        return None, [], {}
    rows = con.execute(
        "SELECT fly_date, price, flightno, dep_time, arr_time, discount "
        "FROM price_history WHERE route=? AND source=? AND fetched_at=? ORDER BY fly_date",
        (key, source, ts)).fetchall()
    prev_ts = con.execute(
        "SELECT MAX(fetched_at) FROM price_history WHERE route=? AND source=? AND fetched_at<?",
        (key, source, ts)).fetchone()[0]
    prev = {}
    if prev_ts:
        prev = {d: p for d, p in con.execute(
            "SELECT fly_date, MIN(price) FROM price_history "
            "WHERE route=? AND source=? AND fetched_at=? GROUP BY fly_date",
            (key, source, prev_ts))}
    return ts, rows, prev












# ---------- 命令 ----------

def _refresh_local_board(config_dir):
    """统一刷新内联数据看板 docs/local.html（不再维护旧版 report.html 两套样式）。"""
    docs_dir = Path(config_dir) / "docs"
    if not (docs_dir / "data.json").exists():
        log(f"\n提示：{docs_dir / 'data.json'} 尚不存在（新架构看板由 web_fetch.py 生成）。"
            f"可运行 python web_fetch.py 或在控制台点「立即抓取」后查看 local.html；本次控制台与 SQLite 历史已更新。")
        return None
    p = render_inline_board(docs_dir=docs_dir)
    log(f"\n统一本地看板已刷新：{p}")
    return p


def cmd_once(cfg, config_dir, no_push):
    con, db_path = db_connect(cfg, config_dir)
    fetched_at = datetime.now().isoformat(timespec="seconds")
    log(f"抓取时间 {fetched_at}，数据库 {db_path}")
    results = []
    for route in cfg["routes"]:
        if not route.get("enabled", True):
            continue
        key = domain_rules.route_key(route)
        srcs = route.get("sources", ["tongcheng"])
        latest = {}
        all_alerts = []
        tongcheng_dates = set()

        for source in srcs:
            try:
                if source == "tongcheng":
                    data = fetch_tongcheng(route, cfg)
                    tongcheng_dates = {r.get("flydate") for r in data if r.get("flydate")}
                elif source == "ctrip":
                    raw = fetch_ctrip(route, cfg)
                    win = cfg["monitor_window"]
                    direct = tongcheng_dates or known_direct_dates(con, key, win)
                    if route.get("single_flight") and not direct:
                        raise RuntimeError(f"{route['label']} / 携程：无法确认直飞日，跳过（避免把中转价当直飞）")
                    data = [r for r in raw
                            if win["begin"] <= r["flydate"] <= win["end"]
                            and (not direct or r["flydate"] in direct)]
                    log(f"  {route['label']} / 携程：窗口内保留 {len(data)} 天（已过滤中转日）")
                else:
                    log(f"  未知数据源 {source}，跳过")
                    continue
            except Exception as e:  # noqa: BLE001
                log(f"  [{domain_rules.source_name(source)}] {e}")
                continue
            n = store_rows(con, key, source, fetched_at, data)
            log(f"  {route['label']} / {domain_rules.source_name(source)}：入库 {n} 条")
            window, alerts = analyze_route(con, route, source, data, fetched_at, cfg)
            latest[source] = window
            all_alerts.extend(alerts)

        merged = domain_rules.merge_sources(latest)
        log(fmt_console(route, merged, all_alerts, cfg))
        if merged or all_alerts:
            results.append((route, merged, all_alerts))

    con.close()
    report_path = _refresh_local_board(config_dir)
    if results:
        text = fmt_push(results, cfg)
        has_alerts = any(a for _, _, a in results)
        maybe_push(cfg, text, has_alerts, no_push)
    return report_path


def cmd_report(cfg, config_dir):
    con, db_path = db_connect(cfg, config_dir)
    log(f"数据库 {db_path}")
    for route in cfg["routes"]:
        if not route.get("enabled", True):
            continue
        key = domain_rules.route_key(route)
        srcs = route.get("sources", ["tongcheng"])
        latest = {}
        for source in srcs:
            ts, rows, prev = _latest_two(con, key, source)
            if not ts:
                continue
            win = cfg["monitor_window"]
            latest[source] = {r[0]: {"date": r[0], "week": week_cn(r[0]), "flightno": r[2],
                                     "dep": domain_rules.clock(r[3]), "arr": domain_rules.clock(r[4]), "price": r[1],
                                     "discount": domain_rules.discount_text(r[5])}
                              for r in rows if win["begin"] <= r[0] <= win["end"]}
        log(fmt_console(route, domain_rules.merge_sources(latest), [], cfg))
    con.close()
    return _refresh_local_board(config_dir)


def cmd_history(cfg, config_dir, key, fly_date):
    con, _ = db_connect(cfg, config_dir)
    rows = con.execute(
        "SELECT source, fetched_at, price, flightno FROM price_history "
        "WHERE route=? AND fly_date=? ORDER BY source, fetched_at", (key, fly_date))
    log(f"{key} {fly_date} 的历史：")
    for source, ts, p, fno in rows:
        log(f"  [{domain_rules.source_name(source)}] {ts}  ¥{p}  {fno or ''}")
    con.close()


def render_inline_board(data=None, docs_dir=None, out_path=None):
    """把 data.json 内联进 docs/index.html，生成双击即可打开的本地看板 local.html。"""
    return board.render_inline_board(data=data, docs_dir=docs_dir, out_path=out_path)


def main():
    ap = argparse.ArgumentParser(description="机票价格监控（多平台）")
    ap.add_argument("--config", default=str(BASE_DIR / "config.json"))
    ap.add_argument("--report", action="store_true", help="只看本地最新快照")
    ap.add_argument("--board", action="store_true", help="生成/刷新内联数据的完整本地看板 docs/local.html")
    ap.add_argument("--history", nargs=2, metavar=("ROUTE", "DATE"),
                    help="查看价格历史，如 HGH-YLX 2027-01-28")
    ap.add_argument("--no-push", action="store_true", help="本次只打印不推送")
    ap.add_argument("--test-push", action="store_true", help="发送一条测试推送后退出")
    ap.add_argument("--open", action="store_true", help="生成看板后用浏览器打开")
    args = ap.parse_args()

    cfg_path = Path(args.config)
    cfg = load_config(cfg_path)
    config_dir = cfg_path.resolve().parent

    if args.board:
        p = render_inline_board()
        log(f"本地看板已生成：{p}")
        if args.open:
            webbrowser.open(p.as_uri())
        return

    if args.test_push:
        text = ("### 机票监控测试\n\n收到这条消息说明推送配置成功了。\n\n"
                + datetime.now().strftime("%Y-%m-%d %H:%M"))
        maybe_push(cfg, text, True, False)
        return

    path = None
    if args.report:
        path = cmd_report(cfg, config_dir)
    elif args.history:
        cmd_history(cfg, config_dir, args.history[0], args.history[1])
    else:
        path = cmd_once(cfg, config_dir, args.no_push)
    if args.open and path:
        webbrowser.open(path.as_uri())


if __name__ == "__main__":
    main()
