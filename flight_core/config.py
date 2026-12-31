# -*- coding: utf-8 -*-
"""时间窗口与航线地点的统一规范化、校验与修改工具。

设计目标：
1. 用户可以用中文城市名（珠海）或三字码（ZUH）填写出发地/目的地；
2. 修改时间窗口后自动保证 query.end_date >= monitor_window.end（原版常因漏改 end_date 而抓不到后半段）；
3. 修改地点后 label（如“珠海→杭州”）自动跟随更新，不再残留旧的“杭州→玉林”；
4. 同一套逻辑供 GUI 管理器、GitHub Actions 环境变量覆盖、命令行、单元测试使用。
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

from .airports import resolve_code, city_name

DEFAULT_SURCHARGE = 200
MAX_WINDOW_DAYS = 366

# 常用出发机场接驳模板（可在 config.json 的 transfer_templates 中自行改金额与说明）
# cost 为该机场相对出发城市的路面接驳参考成本（元），比价时计入「门到门总价」。
DEFAULT_TRANSFER_TEMPLATES = [
    {"from_airport": "ZUH", "label": "珠海金湾机场（本地出发）", "cost": 0, "note": "珠海本地出发，公交/打车自理"},
    {"from_airport": "CAN", "label": "广州白云机场（城际大巴）", "cost": 100, "note": "珠海至白云机场大巴约¥100，车程2.5~3小时"},
    {"from_airport": "SZX", "label": "深圳宝安机场（城际大巴/船）", "cost": 80, "note": "珠海/周边至深圳机场接驳约¥80，预留2小时以上"},
    {"from_airport": "MFM", "label": "澳门国际机场（港珠澳大桥）", "cost": 130, "note": "港珠澳大桥金巴+口岸接驳约¥130，注意证件有效期"},
    {"from_airport": "HKG", "label": "香港国际机场（跨境船/巴士）", "cost": 200, "note": "跨境快船或直通巴士约¥200，预留过关时间"},
]


def normalize_transfer_templates(raw):
    src = raw if isinstance(raw, list) and raw else DEFAULT_TRANSFER_TEMPLATES
    out, seen = [], set()
    for item in src:
        if not isinstance(item, dict):
            continue
        try:
            code = resolve_code(item.get("from_airport"))
        except ValueError:
            continue
        if code in seen:
            continue
        seen.add(code)
        try:
            cost = _non_negative_int(item.get("cost", 0), "接驳参考成本")
        except ValueError:
            cost = 0
        out.append({
            "from_airport": code,
            "label": str(item.get("label") or f"{city_name(code)}机场接驳").strip(),
            "cost": cost,
            "note": str(item.get("note") or "").strip(),
        })
    return out


def transfer_template_for(cfg, airport_code):
    for t in cfg.get("transfer_templates") or []:
        if t.get("from_airport") == airport_code:
            return t
    return None


def apply_transfer_templates(cfg, indices=None):
    """把接驳模板中的成本与说明套用到草稿航线（indices=None 表示全部航线），返回 (新 cfg, notes)。"""
    c = copy.deepcopy(cfg)
    notes = []
    updated = 0
    for i, r in enumerate(c.get("routes") or []):
        if indices is not None and i not in indices:
            continue
        try:
            fc = resolve_code(r.get("from"))
        except ValueError:
            continue
        t = transfer_template_for(c, fc)
        if not t:
            continue
        r["connect_cost"] = t["cost"]
        r["connect_note"] = t["note"]
        updated += 1
    notes.append(f"已按接驳模板更新 {updated} 条航线的接驳成本与说明。" if updated
                 else "当前出发地均未匹配到接驳模板，可在下方模板表中新增或调整。")
    return normalize_config(c)[0], notes


def build_compare_group(cfg, dest, origins, replace=False):
    """为同一目的地生成多个出发地的比价航线组，写入草稿（不落盘）。

    origins 支持字符串（如 "珠海,广州,深圳" 或 "ZUH CAN MFM"）或字符串列表。
    已存在的同对航线保留原有标签与参数；新航线自动带出对应接驳模板成本。
    """
    import re as _re
    c = copy.deepcopy(cfg)
    try:
        dc = resolve_code(dest)
    except ValueError as exc:
        raise ConfigError(str(exc), {"compare_dest": str(exc)})
    raw_list = _re.split(r"[,，、;；\s]+", origins) if isinstance(origins, str) else list(origins or [])
    origin_codes, bad_tokens, seen_o = [], [], set()
    for tok in raw_list:
        t = str(tok).strip()
        if not t:
            continue
        try:
            oc = resolve_code(t)
        except ValueError:
            bad_tokens.append(t)
            continue
        if oc != dc and oc not in seen_o:
            seen_o.add(oc)
            origin_codes.append(oc)
    if bad_tokens:
        msg = f"以下出发地未识别：{'、'.join(bad_tokens)}"
        raise ConfigError(msg, {"compare_origins": msg})
    if not origin_codes:
        msg = "请至少填写一个与目的地不同的出发地"
        raise ConfigError(msg, {"compare_origins": msg})

    c.setdefault("transfer_templates", DEFAULT_TRANSFER_TEMPLATES)
    existing = {f"{r.get('from')}-{r.get('to')}": r for r in (c.get("routes") or [])}
    group, added, kept = [], 0, 0
    base = {"surcharge": DEFAULT_SURCHARGE}
    for oc in origin_codes:
        pk = f"{oc}-{dc}"
        if pk in existing:
            group.append(existing[pk])
            kept += 1
        else:
            t = transfer_template_for(c, oc)
            kw = {}
            if t:
                kw["connect_cost"] = t["cost"]
                kw["connect_note"] = t["note"]
            nr = build_route(oc, dc, base=base, rules=c.get("rules", {}), **kw)
            group.append(nr)
            added += 1
    notes = [f"已生成目的地为 {city_name(dc)}（{dc}）的 {len(group)} 条比价航线：新增 {added} 条、复用已有 {kept} 条。"]
    if replace:
        c["routes"] = group
        notes.append("已用该比价组替换草稿中原有航线（点击保存后生效）。")
    else:
        existing_keys = set(existing.keys())
        for nr in group:
            pk = f"{nr['from']}-{nr['to']}"
            if pk not in existing_keys:
                c.setdefault("routes", []).append(nr)
                existing_keys.add(pk)
        notes.append("已合并追加到草稿航线列表。")
    out, n2 = normalize_config(c)
    return out, notes + n2


class ConfigError(ValueError):
    """配置校验错误，携带字段名 -> 错误说明，供界面把错误放到对应输入框下方。"""

    def __init__(self, message, fields=None):
        super().__init__(message)
        self.fields = fields or {}


def parse_iso(value, field="日期", field_key=None):
    s = str(value or "").strip()
    try:
        return date.fromisoformat(s)
    except ValueError:
        msg = f"{field}“{s}”格式不正确，应为 YYYY-MM-DD（如 2027-01-20）"
        raise ConfigError(msg, {field_key: msg} if field_key else None)


def auto_label(from_code, to_code):
    return f"{city_name(from_code)}→{city_name(to_code)}"


def build_route(from_input, to_input, base=None, rules=None, **overrides):
    """根据出发地/目的地输入构造一条规范航线配置。可覆盖 label/tag/surcharge 等字段。"""
    base = base or {}
    rules = rules or {}
    fc = resolve_code(from_input)
    tc = resolve_code(to_input)
    if fc == tc:
        raise ValueError(f"出发地与目的地不能相同（都是 {city_name(fc)} {fc}）")

    route = {
        "label": auto_label(fc, tc),
        "from": fc,
        "to": tc,
        "from_name": city_name(fc),
        "to_name": city_name(tc),
        "tag": "",
        "sources": list(base.get("sources") or ["tongcheng", "ctrip"]),
        "surcharge": base.get("surcharge", DEFAULT_SURCHARGE),
        "single_flight": False,
        "enabled": True,
    }
    if base.get("below_price") is not None:
        route["below_price"] = base["below_price"]

    for k, v in overrides.items():
        if v is not None:
            route[k] = v

    # 若改了起终点且未显式指定 label，强制用新起终点生成，避免残留旧地名
    if not overrides.get("label"):
        route["label"] = auto_label(fc, tc)
    else:
        route["label"] = str(overrides["label"]).strip()
    route["from_name"] = city_name(fc)
    route["to_name"] = city_name(tc)
    route["surcharge"] = _non_negative_int(route.get("surcharge"), "机建燃油费")
    if route.get("connect_cost") is not None:
        route["connect_cost"] = _non_negative_int(route["connect_cost"], "接驳费")
    if route.get("below_price") in (None, "", 0, "0"):
        route.pop("below_price", None)
    elif "below_price" in route:
        route["below_price"] = _non_negative_int(route["below_price"], "航线目标价")
    if not route.get("tag"):
        route.pop("tag", None)
    return route


def _non_negative_int(value, name):
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        raise ValueError(f"{name}必须是数字")
    if n < 0:
        raise ValueError(f"{name}不能为负数")
    return n


def normalize_config(cfg, today=None):
    """校验并规范化整份配置，返回 (规范化后的新 cfg, 提示/自动修正信息列表)。

    - 不修改传入的 cfg（深拷贝）
    - 窗口开始晚于结束时自动互换并提示
    - 窗口开始早于今天时自动对齐到今天（票价接口不返回过去日期）
    - 自动保证 query.end_date 不早于监控窗口结束日（也可填 "auto" 表示完全跟随窗口结束日）
    - 支持 config.json 的 from/to 直接写中文城市名，自动解析成三字码
    """
    today = today or date.today()
    c = copy.deepcopy(cfg)
    if "monitor_window" not in c and "window" in c:
        c["monitor_window"] = c["window"]
    notes = []

    win = c.setdefault("monitor_window", {})
    b = parse_iso(win.get("begin"), "监控开始日期", "begin")
    e = parse_iso(win.get("end"), "监控结束日期", "end")
    if b > e:
        b, e = e, b
        notes.append("监控开始日期晚于结束日期，已自动互换。")
    if e < today:
        msg = f"监控结束日期 {e.isoformat()} 早于今天 {today.isoformat()}，接口无法查询已过去的日期"
        raise ConfigError(msg, {"end": msg})
    if b < today:
        notes.append(f"监控开始日期 {b.isoformat()} 早于今天，已自动调整为今天 {today.isoformat()}。")
        b = today
    if (e - b).days > MAX_WINDOW_DAYS:
        msg = f"监控窗口跨度不能超过 {MAX_WINDOW_DAYS} 天"
        raise ConfigError(msg, {"end": msg})
    c["monitor_window"] = {"begin": b.isoformat(), "end": e.isoformat()}

    q = c.setdefault("query", {})
    raw_end = str(q.get("end_date") or "").strip().lower()
    if raw_end in ("", "auto"):
        q_end = e
    else:
        q_end = parse_iso(q.get("end_date"), "抓取截止日期 query.end_date", "end_date")
        if q_end < e:
            notes.append(f"抓取截止日期原配置 {q_end.isoformat()} 早于窗口结束日，已自动调整为 {e.isoformat()}。")
            q_end = e
    if q_end < today:
        q_end = today
    q["end_date"] = q_end.isoformat()

    rules = c.setdefault("rules", {})
    for k, label, default in (("below_price", "目标裸票价", 1000), ("drop_min", "最小降价金额", 30),
                              ("rise_min", "最小涨价金额", 50)):
        try:
            rules[k] = _non_negative_int(rules.get(k, default), label)
        except ValueError as exc:
            raise ConfigError(str(exc), {k: str(exc)})
    for key, label, default in (("drop_pct", "降价提醒比例", 0.1), ("rise_pct", "涨价提醒比例", 0.15)):
        try:
            v = float(rules.get(key, default))
        except (TypeError, ValueError):
            raise ConfigError(f"{label}必须是数字", {key: f"{label}请输入 0~1 的小数，如 0.10"})
        if v < 0 or v > 1:
            raise ConfigError(f"{label}应在 0~1 之间（如 0.10 表示 10%）", {key: f"{label}应在 0~1 之间"})
        rules[key] = v
    for key, label, default, lo, hi in (
            ("alert_percentile", "历史低分位提醒阈值", 20, 0, 100),
            ("push_min_interval_min", "推送最小间隔分钟数", 0, 0, 720)):
        try:
            iv = int(rules.get(key, default))
        except (TypeError, ValueError):
            raise ConfigError(f"{label}必须是整数", {key: f"{label}请输入整数"})
        if not (lo <= iv <= hi):
            raise ConfigError(f"{label}应在 {lo}~{hi} 之间", {key: f"范围 {lo}~{hi}"})
        rules[key] = iv
    fm = rules.get("flight_mode", "direct")
    if fm not in ("direct", "all"):
        raise ConfigError("默认行程类型不合法", {"flight_mode": "请选择 direct（只看直飞）或 all（含中转）"})
    rules["flight_mode"] = fm

    # 晨报时间：留空 "" 表示沿用旧行为（非免打扰时段第一次抓取即发），也可设 "08:00" 等 HH:MM
    from .rules import valid_hhmm as _valid_hhmm
    dt_s = str(rules.get("daily_digest_time", "") or "").strip()
    if dt_s and not _valid_hhmm(dt_s):
        raise ConfigError("晨报时间格式应为 HH:MM（如 08:00），或留空", {"daily_digest_time": "格式应为 HH:MM 或留空"})
    rules["daily_digest_time"] = dt_s
    rules["weekly_digest"] = bool(rules.get("weekly_digest", True))
    try:
        wday = int(rules.get("weekly_digest_day", 1))
    except (TypeError, ValueError):
        raise ConfigError("周报星期应为 1~7 的整数", {"weekly_digest_day": "1 表示周一，7 表示周日"})
    if not (1 <= wday <= 7):
        raise ConfigError("周报星期应在 1~7 之间（1=周一）", {"weekly_digest_day": "范围 1~7"})
    rules["weekly_digest_day"] = wday
    wt_s = str(rules.get("weekly_digest_time", "09:00") or "09:00").strip()
    if not _valid_hhmm(wt_s):
        raise ConfigError("周报时间格式应为 HH:MM（如 09:00）", {"weekly_digest_time": "格式应为 HH:MM"})
    rules["weekly_digest_time"] = wt_s
    try:
        npct = float(rules.get("near_target_pct", 0.05))
    except (TypeError, ValueError):
        raise ConfigError("接近心理价提醒比例必须是数字", {"near_target_pct": "如 0.05 表示高于心理价 5% 以内预告，0 关闭"})
    if not (0 <= npct <= 0.5):
        raise ConfigError("接近心理价提醒比例应在 0~0.5 之间", {"near_target_pct": "范围 0~0.5，0 表示关闭"})
    rules["near_target_pct"] = npct
    for hk, hl, hd, hlo, hhi in (
            ("stale_alert_hours", "监控失联告警小时数", 3, 1, 48),
            ("stale_alert_interval_hours", "失联告警最小间隔小时数", 6, 1, 72)):
        try:
            hiv = int(rules.get(hk, hd))
        except (TypeError, ValueError):
            raise ConfigError(f"{hl}必须是整数", {hk: "请输入整数小时数"})
        if not (hlo <= hiv <= hhi):
            raise ConfigError(f"{hl}应在 {hlo}~{hhi} 之间", {hk: f"范围 {hlo}~{hhi}"})
        rules[hk] = hiv

    fp = c.setdefault("fetch_policy", {})
    for fk, default, lo, hi in (("polite_min_s", 1.5, 0, 30), ("polite_max_s", 3.5, 0, 60)):
        try:
            fv = float(fp.get(fk, default))
        except (TypeError, ValueError):
            raise ConfigError("抓取间隔秒数必须是数字", {fk: "请输入 0~30 的数字（秒）"})
        if not (lo <= fv <= hi):
            raise ConfigError("抓取间隔秒数超出合理范围", {fk: "建议范围 0~30 秒"})
        fp[fk] = fv
    if fp["polite_max_s"] < fp["polite_min_s"]:
        fp["polite_max_s"] = fp["polite_min_s"]
    try:
        fp["backoff_base_min"] = int(fp.get("backoff_base_min", 30))
    except (TypeError, ValueError):
        raise ConfigError("退避基础分钟数必须是整数", {"backoff_base_min": "请输入整数"})
    if not (1 <= fp["backoff_base_min"] <= 240):
        raise ConfigError("退避基础分钟数应在 1~240 分钟之间", {"backoff_base_min": "范围 1~240"})

    c["transfer_templates"] = normalize_transfer_templates(c.get("transfer_templates"))

    routes_in = c.get("routes") or []
    if not isinstance(routes_in, list):
        raise ValueError("routes 必须是列表")

    norm_routes, seen_keys = [], set()
    for idx, r in enumerate(routes_in):
        if not isinstance(r, dict):
            raise ConfigError(f"第 {idx + 1} 条航线格式错误")
        overrides = {}
        for k in ("label", "tag", "sources", "surcharge", "connect_cost",
                  "connect_note", "single_flight", "below_price", "enabled"):
            if k in r:
                overrides[k] = r[k]
        try:
            fc = resolve_code(r.get("from"))
        except ValueError as exc:
            raise ConfigError(str(exc), {f"from_{idx}": str(exc)})
        try:
            tc = resolve_code(r.get("to"))
        except ValueError as exc:
            raise ConfigError(str(exc), {f"to_{idx}": str(exc)})
        try:
            nr = build_route(fc, tc, base=r, rules=rules, **overrides)
        except ValueError as exc:
            raise ConfigError(str(exc), {f"to_{idx}": str(exc)})
        if not str(r.get("label") or "").strip():
            nr["label"] = auto_label(nr["from"], nr["to"])
        key = f"{nr['from']}-{nr['to']}"
        if key in seen_keys:
            # 重复航线合并前先去重（保留第一条，避免同一航线抓两遍浪费请求）
            notes.append(f"航线 {nr['label']}（{key}）重复，已自动合并去重。")
            continue
        seen_keys.add(key)
        nr["key"] = key  # 运行时辅助键，保存 JSON 时会去掉
        norm_routes.append(nr)

    c["routes"] = [{k: v for k, v in r.items() if k != "key"} for r in norm_routes]
    enabled_n = sum(1 for r in c["routes"] if r.get("enabled", True))
    if not enabled_n:
        msg = "至少需要保留 1 条已启用的航线"
        raise ConfigError(msg, {"routes": msg})
    return c, notes


def clean_for_save(cfg):
    """写回 config.json 前去掉运行时辅助字段（保留 _ 前缀之外的正式字段）。"""
    c = copy.deepcopy(cfg)
    for r in c.get("routes", []):
        r.pop("key", None)
        r.pop("from_name", None)
        r.pop("to_name", None)
        try:
            r["from"] = resolve_code(r.get("from"))
            r["to"] = resolve_code(r.get("to"))
        except ValueError:
            pass  # 非法城市名留给 save_config 的 normalize_config 做字段级报错
    return c


def shift_window(cfg, days, today=None):
    """把监控窗口整体平移 days 天（可为负），返回 (新 cfg, notes)。"""
    c = copy.deepcopy(cfg)
    d0 = timedelta(days=int(days))
    b = date.fromisoformat(c["monitor_window"]["begin"]) + d0
    e = date.fromisoformat(c["monitor_window"]["end"]) + d0
    c["monitor_window"] = {"begin": b.isoformat(), "end": e.isoformat()}
    return normalize_config(c, today=today)


def replace_origins(cfg, new_from, only_enabled=True):
    """一键把所有航线（默认仅启用中的）的出发地改成 new_from，返回 (新 cfg, notes)。"""
    c = copy.deepcopy(cfg)
    fc = resolve_code(new_from)
    skipped = []
    connect_reset = False
    new_routes = []
    for r in c.get("routes", []):
        if only_enabled and not r.get("enabled", True):
            new_routes.append(r)
            continue
        tc = resolve_code(r["to"])
        if tc == fc:
            skipped.append(auto_label(fc, tc))
            r["enabled"] = False
            new_routes.append(r)
            continue
        overrides = {k: r[k] for k in ("surcharge", "connect_cost", "connect_note",
                                      "below_price", "sources", "enabled") if k in r}
        tpl_cfg = c if c.get("transfer_templates") else {
            **c, "transfer_templates": DEFAULT_TRANSFER_TEMPLATES}
        old_t = transfer_template_for(tpl_cfg, r.get("from"))
        new_t = transfer_template_for(tpl_cfg, fc)
        if old_t or new_t:
            # 出发地端接驳说明跟随出发机场，不能把原机场的大巴/金巴说明带到新出发地
            if new_t:
                overrides["connect_cost"] = new_t["cost"]
                overrides["connect_note"] = new_t["note"]
            else:
                overrides["connect_cost"] = 0
                overrides.pop("connect_note", None)
            connect_reset = True
        nr = build_route(fc, tc, base=r, rules=c.get("rules", {}), **overrides)
        new_routes.append(nr)
    # 去重（换出发地后可能与已有航线撞车）
    dedup, seen = [], set()
    for r in new_routes:
        k = (r["from"], r["to"])
        if k in seen:
            continue
        seen.add(k)
        dedup.append(r)
    c["routes"] = dedup
    notes = []
    if skipped:
        notes.append(f"以下航线因出发地=目的地已自动停用：{'、'.join(skipped)}")
    notes.append(f"已把航线出发地统一改为 {city_name(fc)}（{fc}）。")
    if connect_reset:
        notes.append("接驳成本与说明已随新出发地自动调整，不再沿用原出发机场的接驳文案。")
    return normalize_config(c)[0], notes


def invert_route(route, cfg):
    """把一条航线的出发地和目的地对调（用于加返程），返回新航线 dict。"""
    return build_route(route["to"], route["from"], base=route, rules=cfg.get("rules", {}),
                       surcharge=route.get("surcharge"), below_price=route.get("below_price"))


def apply_env_overrides(cfg, env=None, today=None):
    """GitHub Actions 手动触发时通过环境变量临时覆盖时间/地点（不改写 config.json 文件本身）。

    支持的环境变量：
      FW_BEGIN_DATE  监控开始日期 YYYY-MM-DD
      FW_END_DATE    监控结束日期 YYYY-MM-DD
      FW_FROM        把所有启用航线的出发地替换为该城市（中文或三字码）
      FW_PAIRS       直接指定航线列表，逗号分隔的 出发-到达，如 "ZUH-HGH,HGH-YLX"
    """
    import os
    env = os.environ if env is None else env
    c = copy.deepcopy(cfg)
    notes = []
    win = dict(c.get("monitor_window") or {})
    if env.get("FW_BEGIN_DATE", "").strip():
        win["begin"] = env["FW_BEGIN_DATE"].strip()
    if env.get("FW_END_DATE", "").strip():
        win["end"] = env["FW_END_DATE"].strip()
    c["monitor_window"] = win

    pairs = env.get("FW_PAIRS", "").strip()
    if pairs:
        old_by_key = {f"{r['from']}-{r['to']}": r for r in c.get("routes", [])}
        new_routes = []
        for part in pairs.replace("；", ",").replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            sep = "-" if "-" in part else ("→" if "→" in part else None)
            if not sep:
                raise ValueError(f"FW_PAIRS 片段“{part}”格式不对，应为 出发-到达（如 ZUH-HGH）")
            f_in, t_in = [x.strip() for x in part.split(sep, 1)]
            fcode, tcode = resolve_code(f_in), resolve_code(t_in)
            k = f"{fcode}-{tcode}"
            base = old_by_key.get(k, {})
            new_routes.append(build_route(fcode, tcode, base=base, rules=c.get("rules", {}),
                                          surcharge=base.get("surcharge", 200),
                                          connect_cost=base.get("connect_cost"),
                                          below_price=base.get("below_price"),
                                          single_flight=base.get("single_flight", False)))
        c["routes"] = new_routes
        notes.append(f"按环境变量 FW_PAIRS 使用 {len(new_routes)} 条临时航线。")
    elif env.get("FW_FROM", "").strip():
        c, n = replace_origins(c, env["FW_FROM"].strip())
        notes.extend(n)

    c, norm_notes = normalize_config(c, today=today)
    return c, notes + norm_notes
