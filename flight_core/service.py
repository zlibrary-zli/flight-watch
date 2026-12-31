# -*- coding: utf-8 -*-
"""本地应用深模块 FlightService：把机票监控的所有本地动作收敛到一个窄接口。

接口（调用方与测试只跨过这一层，无需关心文件布局、锁、子进程、编码与密钥文件）：
- overview() / chart_series() / logs(since)
- preview_op(draft_cfg, op, **args)   纯内存预演窗口/地点修改，不落盘
- save_config(cfg, secrets=None, local=None)  校验后原子保存并备份，返回 (cfg, notes)
- save_local_settings(patch)          立即保存定时抓取开关/间隔
- start_fetch() / cancel_fetch()      后台抓取进程（互斥锁防重入，支持取消）
- test_push(token=None, webhook=None) 真实发送一条测试推送并校验渠道返回码
- git_status() / launch_git_push(remote_url) 仓库来源诊断与交互式安全推送
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import date, datetime
from pathlib import Path

from . import airports, board, config as config_tool, notify, rules as domain_rules
from .airports import all_city_map

UPSTREAM_SLUG = "icecode03/flight-watch"


def _resolve_history_file(docs_dir):
    """优先读新位置 data/history.jsonl（不进 Pages 部署包），兼容旧的 docs/history.jsonl。"""
    docs_dir = Path(docs_dir)
    new_p = docs_dir.parent / "data" / "history.jsonl"
    return new_p if new_p.exists() else (docs_dir / "history.jsonl")


def _atomic_write_text(path: Path, text: str, backup=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and path.exists():
        (path.parent / (path.name + ".bak")).write_text(
            path.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default=None):
    if not path.exists():
        return {} if default is None else default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {} if default is None else default


class FlightService:
    def __init__(self, base_dir=None, enable_auto=True):
        self.base_dir = Path(base_dir).resolve() if base_dir else Path(__file__).resolve().parent.parent
        self.docs_dir = self.base_dir / "docs"
        self.config_path = self.base_dir / "config.json"
        self.secrets_path = self.base_dir / ".local_secrets.json"
        self.settings_path = self.base_dir / ".local_settings.json"
        self.console_html_path = self.base_dir / "web" / "console.html"

        self._log_lock = threading.Lock()
        self._logs = deque(maxlen=800)
        self._log_seq = 0
        self._fetch_lock = threading.Lock()
        self._proc = None
        self._cancelled = False
        self._fetch_state = {
            "running": False, "started_at": None, "finished_at": None,
            "ok": None, "message": "尚未运行抓取", "cancelled": False,
        }
        self._git_cache = (0.0, None)
        self._stop_event = threading.Event()
        self._last_auto_ts = time.time()  # 启动后满一个间隔再首次自动抓
        self._city_options = None
        self._auto_thread = None
        if enable_auto:
            self._auto_thread = threading.Thread(target=self._auto_loop, daemon=True, name="fw-auto-fetch")
            self._auto_thread.start()

    # ---------- 日志（环形缓冲 + 自增序号，前端按 since 增量拉取） ----------

    def _log(self, msg):
        now = datetime.now()
        with self._log_lock:
            self._log_seq += 1
            self._logs.append({"seq": self._log_seq, "ts": now.strftime("%H:%M:%S"), "text": str(msg)})

    def logs(self, since=0):
        with self._log_lock:
            if since > self._log_seq:  # 服务重启后序号回退，客户端重置游标
                since = 0
            rows = [x for x in self._logs if x["seq"] > int(since or 0)]
            next_seq = self._log_seq
        return {"entries": rows, "next_seq": next_seq}

    # ---------- 概览、图表数据与 Git 信息 ----------

    def _load_config_clean(self):
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        cfg, _ = config_tool.normalize_config(raw)
        return config_tool.clean_for_save(cfg)

    def _load_secrets(self):
        s = _read_json(self.secrets_path, {})
        return s if isinstance(s, dict) else {}

    def _load_local(self):
        d = _read_json(self.settings_path, {})
        interval = d.get("auto_interval_min", 30)
        try:
            interval = max(5, min(720, int(interval)))
        except (TypeError, ValueError):
            interval = 30
        return {
            "auto_enabled": bool(d.get("auto_enabled", False)),
            "auto_interval_min": interval,
            "active_profile": str(d.get("active_profile") or ""),
        }

    def _board_summary(self):
        p = self.docs_dir / "data.json"
        if not p.exists():
            return {"exists": False, "message": "还没有抓取过网页看板数据，点「立即抓取」生成"}
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            return {"exists": False, "message": f"读取 data.json 失败：{exc}"}
        best = None
        for r in d.get("routes", []):
            days = r.get("days") or []
            if not days:
                continue
            b = min(days, key=lambda x: x.get("total_min") or 10**9)
            if best is None or (b.get("total_min") or 10**9) < best["total_min"]:
                best = {"total_min": b.get("total_min"), "date": b.get("date"),
                        "route": r.get("short") or r.get("label"), "bare": b.get("min")}
        dates = sorted({day["date"] for r in d.get("routes", []) for day in (r.get("days") or [])})
        failed = (d.get("health") or {}).get("failed") or []
        return {
            "exists": True,
            "generated_at": d.get("generated_at"),
            "window": d.get("window"),
            "route_count": len(d.get("routes", [])),
            "day_count": len(dates),
            "best": best,
            "failed_count": len(failed),
            "failed_sources": failed[:3],
            "alert_count": len(d.get("alerts") or []),
            "cooldown": d.get("cooldown") or {},
        }

    def git_status(self):
        now = time.time()
        if self._git_cache[1] is not None and now - self._git_cache[0] < 5:
            return self._git_cache[1]
        def run_git(*args):
            try:
                r = subprocess.run(["git", *args], cwd=str(self.base_dir),
                                   capture_output=True, text=True, encoding="utf-8", timeout=4)
                return r.stdout.strip() if r.returncode == 0 else ""
            except Exception:  # noqa: BLE001
                return ""
        origin = run_git("config", "--get", "remote.origin.url")
        branch = run_git("rev-parse", "--abbrev-ref", "HEAD") or "main"
        is_upstream = (not origin) or (UPSTREAM_SLUG.lower() in origin.lower())
        data = {"origin": origin, "branch": branch, "is_upstream": is_upstream}
        self._git_cache = (now, data)
        return data

    def overview(self):
        cfg = self._load_config_clean()
        secrets = self._load_secrets()
        tok = (secrets.get("pushplus_token") or "").strip()
        webhook = (secrets.get("wecom_webhook") or "").strip()
        with self._log_lock:
            fetch_st = dict(self._fetch_state)
        bs = self._board_summary()
        loc = self._load_local()
        return {
            "ok": True,
            "today": date.today().isoformat(),
            "brand": cfg.get("brand_name") or "飞比",
            "config": cfg,
            "city_map": all_city_map(),
            "secrets": {
                "pushplus_set": bool(tok),
                "pushplus_mask": ("****" + tok[-4:]) if tok else "",
                "wecom_set": bool(webhook),
            },
            "local": loc,
            "fetch": fetch_st,
            "board": bs,
            "cooldown": (bs.get("cooldown") or {}),
            "profiles": self.list_profiles(),
            "active_profile": loc.get("active_profile") or "",
            "git": self.git_status(),
        }

    def chart_series(self, mode="by_date", range_days=0):
        """看板总览的价格趋势折线图数据（同屏最多 6 条航线，附可访问文本摘要与表格行）。

        mode="by_date" 按起飞日期看当日最低含税总价；mode="by_fetch" 按抓取日期看窗口内直飞价格变化；
        mode="bare_fetch" 按每次抓取时刻看监控窗口内直飞裸票价长期波动（range_days=0 表示全部历史，不截断次数）。
        """
        if mode == "bare_fetch":
            return self._chart_by_bare_fetch(range_days=range_days)
        if mode == "by_fetch":
            return self._chart_by_fetch()
        p = self.docs_dir / "data.json"
        if not p.exists():
            return {"mode": "by_date", "available": False, "message": "暂无数据"}
        d = json.loads(p.read_text(encoding="utf-8"))
        palette = ["#22C55E", "#38BDF8", "#F59E0B", "#A78BFA", "#F472B6", "#2DD4BF"]
        routes = [r for r in d.get("routes", []) if r.get("days")][:6]
        dates = sorted({day["date"] for r in routes for day in r["days"]})
        styles = ["solid", "dashed", "dotted"]
        series = []
        for i, r in enumerate(routes):
            by_d = {day["date"]: day.get("total_min") for day in r["days"]}
            series.append({
                "key": r["key"], "label": r.get("short") or r.get("label"),
                "color": palette[i % len(palette)], "dash": styles[i % len(styles)],
                "points": [by_d.get(dt) for dt in dates],
            })
        summary = []
        for s in series:
            vals = [(dt, v) for dt, v in zip(dates, s["points"]) if isinstance(v, (int, float))]
            if vals:
                lo = min(vals, key=lambda x: x[1])
                summary.append(f"{s['label']}含税最低 ¥{lo[1]}（{lo[0][5:]}）")
        return {
            "mode": "by_date",
            "available": bool(dates and series),
            "title": "各航线每日含税+接驳总价走势（按起飞日期）",
            "dates": dates,
            "series": series,
            "summary_text": "；".join(summary) if summary else "窗口内暂无可比价日期",
        }

    def _chart_by_bare_fetch(self, range_days=0):
        """裸票价长期波动：按抓取时刻（精确到分钟）画直飞最低裸票价，不限抓取次数。"""
        from datetime import timedelta
        p = self.docs_dir / "data.json"
        if not p.exists():
            return {"mode": "bare_fetch", "available": False, "message": "暂无 data.json，请先抓取一次。"}
        d = json.loads(p.read_text(encoding="utf-8"))
        win = d.get("window") or {}
        begin, end = win.get("begin") or "", win.get("end") or ""
        meta = {r["key"]: r for r in (d.get("routes") or [])}
        # 若新看板已生成过 bare_series，可直接复用口径一致的序列；否则现场从 history.jsonl 聚合
        buckets = {}
        raw_bs = d.get("bare_series") or {}
        if isinstance(raw_bs, dict) and raw_bs:
            for rk, arr in raw_bs.items():
                if rk not in meta or not isinstance(arr, list):
                    continue
                for row in arr:
                    if isinstance(row, list) and len(row) == 2 and isinstance(row[1], (int, float)):
                        buckets.setdefault(rk, {})[str(row[0])] = int(row[1])
        else:
            hp = _resolve_history_file(self.docs_dir)
            if hp.exists():
                for line in hp.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        h = json.loads(line)
                    except (json.JSONDecodeError, ValueError):
                        continue
                    if not h.get("direct", True) or not isinstance(h.get("price"), (int, float)) or h["price"] <= 0:
                        continue
                    fd, ts_min, rk = h.get("date") or "", (h.get("ts") or "")[:16].replace("T", " "), h.get("route") or ""
                    if len(ts_min) < 16 or (begin and end and not (begin <= fd <= end)) or rk not in meta:
                        continue
                    buckets.setdefault(rk, {}).setdefault(ts_min, []).append(int(h["price"]))
            buckets = {rk: {t: min(ps) for t, ps in ts_map.items()} for rk, ts_map in buckets.items()}

        all_ts = sorted({t for ts_map in buckets.values() for t in ts_map})
        try:
            rd = int(range_days or 0)
        except (TypeError, ValueError):
            rd = 0
        if rd in (7, 30, 60) and all_ts:
            try:
                latest_dt = datetime.strptime(all_ts[-1], "%Y-%m-%d %H:%M")
                cut = (latest_dt - timedelta(days=rd)).strftime("%Y-%m-%d %H:%M")
                all_ts = [t for t in all_ts if t >= cut]
            except ValueError:
                pass

        palette = ["#22C55E", "#38BDF8", "#F59E0B", "#A78BFA", "#F472B6", "#2DD4BF"]
        styles = ["solid", "dashed", "dotted"]
        series = []
        for rk, ts_map in list(buckets.items())[:6]:
            pts = [ts_map.get(ts) for ts in all_ts]
            if not ts_map or all(v is None for v in pts):
                continue
            series.append({
                "key": rk, "label": meta.get(rk, {}).get("short") or meta.get(rk, {}).get("label") or rk,
                "color": palette[len(series) % len(palette)],
                "dash": styles[len(series) % len(styles)],
                "points": pts,
            })
        if not series or not all_ts:
            return {
                "mode": "bare_fetch", "available": False,
                "message": "暂无监控窗口内的裸票价抓取记录，抓满两次后自动连成裸票价波动曲线。",
            }
        parts = []
        for s in series:
            vals = [v for v in s["points"] if v is not None]
            if vals:
                parts.append(f"{s['label']}裸票 ¥{vals[-1]}（区间最低 ¥{min(vals)} / 最高 ¥{max(vals)}）")
        range_desc = {0: "全部历史", 7: "近7天", 30: "近30天", 60: "近60天"}.get(rd, "全部历史")
        return {
            "mode": "bare_fetch",
            "available": True,
            "title": f"裸票价长期波动（{range_desc} · 共 {len(all_ts)} 个抓取时刻，不含税费与接驳）",
            "dates": all_ts,
            "series": series,
            "summary_text": f"共 {len(all_ts)} 个抓取时刻（不限次数） · " + "；".join(parts),
        }

    def _chart_by_fetch(self):
        """按抓取日期看监控窗口内直飞价格（门到门总价）的变化，判断票价随时间的涨跌拐点。"""
        p = self.docs_dir / "data.json"
        if not p.exists():
            return {"mode": "by_fetch", "available": False, "message": "暂无 data.json，请先抓取一次。"}
        d = json.loads(p.read_text(encoding="utf-8"))
        win = d.get("window") or {}
        begin, end = win.get("begin") or "", win.get("end") or ""
        meta = {r["key"]: r for r in (d.get("routes") or [])}
        cfg_meta = {}
        try:
            for r in (self._load_config_clean().get("routes") or []):
                cfg_meta[f"{r['from']}-{r['to']}"] = r
        except Exception:  # noqa: BLE001
            cfg_meta = {}
        buckets = {}
        hp = _resolve_history_file(self.docs_dir)
        if hp.exists():
            for line in hp.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    h = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue
                if not h.get("direct") or not isinstance(h.get("price"), (int, float)):
                    continue
                fd = h.get("date") or ""
                ts_day = (h.get("ts") or "")[:10]
                rk = h.get("route") or ""
                if (begin and end and not (begin <= fd <= end)) or not ts_day or rk not in meta:
                    continue
                cm = cfg_meta.get(rk) or {}
                sur = int(meta[rk].get("surcharge") or cm.get("surcharge") or 200)
                con = int(meta[rk].get("connect_cost") or cm.get("connect_cost") or 0)
                buckets.setdefault(rk, {}).setdefault(ts_day, []).append(int(h["price"]) + sur + con)
        all_days = sorted({day for by_d in buckets.values() for day in by_d})[-30:]
        palette = ["#22C55E", "#38BDF8", "#F59E0B", "#A78BFA", "#F472B6", "#2DD4BF"]
        styles = ["solid", "dashed", "dotted"]
        series = []
        for rk, by_d in list(buckets.items())[:6]:
            pts = [min(by_d[day]) if day in by_d else None for day in all_days]
            if not by_d or all(p is None for p in pts):
                continue
            series.append({
                "key": rk, "label": meta.get(rk, {}).get("short") or meta.get(rk, {}).get("label") or rk,
                "color": palette[len(series) % len(palette)],
                "dash": styles[len(series) % len(styles)],
                "points": pts,
            })
        if not series or not all_days:
            return {
                "mode": "by_fetch", "available": False,
                "message": "暂无当前监控窗口内的直飞抓取记录。点「立即抓取」一次即累积一个抓取日价格点。",
            }
        if len(all_days) >= 2:
            parts = []
            for s in series:
                vals = [v for v in s["points"] if v is not None]
                if len(vals) >= 2 and vals[0] != vals[-1]:
                    diff = vals[-1] - vals[0]
                    parts.append(f"{s['label']} 较首个抓取日{'上涨' if diff > 0 else '下跌'} ¥{abs(diff)}")
            summary = "窗口内每日最低门到门总价随抓取时间的变化：" + ("；".join(parts) if parts else "各航线较首个抓取日价格持平")
        else:
            summary = "当前只有 1 个抓取日记录，多抓取几次（开启自动抓取或每天手动抓）即可看到价格随时间的涨跌曲线。"
        return {
            "mode": "by_fetch",
            "available": True,
            "title": "按抓取日期看价格走势（门到门总价 ¥）",
            "dates": all_days,
            "series": series,
            "summary_text": summary,
        }

    # ---------- 往返日期组合热力图 ----------

    def roundtrip_matrix(self, origin, dest):
        try:
            oc = airports.resolve_code(origin)
        except ValueError as exc:
            raise config_tool.ConfigError(str(exc), {"matrix_o": str(exc)})
        try:
            dc = airports.resolve_code(dest)
        except ValueError as exc:
            raise config_tool.ConfigError(str(exc), {"matrix_d": str(exc)})
        if oc == dc:
            raise config_tool.ConfigError("出发地与目的地不能相同", {"matrix_d": "出发地与目的地不能相同"})
        d = json.loads((self.docs_dir / "data.json").read_text(encoding="utf-8")) \
            if (self.docs_dir / "data.json").exists() else {}
        routes = d.get("routes") or []

        def find_route(fc, tc):
            cands = [r for r in routes if r.get("from") == fc and r.get("to") == tc]
            cands.sort(key=lambda r: (bool(r.get("stale")), not (r.get("days") or [])))
            return cands[0] if cands else None

        rout, rret = find_route(oc, dc), find_route(dc, oc)
        missing = []
        if rout is None or not (rout.get("days") or []):
            missing.append({"from": oc, "to": dc, "label": f"{airports.city_name(oc)} → {airports.city_name(dc)}"})
        if rret is None or not (rret.get("days") or []):
            missing.append({"from": dc, "to": oc, "label": f"{airports.city_name(dc)} → {airports.city_name(oc)}"})
        if missing:
            return {
                "available": False, "o": oc, "d": dc, "missing_routes": missing,
                "message": f"缺少 {'、'.join(m['label'] for m in missing)} 的有效票价数据，可一键补齐航线并抓取。",
            }

        out_map = {x["date"]: x.get("total_min") for x in rout["days"] if x.get("total_min")}
        ret_map = {x["date"]: x.get("total_min") for x in rret["days"] if x.get("total_min")}
        dates_out, dates_ret = sorted(out_map), sorted(ret_map)
        best = None
        min_total = max_total = None
        cells = {}
        for do in dates_out:
            cells[do] = {}
            for dr in dates_ret:
                if dr < do:
                    cells[do][dr] = None
                    continue
                total = out_map[do] + ret_map[dr]
                cells[do][dr] = total
                min_total = total if min_total is None else min(min_total, total)
                max_total = total if max_total is None else max(max_total, total)
                if best is None or total < best["total"]:
                    stay = (date.fromisoformat(dr) - date.fromisoformat(do)).days
                    best = {"d_out": do, "d_ret": dr, "total": total, "stay_days": stay}
        return {
            "available": True,
            "o": oc, "d": dc,
            "labels": {
                "out": f"去程 {airports.city_name(oc)}（{oc}）→ {airports.city_name(dc)}（{dc}）",
                "ret": f"返程 {airports.city_name(dc)}（{dc}）→ {airports.city_name(oc)}（{oc}）",
            },
            "dates_out": dates_out,
            "dates_ret": dates_ret,
            "cells": cells,
            "best": best,
            "min_total": min_total,
            "max_total": max_total,
            "stale": bool(rout.get("stale") or rret.get("stale")),
        }

    # ---------- Profiles 方案切换 ----------

    def profiles_dir_path(self) -> Path:
        return self.base_dir / "profiles"

    @staticmethod
    def _check_profile_name(name):
        name = (name or "").strip()
        if not name or len(name) > 40 or ".." in name or re.search(r'[\\/:*?"<>|.\x00-\x1f]', name):
            msg = "方案名需为 1~40 个字符，且不能包含点号、斜杠等特殊路径符号"
            raise config_tool.ConfigError(msg, {"profile_name": msg})
        return name

    def _profile_path(self, name):
        name = self._check_profile_name(name)
        pdir = self.profiles_dir_path().resolve()
        p = (pdir / f"{name}.json").resolve()
        if not p.is_relative_to(pdir):
            raise config_tool.ConfigError("非法方案路径", {"profile_name": "非法方案名"})
        return name, p

    def list_profiles(self):
        pdir = self.profiles_dir_path()
        items = []
        if pdir.is_dir():
            for f in sorted(pdir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    continue
                if not isinstance(d, dict):
                    continue
                win = d.get("monitor_window") or {}
                win_txt = f"{win.get('begin', '')}~{win.get('end', '')}" if win.get("begin") else ""
                n_routes = sum(1 for r in (d.get("routes") or []) if r.get("enabled", True))
                items.append({"name": f.stem, "window": win_txt, "route_count": n_routes})
        return items

    def save_profile(self, name, cfg_input):
        name, p = self._profile_path(name)
        if cfg_input is None:
            cfg_input = self._load_config_clean()
        res = self.save_config(cfg_input)  # 同时落盘为当前生效配置并做完整校验与 .bak 备份
        self.profiles_dir_path().mkdir(parents=True, exist_ok=True)
        _atomic_write_text(p, json.dumps(res["config"], ensure_ascii=False, indent=2) + "\n")
        local = self._load_local()
        local["active_profile"] = name
        _atomic_write_text(self.settings_path, json.dumps(local, ensure_ascii=False, indent=2) + "\n")
        return {"ok": True, "name": name, "config": res["config"],
                "notes": [f"方案「{name}」已保存并设为当前方案。"] + res["notes"],
                "profiles": self.list_profiles(), "active_profile": name}

    def load_profile(self, name):
        name, p = self._profile_path(name)
        if not p.exists():
            raise config_tool.ConfigError(f"方案「{name}」不存在", {"profile_name": "方案不存在，请重新选择"})
        try:
            cfg_in = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            raise config_tool.ConfigError(f"方案「{name}」文件已损坏", {"profile_name": "方案文件格式错误"})
        res = self.save_config(cfg_in)
        local = self._load_local()
        local["active_profile"] = name
        _atomic_write_text(self.settings_path, json.dumps(local, ensure_ascii=False, indent=2) + "\n")
        return {"ok": True, "name": name, "config": res["config"],
                "notes": [f"已切换到方案「{name}」，并已写入当前配置。"] + res["notes"],
                "profiles": self.list_profiles(), "active_profile": name}

    def delete_profile(self, name):
        name, p = self._profile_path(name)
        if p.exists():
            p.unlink()
        local = self._load_local()
        if local.get("active_profile") == name:
            local["active_profile"] = ""
            _atomic_write_text(self.settings_path, json.dumps(local, ensure_ascii=False, indent=2) + "\n")
        return {"ok": True, "name": name, "message": f"已删除方案「{name}」（不影响当前正在使用的配置）。",
                "profiles": self.list_profiles(), "active_profile": local.get("active_profile") or ""}

    # ---------- 时间与地点的纯内存预演（与保存共用同一配置引擎） ----------

    def preview_op(self, draft_cfg, op, **args):
        cfg = json.loads(json.dumps(draft_cfg or {}, ensure_ascii=False))
        notes = []
        if op == "shift":
            cfg, notes = config_tool.shift_window(cfg, int(args.get("days", 7)))
        elif op == "bulk_origin":
            raw_from = str(args.get("origin") or "").strip()
            if not raw_from:
                raise config_tool.ConfigError("请填写新的出发地", {"bulk_origin": "请填写新的出发地"})
            try:
                cfg, notes = config_tool.replace_origins(cfg, raw_from, only_enabled=True)
            except ValueError as exc:
                raise config_tool.ConfigError(str(exc), {"bulk_origin": str(exc)})
        elif op == "invert_add":
            idx = int(args.get("index", 0))
            routes = cfg.get("routes") or []
            if idx < 0 or idx >= len(routes):
                raise config_tool.ConfigError("请先选择要加返程的航线")
            inv = config_tool.invert_route(routes[idx], cfg)
            k = f"{inv['from']}-{inv['to']}"
            if any(f"{r.get('from')}-{r.get('to')}" == k for r in routes):
                notes.append(f"返程 {inv['label']} 已存在，无需重复添加。")
            else:
                cfg["routes"].append(inv)
                notes.append(f"已添加返程航线：{inv['label']}。")
        elif op == "add_route":
            base = {"surcharge": (cfg.get("rules") or {}).get("surcharge", 200)}
            r = config_tool.build_route(args.get("from") or "珠海", args.get("to") or "杭州", base=base)
            t = config_tool.transfer_template_for(cfg, r["from"])
            if t:
                r["connect_cost"] = t["cost"]
                r["connect_note"] = t["note"]
            cfg.setdefault("routes", []).append(r)
            notes.append(f"已添加草稿航线 {r['label']}（记得点保存生效）。")
        elif op == "compare_group":
            cfg, notes = config_tool.build_compare_group(
                cfg, args.get("dest"), args.get("origins"), bool(args.get("replace")))
        elif op == "apply_transfer":
            indices = args.get("indices")
            cfg, notes = config_tool.apply_transfer_templates(cfg, indices)
        elif op == "ensure_roundtrip":
            try:
                oc = airports.resolve_code(args.get("origin"))
                dc = airports.resolve_code(args.get("dest"))
            except ValueError as exc:
                raise config_tool.ConfigError(str(exc), {"matrix_d": str(exc)})
            existing_keys = {f"{r.get('from')}-{r.get('to')}" for r in (cfg.get("routes") or [])}
            for fc, tc in ((oc, dc), (dc, oc)):
                if f"{fc}-{tc}" in existing_keys:
                    continue
                nr = config_tool.build_route(fc, tc, rules=cfg.get("rules") or {})
                t = config_tool.transfer_template_for(cfg, fc)
                if t:
                    nr["connect_cost"] = t["cost"]
                    nr["connect_note"] = t["note"]
                else:
                    nr.setdefault("connect_cost", 0)
                cfg.setdefault("routes", []).append(nr)
                existing_keys.add(f"{fc}-{tc}")
                notes.append(f"已补入航线 {nr['label']}（接驳成本 ¥{nr['connect_cost']}）。")
            if not notes:
                notes.append("去程与返程航线都已存在，无需重复添加。")
        else:
            raise config_tool.ConfigError(f"不支持的操作：{op}")
        out = config_tool.clean_for_save(cfg)
        return {"ok": True, "config": out, "notes": notes}

    # ---------- 保存配置、密钥与本地定时设置 ----------

    def save_config(self, cfg_input, secrets=None, local=None):
        # 先把所有内容全部校验并在内存序列化完，再统一写盘，避免写一半失败留下脏状态
        try:
            ncfg, notes = config_tool.normalize_config(cfg_input)
        except ValueError as exc:
            if isinstance(exc, config_tool.ConfigError):
                raise
            raise config_tool.ConfigError(str(exc))
        clean_cfg = config_tool.clean_for_save(ncfg)
        cfg_text = json.dumps(clean_cfg, ensure_ascii=False, indent=2) + "\n"

        cur_sec = self._load_secrets()
        new_sec = dict(cur_sec)
        secrets = secrets or {}
        if secrets.get("clear_pushplus"):
            new_sec.pop("pushplus_token", None)
        elif str(secrets.get("pushplus_token") or "").strip():
            new_sec["pushplus_token"] = str(secrets["pushplus_token"]).strip()
        if secrets.get("clear_wecom"):
            new_sec.pop("wecom_webhook", None)
        elif str(secrets.get("wecom_webhook") or "").strip():
            new_sec["wecom_webhook"] = str(secrets["wecom_webhook"]).strip()
        sec_text = json.dumps(new_sec, ensure_ascii=False, indent=2) + "\n"

        local_settings = self._load_local()
        if local:
            if "auto_enabled" in local:
                local_settings["auto_enabled"] = bool(local["auto_enabled"])
            if "auto_interval_min" in local:
                try:
                    v = int(local["auto_interval_min"])
                except (TypeError, ValueError):
                    raise config_tool.ConfigError("定时抓取间隔必须是整数分钟", {"auto_interval_min": "请输入整数分钟"})
                if not (5 <= v <= 720):
                    raise config_tool.ConfigError("定时抓取间隔建议在 5~720 分钟之间",
                                                  {"auto_interval_min": "范围 5~720 分钟"})
                local_settings["auto_interval_min"] = v
        local_text = json.dumps(local_settings, ensure_ascii=False, indent=2) + "\n"

        _atomic_write_text(self.config_path, cfg_text, backup=True)
        _atomic_write_text(self.secrets_path, sec_text)
        _atomic_write_text(self.settings_path, local_text)
        self._git_cache = (0.0, None)
        self._log(f"配置已保存（备份 config.json.bak）：窗口 {clean_cfg['monitor_window']['begin']} ~ "
                  f"{clean_cfg['monitor_window']['end']}，航线 {len(clean_cfg['routes'])} 条")
        for n in notes:
            self._log(f"  [配置提示] {n}")
        return {"ok": True, "config": clean_cfg, "notes": notes, "local": local_settings,
                "secrets_saved": True}

    def save_local_settings(self, patch):
        # 不改 config.json，仅校验并写 .local_settings.json
        merged = {**self._load_local(), **(patch or {})}
        interval = merged.get("auto_interval_min", 30)
        try:
            interval = int(interval)
        except (TypeError, ValueError):
            raise config_tool.ConfigError("间隔必须是整数", {"auto_interval_min": "请输入整数分钟"})
        if not (5 <= interval <= 720):
            raise config_tool.ConfigError("定时抓取间隔应在 5~720 分钟之间",
                                          {"auto_interval_min": "范围 5~720 分钟"})
        out = {"auto_enabled": bool(merged.get("auto_enabled")), "auto_interval_min": interval,
               "active_profile": str(merged.get("active_profile") or "")}
        _atomic_write_text(self.settings_path, json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        self._log(f"定时自动抓取已{'开启' if out['auto_enabled'] else '关闭'}（间隔 {out['auto_interval_min']} 分钟）")
        return {"ok": True, "local": out}

    # ---------- 抓取子进程管理（互斥、可取消、流式日志） ----------

    def start_fetch(self):
        if not self._fetch_lock.acquire(blocking=False):
            raise RuntimeError("抓取正在进行中，请等本次结束后再点")
        self._cancelled = False
        now = datetime.now().isoformat(timespec="seconds")
        with self._log_lock:
            self._fetch_state.update({"running": True, "started_at": now, "finished_at": None,
                                      "ok": None, "message": "正在抓取同程与携程…", "cancelled": False})
        t = threading.Thread(target=self._run_fetch_worker, daemon=True, name="fw-fetch-worker")
        t.start()
        return {"ok": True, "started": True, "started_at": now}

    def cancel_fetch(self):
        with self._log_lock:
            running = bool(self._fetch_state["running"])
            if not running:
                return {"ok": True, "cancelled": False}
            self._cancelled = True
            proc = self._proc
        self._log("用户请求取消本次抓取，正在终止抓取进程…")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError as exc:
                self._log(f"终止进程时出错：{exc}")
        # proc 尚未创建时也会由 worker 在 Popen 后立即检查 _cancelled 并终止
        return {"ok": True, "cancelled": True}

    def fetch_status(self):
        with self._log_lock:
            return dict(self._fetch_state)

    def _run_fetch_worker(self):
        try:
            self._log(f"==== 开始抓取 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ====")
            env = os.environ.copy()
            sec = self._load_secrets()
            # 本地存的 Token 注入子进程环境变量，网页抓取器无需感知密钥文件格式
            if (sec.get("pushplus_token") or "").strip():
                env["PUSHPLUS_TOKEN"] = sec["pushplus_token"].strip()
            if (sec.get("wecom_webhook") or "").strip():
                env["WECOM_WEBHOOK"] = sec["wecom_webhook"].strip()
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = subprocess.Popen(
                [sys.executable, str(self.base_dir / "web_fetch.py")],
                cwd=str(self.base_dir), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=flags,
            )
            self._proc = proc
            if self._cancelled:
                proc.terminate()
            try:
                for line in proc.stdout:
                    s = line.rstrip()
                    if s:
                        self._log(s)
            finally:
                proc.stdout.close()
            rc = proc.wait()
            finished = datetime.now().isoformat(timespec="seconds")
            if self._cancelled:
                msg = "抓取已被手动取消（未写入半成品数据则已自动跳过）"
                self._log(msg)
                self._set_fetch_done(False, msg, finished, cancelled=True)
            elif rc == 3:
                msg = "已有另一个抓取任务（如系统计划任务）正在运行，本次未重复执行，稍后刷新即可查看最新数据。"
                self._log(msg)
                self._set_fetch_done(True, msg, finished)
            elif rc == 0:
                board_path = board.render_inline_board(docs_dir=self.docs_dir)
                summary = self._board_summary()
                msg = (f"抓取完成！{summary.get('route_count', 0)} 条航线、"
                       f"窗口内 {summary.get('day_count', 0)} 个日期已更新；"
                       f"失败数据源 {summary.get('failed_count', 0)} 个。")
                self._log(f"离线看板已同步更新：{board_path.name}")
                self._log(msg)
                self._set_fetch_done(True, msg, finished)
            else:
                msg = f"抓取失败（退出码 {rc}），请查看上方日志中的报错原因。"
                self._log(msg)
                self._set_fetch_done(False, msg, finished)
        except Exception as exc:  # noqa: BLE001
            msg = f"抓取调度异常：{exc}"
            self._log(msg)
            self._set_fetch_done(False, msg, datetime.now().isoformat(timespec="seconds"))
        finally:
            self._proc = None
            self._fetch_lock.release()

    def _set_fetch_done(self, ok, msg, finished_iso, cancelled=False):
        with self._log_lock:
            self._fetch_state.update({"running": False, "finished_at": finished_iso,
                                      "ok": ok, "message": msg, "cancelled": cancelled})

    # ---------- 逐航班历史明细与系统计划任务 ----------

    def flight_history(self, route_key=None, travel_date=None, limit=40):
        """基于 docs/history.jsonl 的逐航班快照与当前平台明细，供控制台查询单日航班与抓取走势。

        与 _chart_by_fetch 共用「history.jsonl + data.json」单存储来源，不另建孤立数据库。
        序列返回结构与 chart_series 一致，前端可直接复用现有折线图渲染。
        """
        dp = self.docs_dir / "data.json"
        data = json.loads(dp.read_text(encoding="utf-8")) if dp.exists() else {}
        meta = {r["key"]: r for r in (data.get("routes") or [])}
        route_options = [{"key": r["key"], "label": r.get("label") or r["key"]}
                         for r in (data.get("routes") or [])]
        try:
            cfg_routes = self._load_config_clean().get("routes") or []
            known = {x["key"] for x in route_options}
            for r in cfg_routes:
                k = f"{r['from']}-{r['to']}"
                if k not in known:
                    route_options.append({"key": k, "label": r.get("label") or k})
                    known.add(k)
        except Exception:  # noqa: BLE001
            pass

        hp = _resolve_history_file(self.docs_dir)
        entries = []
        if hp.exists():
            for line in hp.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    h = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue
                if isinstance(h.get("price"), (int, float)) and h.get("route"):
                    entries.append(h)

        if not route_options:
            return {"available": False, "message": "还没有航线或历史数据，请先配置航线并抓取一次。",
                    "route_options": []}

        rk = (route_key or "").strip().upper()
        if rk:
            if not re.fullmatch(r"[A-Z]{3}-[A-Z]{3}", rk):
                raise ValueError("航线参数格式应为三字码-三字码（如 ZUH-PEK）")
        else:
            rk = route_options[0]["key"]
        meta_r = meta.get(rk) or {}
        label = meta_r.get("label") or next(
            (x["label"] for x in route_options if x["key"] == rk), rk)
        sur = int(meta_r.get("surcharge") or 200)
        con = int(meta_r.get("connect_cost") or 0)

        def _total(h):
            s2 = h.get("surcharge")
            c2 = h.get("connect_cost")
            s2 = int(s2) if isinstance(s2, (int, float)) else sur
            c2 = int(c2) if isinstance(c2, (int, float)) else con
            return int(h["price"]) + s2 + c2

        my = [h for h in entries if h["route"] == rk and h.get("direct", True)]
        my.sort(key=lambda x: x.get("ts") or "")
        dates = sorted({h.get("date") for h in my if h.get("date")})
        # 当前 data.json 窗口内的日期也允许选择（即使还没攒够多次抓取历史）
        for r in (data.get("routes") or []):
            if r.get("key") == rk:
                for day in r.get("days") or []:
                    if day.get("date") and day["date"] not in dates:
                        dates.append(day["date"])
        dates.sort()
        td = (travel_date or "").strip()
        if not td:
            win = data.get("window") or {}
            in_win = [d for d in dates if win.get("begin", "") <= d <= win.get("end", "9999")]
            td = in_win[0] if in_win else (dates[0] if dates else "")
        if td and dates and td not in dates:
            dates.append(td)
            dates.sort()

        # 当前最新一轮的平台/航班明细（offers 已含航班号、时刻、折扣、含税总价）
        offers = []
        for r in (data.get("routes") or []):
            if r.get("key") == rk:
                for day in r.get("days") or []:
                    if day.get("date") == td:
                        offers = [dict(o, week=day.get("week")) for o in (day.get("offers") or [])]
                        break

        td_all = [h for h in my if h.get("date") == td]
        if not offers and td_all:
            # data.json 还没覆盖该日期时，用最近一次抓取的各源快照合成当日明细
            last_ts = td_all[-1]["ts"]
            offers = [{
                "name": domain_rules.source_name(h["source"]), "source": h["source"],
                "price": h["price"], "total": _total(h),
                "flightno": h.get("flightno") or "", "dep": h.get("dep") or "",
                "arr": h.get("arr") or "", "discount": h.get("discount") or "",
                "transit": not h.get("direct", True), "fallback": True,
            } for h in td_all if h.get("ts") == last_ts]

        # 航班号聚合：看清这趟航班在该出行日出现过什么价位、最低多少
        by_fno = {}
        for h in td_all:
            fno = (h.get("flightno") or "").strip()
            if not fno:
                continue
            f = by_fno.setdefault(fno, {
                "flightno": fno, "dep": h.get("dep") or "", "arr": h.get("arr") or "",
                "discount": h.get("discount") or "", "count": 0,
                "min_price": h["price"], "min_total": _total(h),
                "last_price": h["price"], "last_ts": h.get("ts"),
            })
            f["count"] += 1
            if h.get("dep"):
                f["dep"] = h["dep"]
            if h.get("arr"):
                f["arr"] = h["arr"]
            if h.get("discount"):
                f["discount"] = h["discount"]
            f["min_price"] = min(f["min_price"], h["price"])
            f["min_total"] = min(f["min_total"], _total(h))
            f["last_price"] = h["price"]
            f["last_ts"] = h.get("ts")
        flights = sorted(by_fno.values(), key=lambda x: (x["min_total"], x["flightno"]))

        # 最近 N 次抓取快照序列（用于走势图与明细表）
        recent = td_all[-max(1, min(int(limit), 200)):]
        src_list = sorted({h["source"] for h in recent})
        palette = {"tongcheng": "#22C55E", "ctrip": "#38BDF8"}
        dash_map = {"tongcheng": "solid", "ctrip": "dashed"}
        label_ts = [p.get("ts", "")[5:16].replace("T", " ") for p in recent]
        series = []
        for src in src_list:
            vals = []
            for p in recent:
                vals.append(_total(p) if p["source"] == src else None)
            series.append({
                "key": src, "label": domain_rules.source_name(src),
                "color": palette.get(src, "#F59E0B"),
                "dash": dash_map.get(src, "dotted"),
                "points": vals,
            })
        summary_parts = []
        for src in src_list:
            vals = [_total(p) for p in recent if p["source"] == src]
            if vals:
                summary_parts.append(f"{domain_rules.source_name(src)}含税总价 ¥{min(vals)}~¥{max(vals)}")
        series_data = {
            "available": True,
            "title": f"{label} · {td} 各次抓取含税总价走势（元）",
            "dates": label_ts,
            "series": series,
            "summary_text": f"最近 {len(recent)} 个抓取点 · " + ("；".join(summary_parts) if summary_parts else "暂有多点历史，抓取几次后形成折线"),
        } if recent else {"title": "", "dates": [], "series": [], "summary_text": "", "available": False}

        snapshots = [{
            "ts": (h.get("ts") or "")[:19].replace("T", " "),
            "source": domain_rules.source_name(h["source"]),
            "price": h["price"], "total": _total(h),
            "flightno": h.get("flightno") or "—",
            "dep": h.get("dep") or "", "arr": h.get("arr") or "",
            "discount": h.get("discount") or "",
        } for h in reversed(recent[-15:])]

        return {
            "available": True,
            "route_options": route_options,
            "selected_route": rk,
            "route_label": label,
            "dates": dates,
            "selected_date": td,
            "offers": offers,
            "flights": flights,
            "series_data": series_data,
            "snapshots": snapshots,
            "snapshot_count": len(td_all),
        }

    def schedule_status(self, force=False):
        from flight_core import local_tasks
        return local_tasks.status(force=force)

    def schedule_action(self, action, interval_min=30):
        from flight_core import local_tasks
        act = (action or "").strip()
        try:
            if act == "install":
                out = local_tasks.install(int(interval_min))
            elif act == "remove":
                out = local_tasks.remove()
            elif act == "run_now":
                out = local_tasks.run_now()
            else:
                raise ValueError(f"不支持的计划任务操作：{action}")
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc)}
        out["schedule"] = local_tasks.status(force=True)
        return out

    # ---------- 定时抓取调度 ----------

    def _auto_loop(self):
        while not self._stop_event.wait(15):
            try:
                loc = self._load_local()
                interval_s = loc["auto_interval_min"] * 60
                if (loc["auto_enabled"] and not self._fetch_lock.locked()
                        and time.time() - self._last_auto_ts >= interval_s):
                    self._last_auto_ts = time.time()
                    self._log(f"定时任务触发：距上次自动抓取已满 {loc['auto_interval_min']} 分钟")
                    self.start_fetch()
            except Exception as exc:  # noqa: BLE001
                self._log(f"定时任务检查异常：{exc}")

    def close(self):
        self._stop_event.set()
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError:
                pass

    # ---------- 推送测试（解析渠道返回体，不谎报成功） ----------

    def test_push(self, token=None, webhook=None):
        sec = self._load_secrets()
        token = (token or "").strip() or (sec.get("pushplus_token") or "").strip()
        webhook = (webhook or "").strip() or (sec.get("wecom_webhook") or "").strip()
        if not token and not webhook:
            raise config_tool.ConfigError("请先填写 PushPlus Token 或企业微信 Webhook",
                                          {"pushplus_token": "至少填写一种推送渠道"})
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        body = f"机票监控推送测试成功。\n时间：{stamp}\n收到此消息说明渠道配置可用。"
        results = []
        errors = []
        if token:
            resp = notify.push_pushplus(token, "机票监控测试", body)
            ok, info = _parse_pushplus_resp(resp)
            (results if ok else errors).append("PushPlus：" + info)
        if webhook:
            try:
                notify.push_wecom(webhook, "机票监控测试", body)
                results.append("企业微信：已提交发送请求")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"企业微信失败：{exc}")
        for r in results + errors:
            self._log("测试推送 | " + r)
        if errors:
            raise RuntimeError("；".join(errors))
        return {"ok": True, "detail": "；".join(results)}

    # ---------- 安全推送到用户自己的 GitHub（独立可见终端窗口执行） ----------

    @staticmethod
    def validate_remote_url(remote_url):
        url = str(remote_url or "").strip()
        if not re.match(r"^(https://github\.com/[\w.-]+/[\w.-]+(?:\.git)?|git@github\.com:[\w.-]+/[\w.-]+(?:\.git)?)$", url):
            raise config_tool.ConfigError(
                "仓库地址格式不正确，应形如 https://github.com/你的用户名/flight-watch.git",
                {"remote_url": "请填写完整 GitHub 仓库地址（https://github.com/...）"})
        if UPSTREAM_SLUG.lower() in url.lower():
            raise config_tool.ConfigError("不能推送到原作者仓库 icecode03/flight-watch，请换成你自己新建的仓库",
                                          {"remote_url": "这是原作者仓库，请填你自己的 GitHub 仓库地址"})
        return url

    def launch_git_push(self, remote_url):
        import tempfile
        url = self.validate_remote_url(remote_url)
        branch = self.git_status()["branch"] or "main"
        bd = str(self.base_dir).replace("'", "''")
        u_escaped = url.replace("'", "''")
        script = f"""$Host.UI.RawUI.WindowTitle = "飞比 - 推送到你自己的 GitHub"
Set-Location -LiteralPath '{bd}'
Write-Host "=== 1/3 暂存项目文件（不含本地密钥 .local_secrets.json） ===" -ForegroundColor Cyan
git add config.json watch.py web_fetch.py app.py scheduled_fetch.py flight_core web docs .github tests README.md .gitignore run_watch.bat open_report.bat push_to_github.bat "启动机票监控.bat"
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) {{
  Write-Host "=== 提交本地改动 ==="
  git commit -m "chore: update flight-watch config and core"
}}
Write-Host "=== 2/3 绑定仓库地址 {u_escaped} ===" -ForegroundColor Cyan
$curOrigin = git config --get remote.origin.url
if ($curOrigin) {{ git remote set-url origin "{u_escaped}" }} else {{ git remote add origin "{u_escaped}" }}
Write-Host "=== 3/3 推送到分支 {branch}（如弹出 GitHub 登录窗口请完成登录） ===" -ForegroundColor Cyan
git push -u origin "{branch}"
Write-Host ""
if ($LASTEXITCODE -eq 0) {{
  Write-Host "推送成功！接下来到 GitHub 仓库 Settings -> Pages 选择 {branch} 分支 /docs 目录即可。" -ForegroundColor Green
}} else {{
  Write-Host "推送未完成（返回码 $LASTEXITCODE），请阅读上方红色提示后处理。" -ForegroundColor Yellow
}}
Read-Host "按回车键关闭此窗口"
"""
        tmp_dir = Path(tempfile.gettempdir())
        script_path = tmp_dir / f"fw_git_push_{os.getpid()}_{int(time.time())}.ps1"
        script_path.write_text(script, encoding="utf-8-sig")
        flags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
        subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                          "-File", str(script_path)], cwd=str(self.base_dir), creationflags=flags)
        self._log(f"已在独立终端窗口启动 git push -> {url}（分支 {branch}）")
        self._git_cache = (0.0, None)
        return {"ok": True, "message": "已弹出独立 PowerShell 窗口执行推送，请在新窗口完成 GitHub 登录验证并查看结果"}


def _parse_pushplus_resp(resp_text):
    try:
        j = json.loads(resp_text)
    except json.JSONDecodeError:
        return True, resp_text[:120]
    if j.get("code") == 200:
        return True, "发送成功（code=200）"
    return False, f"返回错误 code={j.get('code')}，{j.get('msg') or j.get('message') or resp_text[:100]}"
