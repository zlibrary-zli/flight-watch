# -*- coding: utf-8 -*-
"""10 项增强功能的自动化测试（纯标准库、离线、临时目录，兼容 Python 3.12）。"""
import json
import os

os.environ["FW_DISABLE_THROTTLE"] = "1"

import http.client
import shutil
import sys
import tempfile
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

import watch  # noqa: E402
import web_fetch  # noqa: E402
from flight_core import airports, config as config_tool, notify, rules as domain_rules, sources  # noqa: E402
from flight_core.server import make_server  # noqa: E402
from flight_core.service import FlightService  # noqa: E402

FIXED_NOW = datetime(2026, 12, 22, 10, 0, 0)


def base_cfg(route_specs):
    """route_specs: [(from, to, sources_list), ...]"""
    cfg = json.loads((BASE_DIR / "config.json").read_text(encoding="utf-8"))
    routes = []
    for fc, tc, srcs in route_specs:
        r = config_tool.build_route(fc, tc, rules=cfg.get("rules") or {})
        r["sources"] = list(srcs)
        routes.append(r)
    cfg["routes"] = routes
    cfg["monitor_window"] = {"begin": "2027-01-20", "end": "2027-01-25"}
    cfg["query"] = dict(cfg.get("query") or {}, end_date="auto")
    cfg["push_daily"] = False
    cfg["rules"] = dict(cfg["rules"], below_price=100, alert_percentile=20, push_min_interval_min=0)
    out, _ = config_tool.normalize_config(cfg, today=FIXED_NOW.date())
    return out


def fake_tc_rows(dates, price=850):
    return [{"flydate": d, "price": price, "flightno": "3U8721", "flytime": "2027-01-20 10:00",
             "arrtime": "2027-01-20 12:00", "discount": 5.2} for d in dates]


def fake_ctrip_rows(dates, price=855):
    return [{"flydate": d, "price": price} for d in dates]


class FetchHarness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.docs = self.tmp / "docs"
        self.docs.mkdir()
        self.addCleanup(setattr, web_fetch, "DOCS", web_fetch.DOCS)
        self.addCleanup(setattr, web_fetch, "HISTORY_PATH", web_fetch.HISTORY_PATH)
        self.addCleanup(setattr, web_fetch, "LEGACY_HISTORY_PATH", web_fetch.LEGACY_HISTORY_PATH)
        web_fetch.DOCS = self.docs
        web_fetch.HISTORY_PATH = self.tmp / "data" / "history.jsonl"
        web_fetch.LEGACY_HISTORY_PATH = self.docs / "history.jsonl"
        self.clock = [FIXED_NOW]
        self.addCleanup(setattr, web_fetch, "now_cn", web_fetch.now_cn)
        web_fetch.now_cn = lambda: self.clock[0]
        self._cfg = base_cfg([("珠海", "成都", ["tongcheng"])])
        self.addCleanup(setattr, watch, "load_config", watch.load_config)
        watch.load_config = lambda *a, **k: self._cfg
        self.addCleanup(setattr, watch, "fetch_tongcheng", watch.fetch_tongcheng)
        self.addCleanup(setattr, watch, "fetch_ctrip", watch.fetch_ctrip)
        self.addCleanup(setattr, watch, "push_pushplus", watch.push_pushplus)
        self.calls = {"tongcheng": 0, "ctrip": 0}
        self.price = 850
        self.tc_fail = False
        watch.fetch_tongcheng = self._tc
        watch.fetch_ctrip = self._ct
        self.pushed = []
        watch.push_pushplus = lambda token, title, text: (self.pushed.append((token, title, text)) or '{"code":200}')
        os.environ.pop("PUSHPLUS_TOKEN", None)
        os.environ.pop("WECOM_WEBHOOK", None)
        self.addCleanup(os.environ.pop, "PUSHPLUS_TOKEN", None)
        self.addCleanup(os.environ.pop, "WECOM_WEBHOOK", None)

    def _dates(self):
        return ["2027-01-20", "2027-01-21", "2027-01-22"]

    def _tc(self, route, cfg):
        self.calls["tongcheng"] += 1
        if self.tc_fail:
            raise RuntimeError("模拟同程接口限流异常")
        return fake_tc_rows(self._dates(), self.price)

    def _ct(self, route, cfg):
        self.calls["ctrip"] += 1
        return fake_ctrip_rows(self._dates(), self.price + 10)

    def run_once(self):
        self.clock[0] += timedelta(minutes=10)
        web_fetch.main()
        return json.loads((self.docs / "data.json").read_text(encoding="utf-8"))

    def seed_history(self, prices):
        lines = []
        for i, p in enumerate(prices):
            day = FIXED_NOW - timedelta(days=10 - i)  # 10 个不同历史自然日
            ts = day.replace(hour=12, minute=0).isoformat(timespec="seconds")
            lines.append(json.dumps({"ts": ts, "route": "ZUH-CTU", "source": "tongcheng",
                                     "date": "2027-01-20", "price": p, "direct": True}, ensure_ascii=False))
        (self.docs / "history.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


class TestCompareAndTransfer(unittest.TestCase):
    """1、2 项：多出发地比价组与接驳模板。"""

    def test_build_compare_group_merges_and_prefills_template(self):
        cfg = base_cfg([("珠海", "杭州", ["tongcheng"])])
        out, notes = config_tool.build_compare_group(cfg, "成都", "珠海,广州,深圳,ZUH")
        pairs = [(r["from"], r["to"]) for r in out["routes"]]
        self.assertEqual(len(pairs), len(set(pairs)), "不应有重复航线对")
        codes = {(r["from"], r["to"]) for r in out["routes"]}
        for oc in ("ZUH", "CAN", "SZX"):
            self.assertIn((oc, "CTU"), codes)
        by_pair = {(r["from"], r["to"]): r for r in out["routes"]}
        self.assertEqual(by_pair[("CAN", "CTU")]["connect_cost"], 100)
        self.assertEqual(by_pair[("SZX", "CTU")]["connect_cost"], 80)
        self.assertTrue(notes)

    def test_compare_group_replace_and_invalid(self):
        cfg = base_cfg([("珠海", "杭州", ["tongcheng"]), ("珠海", "厦门", ["tongcheng"])])
        out, _ = config_tool.build_compare_group(cfg, "CTU", "ZUH,CAN", replace=True)
        self.assertEqual(len(out["routes"]), 2)
        self.assertTrue(all(r["to"] == "CTU" for r in out["routes"]))
        with self.assertRaises(config_tool.ConfigError) as cm:
            config_tool.build_compare_group(cfg, "成都", "珠海,不存在的城市XYZ")
        self.assertIn("compare_origins", cm.exception.fields)
        with self.assertRaises(config_tool.ConfigError):
            config_tool.build_compare_group(cfg, "成都", "成都")  # 出发=目的全跳过

    def test_transfer_templates_survive_and_apply(self):
        cfg = base_cfg([("广州", "成都", ["tongcheng"]), ("珠海", "成都", ["tongcheng"])])
        out, notes = config_tool.apply_transfer_templates(cfg)
        self.assertEqual(out["routes"][0]["connect_cost"], 100)
        self.assertEqual(out["routes"][1]["connect_cost"], 0)
        self.assertIn("transfer_templates", config_tool.clean_for_save(out))
        # 自定义模板编辑后保留
        cfg2 = dict(out, transfer_templates=[{"from_airport": "CAN", "label": "自定义大巴", "cost": 123, "note": "测试"}])
        n2, _ = config_tool.normalize_config(cfg2, today=FIXED_NOW.date())
        self.assertEqual(n2["transfer_templates"][0]["cost"], 123)
        out2, _ = config_tool.apply_transfer_templates(n2)
        self.assertEqual(out2["routes"][0]["connect_cost"], 123)

    def test_preview_ops_compare_and_transfer(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        shutil.copy(BASE_DIR / "config.json", Path(tmp.name) / "config.json")
        svc = FlightService(Path(tmp.name), enable_auto=False)
        self.addCleanup(svc.close)
        draft = base_cfg([("珠海", "成都", ["tongcheng"])])
        res = svc.preview_op(draft, "compare_group", dest="成都", origins="珠海,广州,澳门", replace=False)
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(len(res["config"]["routes"]), 3)
        res2 = svc.preview_op(res["config"], "apply_transfer", indices=None)
        self.assertTrue(res2["ok"])
        # 持久化后仍在配置里
        saved = svc.save_config(res2["config"])
        self.assertIn("transfer_templates", saved["config"])


class TestThrottleAndCooldown(unittest.TestCase):
    """3 项：礼貌节流与指数退避冷却（纯函数 + web_fetch 集成）。"""

    def test_polite_sleep_toggle(self):
        os.environ["FW_DISABLE_THROTTLE"] = "1"
        with mock.patch.object(sources.time, "sleep") as sl:
            self.assertEqual(sources.polite_sleep(1.0, 2.0), 0.0)
            sl.assert_not_called()
        os.environ.pop("FW_DISABLE_THROTTLE", None)
        self.addCleanup(os.environ.__setitem__, "FW_DISABLE_THROTTLE", "1")
        with mock.patch.object(sources.time, "sleep") as sl:
            d = sources.polite_sleep(1.0, 2.0)
            self.assertTrue(1.0 <= d <= 2.0)
            sl.assert_called_once_with(d)

    def test_cooldown_progression_and_reset(self):
        st = {}
        now = 1_000_000.0
        st = sources.update_source_cooldown(st, "tongcheng", False, now, base_min=30)
        self.assertEqual(sources.cooldown_remaining_sec(st, "tongcheng", now), 0)  # 第 1 次失败不冷却
        st = sources.update_source_cooldown(st, "tongcheng", False, now, base_min=30)
        self.assertAlmostEqual(sources.cooldown_remaining_sec(st, "tongcheng", now), 30 * 60)
        st = sources.update_source_cooldown(st, "tongcheng", False, now + 1800, base_min=30)
        self.assertAlmostEqual(sources.cooldown_remaining_sec(st, "tongcheng", now + 1800), 60 * 60)
        for _ in range(6):
            st = sources.update_source_cooldown(st, "tongcheng", False, now + 3600, base_min=30)
        self.assertAlmostEqual(sources.cooldown_remaining_sec(st, "tongcheng", now + 3600), 240 * 60)  # 封顶 240
        st2 = sources.update_source_cooldown(st, "tongcheng", True, now + 3600, base_min=30)
        self.assertEqual(sources.cooldown_remaining_sec(st2, "tongcheng", now + 3600), 0)
        self.assertEqual(st2["tongcheng"]["consec_fail"], 0)
        # 原入参不被修改（纯函数）
        self.assertNotEqual(st, st2)

    def test_web_fetch_skips_cooling_source_without_false_failure(self):
        h = FetchHarness("run")
        h.setUp()
        self.addCleanup(h.tearDown)
        h._cfg = base_cfg([("珠海", "成都", ["tongcheng", "ctrip"])])
        # 预置同程处于冷却
        (h.docs / "source_cooldown.json").write_text(json.dumps(
            {"tongcheng": {"consec_fail": 3, "cooldown_until": time.time() + 3600}}), encoding="utf-8")
        out = h.run_once()
        self.assertEqual(h.calls["tongcheng"], 0, "冷却中的源不应发起请求")
        self.assertGreater(h.calls["ctrip"], 0)
        self.assertIn("tongcheng", out["cooldown"])
        self.assertFalse(any(f["source"] == "tongcheng" for f in out["health"]["failed"]),
                         "冷却跳过不能误报为抓取失败")

    def test_web_fetch_records_cooldown_after_two_full_failures(self):
        h = FetchHarness("run")
        h.setUp()
        self.addCleanup(h.tearDown)
        h.tc_fail = True
        h.run_once()
        st1 = json.loads((h.docs / "source_cooldown.json").read_text(encoding="utf-8"))
        self.assertEqual(st1["tongcheng"]["consec_fail"], 1)
        self.assertEqual(st1["tongcheng"]["cooldown_until"], 0)
        h.run_once()
        st2 = json.loads((h.docs / "source_cooldown.json").read_text(encoding="utf-8"))
        self.assertEqual(st2["tongcheng"]["consec_fail"], 2)
        self.assertGreater(st2["tongcheng"]["cooldown_until"], time.time())

    def test_service_exposes_cooldown(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        shutil.copy(BASE_DIR / "config.json", Path(tmp.name) / "config.json")
        (Path(tmp.name) / "docs").mkdir()
        (Path(tmp.name) / "docs" / "data.json").write_text(json.dumps({
            "generated_at": "2026-12-22T10:00:00", "routes": [], "cooldown": {"ctrip": 25}
        }), encoding="utf-8")
        svc = FlightService(Path(tmp.name), enable_auto=False)
        self.addCleanup(svc.close)
        self.assertEqual(svc.overview()["cooldown"]["ctrip"], 25)


class TestPercentileAndCardPush(unittest.TestCase):
    """4、8 项：历史分位、低分位提醒、Markdown 卡片推送与间隔降噪。"""

    def test_price_percentile_math(self):
        self.assertEqual(domain_rules.price_percentile([900], 800), (None, 900))  # 样本太少
        hist = [800, 900, 1000, 1100, 1200]
        self.assertEqual(domain_rules.price_percentile(hist, 700), (0, 800))
        self.assertEqual(domain_rules.price_percentile(hist, 850), (20, 800))
        self.assertEqual(domain_rules.price_percentile(hist, 1300), (100, 800))
        self.assertIsNone(domain_rules.price_percentile([], 800)[0])
        self.assertTrue(domain_rules.match_low_percentile(20, 20))
        self.assertFalse(domain_rules.match_low_percentile(21, 20))

    def test_web_fetch_day_percentile_and_low_pct_alert(self):
        h = FetchHarness("run")
        h.setUp()
        self.addCleanup(h.tearDown)
        h.seed_history([900, 880, 860, 840, 820, 800, 900, 880, 860, 840])
        h.price = 810  # 仅高于历史 1 次报价，低分位
        out = h.run_once()
        r = next(r for r in out["routes"] if r["key"] == "ZUH-CTU")
        d20 = next(d for d in r["days"] if d["date"] == "2027-01-20")
        self.assertIsNotNone(d20["pct_rank"])
        self.assertLessEqual(d20["pct_rank"], 20)
        self.assertEqual(d20["hist_low"], 800)
        self.assertEqual(d20["diff_low"], 10)
        kinds = [a["kind"] for a in out["alerts"]]
        self.assertIn("low_pct", kinds)
        self.assertIsNotNone(r.get("pct_min"))

    def test_pushplus_template_autodetect(self):
        bodies = []

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"code":200}'

        def fake_urlopen(req, timeout=20):
            bodies.append(json.loads(req.data.decode("utf-8")))
            return Resp()

        with mock.patch.object(notify.urllib.request, "urlopen", fake_urlopen):
            notify.push_pushplus("tok", "标题", "| a | b |\n|---|---|\n| 1 | 2 |")
            notify.push_pushplus("tok", "标题", "普通纯文本")
            notify.push_pushplus("tok", "标题", "<table><tr><td>x</td></tr></table>")
        self.assertEqual(bodies[0]["template"], "markdown")
        self.assertEqual(bodies[1]["template"], "txt")
        self.assertEqual(bodies[2]["template"], "html")

    def test_markdown_table_push_and_rate_limit(self):
        h = FetchHarness("run")
        h.setUp()
        self.addCleanup(h.tearDown)
        h.seed_history([900, 880, 860, 840, 820, 800, 900, 880, 860, 840])
        cfg = base_cfg([("珠海", "成都", ["tongcheng"])])
        cfg["rules"]["below_price"] = 1000  # 850 裸票触发目标价提醒
        cfg["rules"]["push_min_interval_min"] = 0
        h._cfg = cfg
        os.environ["PUSHPLUS_TOKEN"] = "unit-test-token"
        out1 = h.run_once()
        self.assertEqual(len(h.pushed), 1)
        token, title, text = h.pushed[0]
        self.assertEqual(token, "unit-test-token")
        self.assertIn("机票提醒", title)
        self.assertIn("|---", text.replace(" ", ""))
        self.assertIn("低于目标价", text)

        # 开启 60 分钟推送最小间隔：模拟刚在 10 分钟前推过，再产生新的提醒（如涨价/新日期）不应重复推送
        cfg["rules"]["push_min_interval_min"] = 60
        h._cfg = cfg
        d_prev = json.loads((h.docs / "data.json").read_text(encoding="utf-8"))
        d_prev["push_state"]["last_push"] = (h.clock[0] - timedelta(minutes=10)).isoformat(timespec="seconds")
        (h.docs / "data.json").write_text(json.dumps(d_prev, ensure_ascii=False), encoding="utf-8")
        # 移除提醒去重标记（模拟新的一天或新类型提醒）
        for f in ("alerts.json",):
            if (h.docs / f).exists():
                (h.docs / f).write_text("[]", encoding="utf-8")
        if (h.docs / "push_state.json").exists():
            (h.docs / "push_state.json").unlink()
        h.pushed.clear()
        h.price = 700  # 更大降幅，新的提醒文本
        # 同时删除 data.json 中的已提醒去重键（web_fetch 用 alert_keys 集合从 alerts_log 读）
        h.run_once()
        self.assertEqual(len(h.pushed), 0, "最小间隔内普通提醒应被降噪合并且不推送")


class TestMatrixTrendAndProfiles(unittest.TestCase):
    """5、6、7 项：往返热力图、按抓取日期走势、Profiles 方案切换与接口。"""

    def setUp(self):
        self.tmpobj = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpobj.cleanup)
        self.dir = Path(self.tmpobj.name)
        shutil.copy(BASE_DIR / "config.json", self.dir / "config.json")
        (self.dir / "docs").mkdir()
        (self.dir / "web").mkdir()
        shutil.copy(BASE_DIR / "web" / "console.html", self.dir / "web" / "console.html")
        self.svc = FlightService(self.dir, enable_auto=False)
        self.addCleanup(self.svc.close)
        self.server = make_server(self.svc, port=0)
        self.port = self.server.server_address[1]
        import threading
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()

        def stop_server():
            self.server.shutdown()
            self.server.server_close()

        self.addCleanup(stop_server)

    def http(self, method, path, body=None, ctype="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = ctype
        conn.request(method, path, body=payload, headers=headers)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        try:
            return r.status, json.loads(data.decode("utf-8"))
        except ValueError:
            return r.status, data

    def write_demo_data(self):
        rout = {"key": "ZUH-CTU", "label": "珠海-成都", "short": "珠海→成都", "from": "ZUH", "to": "CTU",
                "surcharge": 200, "connect_cost": 0, "stale": False,
                "days": [{"date": "2027-01-20", "total_min": 1000, "min": 800},
                         {"date": "2027-01-21", "total_min": 900, "min": 700}]}
        rret = {"key": "CTU-ZUH", "label": "成都-珠海", "short": "成都→珠海", "from": "CTU", "to": "ZUH",
                "surcharge": 200, "connect_cost": 0, "stale": False,
                "days": [{"date": "2027-01-19", "total_min": 600, "min": 400},
                         {"date": "2027-01-21", "total_min": 800, "min": 600},
                         {"date": "2027-01-22", "total_min": 750, "min": 550}]}
        (self.dir / "docs" / "data.json").write_text(json.dumps(
            {"window": {"begin": "2027-01-20", "end": "2027-01-22"}, "routes": [rout, rret]}), encoding="utf-8")
        hist = [
            {"ts": "2027-01-10T09:00:00", "route": "ZUH-CTU", "source": "tongcheng", "date": "2027-01-20", "price": 900, "direct": True},
            {"ts": "2027-01-10T09:00:00", "route": "ZUH-CTU", "source": "ctrip", "date": "2027-01-20", "price": 820, "direct": True},
            {"ts": "2027-01-11T09:00:00", "route": "ZUH-CTU", "source": "tongcheng", "date": "2027-01-20", "price": 950, "direct": True},
            {"ts": "2027-01-11T09:00:00", "route": "ZUH-CTU", "source": "tongcheng", "date": "2027-01-20", "price": 300, "direct": False},
        ]
        (self.dir / "docs" / "history.jsonl").write_text("\n".join(json.dumps(x) for x in hist) + "\n", encoding="utf-8")

    def test_roundtrip_matrix_and_missing_pair(self):
        self.write_demo_data()
        st, m = self.http("GET", "/api/matrix?o=" + urllib.parse.quote("珠海") + "&d=" + urllib.parse.quote("成都"))
        self.assertEqual(st, 200)
        self.assertTrue(m["available"])
        # 最优：去 01-21 (900) + 返 01-21 (800) = 1700；去 01-20 返 01-21 = 1000+800=1800；去 01-21 返 01-22 = 900+750=1650
        self.assertEqual(m["best"]["total"], 1650)
        self.assertEqual(m["best"]["d_out"], "2027-01-21")
        self.assertEqual(m["best"]["stay_days"], 1)
        self.assertIsNone(m["cells"]["2027-01-20"]["2027-01-19"], "返程早于去程应置空")
        # 缺返程提示
        m2 = self.svc.roundtrip_matrix("广州", "成都")
        self.assertFalse(m2["available"])
        self.assertTrue(len(m2["missing_routes"]) >= 1)
        # 补齐航线预演
        res = self.svc.preview_op(self.svc.overview()["config"], "ensure_roundtrip", origin="广州", dest="成都")
        pairs = {(r["from"], r["to"]) for r in res["config"]["routes"]}
        self.assertIn(("CAN", "CTU"), pairs)
        self.assertIn(("CTU", "CAN"), pairs)
        # 非法城市字段错误
        st_err, jerr = self.http("GET", "/api/matrix?o=???&d=" + urllib.parse.quote("成都"))
        self.assertEqual(st_err, 400)
        self.assertIn("matrix_o", jerr["fields"])

    def test_chart_by_fetch_mode(self):
        self.write_demo_data()
        cfg = json.loads((self.dir / "config.json").read_text(encoding="utf-8"))
        cfg["monitor_window"] = {"begin": "2027-01-20", "end": "2027-01-22"}
        (self.dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        st, ch = self.http("GET", "/api/chart?mode=by_fetch")
        self.assertEqual(st, 200)
        self.assertTrue(ch["available"])
        self.assertEqual(ch["dates"], ["2027-01-10", "2027-01-11"])
        s0 = next(s for s in ch["series"] if s["key"] == "ZUH-CTU")
        # 01-10 最低直飞 820 + 机建 200 + 接驳 0 = 1020；01-11 直飞最低 950 + 200 = 1150（中转 300 不计）
        self.assertEqual(s0["points"], [1020, 1150])
        # 默认模式不受影响
        st2, ch2 = self.http("GET", "/api/chart")
        self.assertEqual(st2, 200)
        self.assertEqual(ch2["mode"], "by_date")

    def test_profiles_crud_switch_and_validation(self):
        draft = self.svc.overview()["config"]
        draft["monitor_window"] = {"begin": "2027-02-01", "end": "2027-02-07"}
        st, s1 = self.http("POST", "/api/profiles/save", {"name": "春节方案", "config": draft})
        self.assertEqual(st, 200, s1)
        self.assertEqual(s1["active_profile"], "春节方案")
        self.assertTrue((self.dir / "profiles" / "春节方案.json").exists())

        # 修改当前配置后加载方案能完整恢复时间窗口
        draft2 = dict(s1["config"])
        draft2["monitor_window"] = {"begin": "2027-05-01", "end": "2027-05-05"}
        self.http("POST", "/api/config", {"config": draft2})
        # 改自动抓取设置也不能把 active_profile 冲掉
        self.http("POST", "/api/local", {"auto_enabled": True, "auto_interval_min": 45})
        st_l, j_l = self.http("POST", "/api/profiles/load", {"name": "春节方案"})
        self.assertEqual(st_l, 200)
        self.assertEqual(j_l["config"]["monitor_window"]["begin"], "2027-02-01")
        ov = self.svc.overview()
        self.assertEqual(ov["active_profile"], "春节方案")
        self.assertEqual(ov["local"]["auto_interval_min"], 45)

        # 路径穿越等非法名称被拒绝且不越界写盘
        for bad in ("../evil", "a/b", "x.json", "", "a\\b"):
            st_b, jb = self.http("POST", "/api/profiles/save", {"name": bad, "config": draft})
            self.assertEqual(st_b, 400, f"bad name {bad!r} should be 400")
            self.assertIn("profile_name", jb["fields"])
        self.assertFalse((self.dir.parent / "evil.json").exists())
        st_404, _ = self.http("POST", "/api/profiles/load", {"name": "不存在方案"})
        self.assertEqual(st_404, 400)
        # 删除方案
        st_d, jd = self.http("POST", "/api/profiles/delete", {"name": "春节方案"})
        self.assertEqual(st_d, 200)
        self.assertEqual(jd["active_profile"], "")
        self.assertFalse((self.dir / "profiles" / "春节方案.json").exists())

    def test_new_post_routes_still_csrf_guarded(self):
        st, _ = self.http("POST", "/api/profiles/save", {"name": "x"}, ctype="text/plain")
        self.assertEqual(st, 415)


class TestWorkflowAndSlimWatch(unittest.TestCase):
    """9、10 项：Actions 频率与旧报表瘦身。"""

    def test_bat_files_use_native_gbk_without_chcp65001(self):
        """防回归：含中文的 .bat 必须存为 GBK 且不混用 chcp 65001，否则 cmd 会闪退。"""
        bats = list(BASE_DIR.glob("*.bat")) + [BASE_DIR.parent / "启动机票监控.bat"]
        for b in bats:
            if not b.exists():
                continue
            raw = b.read_bytes()
            text = raw.decode("gbk")  # 非 GBK 字节直接抛 UnicodeDecodeError
            self.assertNotIn("chcp 65001", text.lower(), f"{b.name} 不应在含非 ASCII 字符时切换 chcp 65001")
            self.assertIn("\r\n", text, f"{b.name} 应使用 CRLF 换行")

    def test_workflow_cadence_and_cooldown_commit(self):
        y = (BASE_DIR / ".github" / "workflows" / "update.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "9,39 0-15 * * *"', y)
        self.assertIn("docs/source_cooldown.json", y)
        self.assertIn("Run tests", y)
        for k in ("begin_date:", "end_date:", "from_city:", "pairs:"):
            self.assertIn(k, y)

    def test_watch_slim_and_unified_board(self):
        self.assertFalse(hasattr(watch, "write_report"))
        self.assertFalse(hasattr(watch, "build_report"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / "docs").mkdir()
        cfg = base_cfg([("珠海", "成都", ["tongcheng"])])
        # 无 data.json 时安全返回 None 不报错
        self.assertIsNone(watch._refresh_local_board(d))
        # 有 data.json + index.html 时生成 local.html
        (d / "docs" / "data.json").write_text(json.dumps({"routes": []}), encoding="utf-8")
        shutil.copy(BASE_DIR / "docs" / "index.html", d / "docs" / "index.html")
        out = watch._refresh_local_board(d)
        self.assertEqual(out, d / "docs" / "local.html")
        self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
