# -*- coding: utf-8 -*-
"""第 11 轮优化新增功能测试：纯函数规则、历史库迁移、恢复有票、临近心理价、合并推送、晨报/周报、失联去重与前端钩子。"""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

os.environ["FW_DISABLE_THROTTLE"] = "1"

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "tests"))

import web_fetch  # noqa: E402
from flight_core import config as config_tool, rules as domain_rules, service as svc_mod  # noqa: E402
from test_new_features import FetchHarness, base_cfg, fake_tc_rows  # noqa: E402

FIXED_MONDAY = datetime(2026, 12, 21, 9, 30, 0)


class TestNewPureRules(unittest.TestCase):
    def test_valid_hhmm(self):
        self.assertTrue(domain_rules.valid_hhmm("00:00"))
        self.assertTrue(domain_rules.valid_hhmm("23:59"))
        self.assertTrue(domain_rules.valid_hhmm("08:00"))
        for bad in ("24:00", "12:60", "8:00", "0800", "", None, 800):
            self.assertFalse(domain_rules.valid_hhmm(bad), repr(bad))

    def test_match_near_target_band(self):
        self.assertTrue(domain_rules.match_near_target(820, 800, 0.05))
        self.assertFalse(domain_rules.match_near_target(800, 800, 0.05), "等于心理价属于 target 而非临近")
        self.assertFalse(domain_rules.match_near_target(790, 800, 0.05), "低于心理价不属于临近")
        self.assertFalse(domain_rules.match_near_target(860, 800, 0.05), "超出 5% 区间不报")
        self.assertFalse(domain_rules.match_near_target(820, 800, 0), "near_pct=0 关闭")
        self.assertFalse(domain_rules.match_near_target(None, 800, 0.05))

    def test_date_deep_link(self):
        u = domain_rules.date_deep_link("https://zlibrary-zli.github.io/flight-watch/", "ZUH-TSN", "2027-02-03")
        self.assertEqual(u, "https://zlibrary-zli.github.io/flight-watch/?open=ZUH-TSN%7C2027-02-03")
        self.assertNotIn("|", u.split("?open=")[1])
        self.assertEqual(domain_rules.date_deep_link("", "ZUH-TSN", "2027-02-03"), "")

    def test_digest_due_daily_and_quiet_independent(self):
        dt = datetime(2026, 12, 21, 8, 5)
        d, w, mon = domain_rules.digest_due(dt, True, "08:00", None, True, 1, "09:00", None)
        self.assertTrue(d)
        self.assertFalse(w, "09:00 前不发周报")
        self.assertEqual(mon, "2026-12-21")
        d2, _, _ = domain_rules.digest_due(dt, True, "08:00", "2026-12-21", False, 1, "09:00", None)
        self.assertFalse(d2, "今日已发过晨报则不重发")

    def test_digest_due_weekly_monday(self):
        dt = FIXED_MONDAY
        _, w, mon = domain_rules.digest_due(dt, False, "08:00", None, True, 1, "09:00", None)
        self.assertTrue(w)
        self.assertEqual(mon, "2026-12-21")
        _, w_same, _ = domain_rules.digest_due(dt, False, "08:00", None, True, 1, "09:00", "2026-12-21")
        self.assertFalse(w_same, "本周已发过周报则不重发")

    def test_digest_rows_selects_cheapest(self):
        out = {"routes": [
            {"key": "ZUH-PEK", "short": "北京", "below_price": 900, "days": [
                {"date": "2027-02-03", "week": "周三", "min": 880, "total_min": 1150, "pct_rank": 30},
                {"date": "2027-02-02", "week": "周二", "min": 850, "total_min": 1100, "pct_rank": 10},
            ]},
            {"key": "ZUH-OLD", "short": "旧线", "stale": True, "days": [{"date": "2027-02-02", "min": 1, "total_min": 1}]},
        ]}
        rows = domain_rules.digest_rows(out, "https://example.com")
        self.assertEqual(len(rows), 1, "stale 航线不进摘要")
        self.assertEqual(rows[0]["date"], "2027-02-02")
        self.assertIn("%7C", rows[0]["link"])

    def test_config_new_rules_validation(self):
        cfg = base_cfg([("珠海", "天津", ["tongcheng"])])
        cfg["push_daily"] = True
        cfg["rules"].update({
            "daily_digest_time": "08:00", "weekly_digest": True, "weekly_digest_day": 2,
            "weekly_digest_time": "09:30", "near_target_pct": 0.08,
            "stale_alert_hours": 4, "stale_alert_interval_hours": 8,
        })
        out, _ = config_tool.normalize_config(cfg)
        self.assertEqual(out["rules"]["near_target_pct"], 0.08)
        self.assertEqual(out["rules"]["weekly_digest_day"], 2)

        for bad in ({"daily_digest_time": "25:00"}, {"weekly_digest_day": 8},
                    {"weekly_digest_time": "9点"}, {"near_target_pct": 0.9}, {"stale_alert_hours": 0}):
            bad_cfg = base_cfg([("珠海", "天津", ["tongcheng"])])
            bad_cfg["rules"].update(bad)
            with self.assertRaises(config_tool.ConfigError, msg=str(bad)):
                config_tool.normalize_config(bad_cfg)

    def test_route_below_price_override_preserved(self):
        cfg = base_cfg([("珠海", "天津", ["tongcheng"])])
        cfg["rules"]["below_price"] = 1000
        cfg["routes"][0]["below_price"] = 880
        out, _ = config_tool.normalize_config(cfg)
        self.assertEqual(out["routes"][0]["below_price"], 880)

    def test_classify_ctrip_flags(self):
        win = {"2027-01-20": {"price": 800}, "2027-01-21": {"price": 600}, "2027-01-22": {"price": 700}}
        ref = {"2027-01-20": {"price": 810, "direct": True}, "2027-01-21": {"price": 800, "direct": True}}
        domain_rules.classify_ctrip(win, ref, base_cfg([("珠海", "天津", ["ctrip"])]))
        self.assertTrue(win["2027-01-20"]["direct"])
        self.assertTrue(win["2027-01-20"]["direct_inferred"])
        self.assertFalse(win["2027-01-20"]["inferred_no_ref"])
        self.assertFalse(win["2027-01-21"]["direct"], "比直飞基准低 10% 以上判为中转")
        self.assertFalse(win["2027-01-21"]["direct_inferred"])
        self.assertFalse(win["2027-01-21"]["inferred_no_ref"])
        self.assertTrue(win["2027-01-22"]["direct"], "无同程基准时兜底按直飞参考")
        self.assertTrue(win["2027-01-22"]["inferred_no_ref"])

    def test_history_resolver_and_static_frontend_hooks(self):
        self.assertTrue(callable(svc_mod._resolve_history_file))
        html = (BASE_DIR / "docs" / "index.html").read_text(encoding="utf-8")
        for token in ('data-dep-preset', 'applyDeepLinkOnce', 'data-save-route-targets', 'data-toggle-theme',
                      '直飞待核', 'commitRemoteConfig', '详情直达链接', 'depWinActive()'):
            self.assertIn(token, html)
        console = (BASE_DIR / "web" / "console.html").read_text(encoding="utf-8")
        for token in ('data-rf="below_price"', 'daily_digest_time', 'weekly_digest_time',
                      'near_target_pct', 'stale_alert_hours', 'push_daily'):
            self.assertIn(token, console)
        self.assertIn('feibi-v8', (BASE_DIR / "docs" / "sw.js").read_text(encoding="utf-8"))
        wf = (BASE_DIR / ".github" / "workflows" / "update.yml").read_text(encoding="utf-8")
        self.assertIn('data/history.jsonl', wf)
        self.assertIn('git rm --cached --ignore-unmatch', wf)
        # 防回归：新增点击分支必须位于顶层事件委托内、而非某个 if 块大括号内部
        pos_toggle = html.index("if (e.target.closest('[data-toggle-theme]'))")
        pos_save_fm = html.index("if (e.target.closest('[data-save-flight-default]'))")
        self.assertLess(pos_toggle, pos_save_fm)


class TestFetchNewFeatures(FetchHarness):
    def _custom_cfg(self, route_below=None, near_pct=0.05):
        cfg = base_cfg([("珠海", "成都", ["tongcheng", "ctrip"])])
        cfg["rules"]["below_price"] = 800
        cfg["rules"]["near_target_pct"] = near_pct
        cfg["rules"]["weekly_digest"] = False
        cfg["push_daily"] = False
        cfg["site_url"] = "https://zlibrary-zli.github.io/flight-watch/"
        if route_below is not None:
            cfg["routes"][0]["below_price"] = route_below
        out, _ = config_tool.normalize_config(cfg, today=self.clock[0].date())
        return out

    def test_history_migration_and_active_route_filter(self):
        # 预置旧 docs/history.jsonl，含一条非当前监控航线的历史脏数据
        legacy = self.docs / "history.jsonl"
        rows = [
            {"ts": "2026-12-20T12:00:00", "route": "ZUH-CTU", "source": "tongcheng", "date": "2027-01-20", "price": 860, "direct": True},
            {"ts": "2026-12-20T12:00:00", "route": "HGH-NNG", "source": "tongcheng", "date": "2027-01-20", "price": 500, "direct": True},
        ]
        legacy.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        self._cfg = self._custom_cfg()
        out = self.run_once()
        self.assertFalse(legacy.exists(), "迁移后旧 docs/history.jsonl 应删除")
        self.assertTrue(web_fetch.HISTORY_PATH.exists(), "新库应在 data/history.jsonl")
        new_rows = [json.loads(l) for l in web_fetch.HISTORY_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertTrue(new_rows)
        self.assertEqual({r["route"] for r in new_rows}, {"ZUH-CTU"}, "退役航线历史应被清理")
        # 航班号与携程直飞待核字段
        self.assertIn("inferred", out["routes"][0]["days"][0]["offers"][0])

    def test_restored_alert_after_gone(self):
        self._cfg = self._custom_cfg()
        self.run_once()  # run 1 baseline 建立历史
        self.tc_fail = False

        def missing_one(route, cfg):
            return fake_tc_rows(["2027-01-21", "2027-01-22"], self.price)
        import watch
        watch.fetch_tongcheng = missing_one
        out2 = self.run_once()
        gone_keys = out2["tracking"]["gone_dates"]
        self.assertIn("ZUH-CTU|2027-01-20|tongcheng", gone_keys)

        watch.fetch_tongcheng = self._tc  # 恢复全部日期
        out3 = self.run_once()
        self.assertNotIn("ZUH-CTU|2027-01-20|tongcheng", out3["tracking"]["gone_dates"])
        log = json.loads((self.docs / "alerts.json").read_text(encoding="utf-8"))
        kinds = [a["kind"] for a in log]
        self.assertIn("gone", kinds)
        self.assertIn("restored", kinds)

    def test_near_target_with_route_override(self):
        self._cfg = self._custom_cfg(route_below=1000, near_pct=0.05)
        self.price = 1100  # 首轮高于临近区间(1000,1050]，只建基线
        self.run_once()
        self.price = 1020  # 落入航线级心理价 1000 的临近区间（而非全局 800）
        self.run_once()
        log = json.loads((self.docs / "alerts.json").read_text(encoding="utf-8"))
        near = [a for a in log if a.get("kind") == "near_target"]
        self.assertTrue(near, "应产生 near_target 提醒")
        self.assertIn("¥1000", near[0]["desc"], "应使用航线级 below_price 而非全局 800")

    def test_merged_push_daily_plus_alerts_and_deep_links(self):
        self._cfg = self._custom_cfg(route_below=800, near_pct=0)
        self.price = 900
        self.run_once()  # 基线，不推
        self.assertEqual(len(self.pushed), 0)
        os.environ["PUSHPLUS_TOKEN"] = "test-token-for-unit"
        self._cfg["push_daily"] = True
        self._cfg["rules"]["daily_digest_time"] = ""  # 立即到点
        self.price = 790  # 低于目标价触发 target + 晨报合并为一条
        out = self.run_once()
        self.assertEqual(len(self.pushed), 1, "普通提醒与晨报必须合并成单条消息")
        token, title, text = self.pushed[0]
        self.assertEqual(title, "机票提醒 · 每日摘要")
        self.assertIn("每日摘要", text)
        self.assertIn("?open=ZUH-CTU%7C", text, "推送里要带 URL 编码的直达链接")
        self.assertEqual(out["push_state"]["last_daily"], self.clock[0].date().isoformat())
        # 紧接着再跑一轮，无新提醒且今日晨报已发 → 不再推送
        self.run_once()
        self.assertEqual(len(self.pushed), 1, "晨报去重 + 普通提醒去重后不应连发")

    def test_weekly_digest_bypasses_min_interval_and_dedup(self):
        self._cfg = self._custom_cfg()
        self.clock[0] = FIXED_MONDAY
        self._cfg["push_daily"] = False
        self._cfg["rules"]["weekly_digest"] = True
        self._cfg["rules"]["weekly_digest_day"] = 1
        self._cfg["rules"]["weekly_digest_time"] = "09:00"
        self._cfg["rules"]["push_min_interval_min"] = 720
        # normalize 后的 out 直接改字段即可，web_fetch 每次调用 load_config 读取 self._cfg
        self.price = 900
        self.run_once()
        os.environ["PUSHPLUS_TOKEN"] = "test-token-for-unit"
        # 第一轮在非 push 配置时已经生成 push_state（此时 token 为空不推）
        out2 = self.run_once()
        self.assertEqual(len(self.pushed), 1, "周报应不受 push_min_interval_min 抑制")
        self.assertIn("每周价格周报", self.pushed[0][1])
        self.assertEqual(out2["push_state"]["last_weekly"], "2026-12-21")
        self.run_once()
        self.assertEqual(len(self.pushed), 1, "本周内周报只发一次")

    def test_stale_health_alert_throttled(self):
        self._cfg = self._custom_cfg()
        self.price = 900
        self.run_once()
        os.environ["PUSHPLUS_TOKEN"] = "test-token-for-unit"
        # 伪造上次成功时间距今 10 小时，并让双源均失败
        dj = json.loads((self.docs / "data.json").read_text(encoding="utf-8"))
        dj["push_state"]["last_success_ts"] = (self.clock[0] - timedelta(hours=10)).isoformat()
        (self.docs / "data.json").write_text(json.dumps(dj, ensure_ascii=False), encoding="utf-8")
        import watch
        self.tc_fail = True
        def ct_boom(r, c):
            raise RuntimeError("ctrip 风控模拟")
        watch.fetch_ctrip = ct_boom
        self.run_once()
        self.assertGreaterEqual(len(self.pushed), 1)
        health_msgs = [p for p in self.pushed if "⚠️ 监控健康提醒" in p[2]]
        self.assertEqual(len(health_msgs), 1, "首轮失联应发一条健康提醒")
        first_ts = json.loads((self.docs / "data.json").read_text(encoding="utf-8"))["push_state"]["last_stale_alert"]
        self.run_once()
        after = json.loads((self.docs / "data.json").read_text(encoding="utf-8"))["push_state"]["last_stale_alert"]
        self.assertEqual(first_ts, after, "间隔不足 stale_alert_interval_hours 不应重复记录健康提醒时间")
        health_msgs2 = [p for p in self.pushed if "⚠️ 监控健康提醒" in p[2]]
        self.assertEqual(len(health_msgs2), 1, "间隔内不重复推送健康告警标题")


if __name__ == "__main__":
    import unittest
    unittest.main()
