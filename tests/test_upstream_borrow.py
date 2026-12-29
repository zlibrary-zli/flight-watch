# -*- coding: utf-8 -*-
"""对照上游原版借鉴与本轮新增能力的回归测试（纯标准库、不联网）。"""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

import app  # noqa: E402
from flight_core import config as config_tool, rules as domain_rules, sources as source_http  # noqa: E402


class UpstreamBorrowTests(unittest.TestCase):
    def setUp(self):
        self.old_env = os.environ.pop("FW_CTRIP_CID", None)

    def tearDown(self):
        if self.old_env is not None:
            os.environ["FW_CTRIP_CID"] = self.old_env

    def test_should_emit_alert_price_rules(self):
        # 从未发过 -> 发
        self.assertTrue(domain_rules.should_emit_alert("target", 900, None))
        # 同轮重复 -> 不发
        self.assertFalse(domain_rules.should_emit_alert("target", 800, [900], seen_this_run=True))
        # 同价/回涨未破前低 -> 不发
        self.assertFalse(domain_rules.should_emit_alert("target", 900, [900]))
        self.assertFalse(domain_rules.should_emit_alert("target", 850, [900, 800]))
        # 跌破已提醒最低价 -> 再发
        self.assertTrue(domain_rules.should_emit_alert("low", 780, [900, 800]))
        # rise 只有突破历史已提醒最高价才再发
        self.assertFalse(domain_rules.should_emit_alert("rise", 1200, [1200, 1250]))
        self.assertTrue(domain_rules.should_emit_alert("rise", 1300, [1200, 1250]))
        # gone 事件同键只发一次
        self.assertFalse(domain_rules.should_emit_alert("gone", 0, [0]))

    def test_three_char_chinese_city_not_mistaken_as_code(self):
        for cn, code in (("石家庄", "SJW"), ("哈尔滨", "HRB"), ("张家界", "DYG"), ("景德镇", "JDZ")):
            self.assertEqual(config_tool.resolve_code(cn), code)

    def test_clean_for_save_resolves_chinese_codes(self):
        out = config_tool.clean_for_save({
            "routes": [{"from": "珠海", "to": "石家庄", "key": "旧key", "label": "珠海→石家庄"}]
        })
        self.assertEqual(out["routes"][0]["from"], "ZUH")
        self.assertEqual(out["routes"][0]["to"], "SJW")
        self.assertNotIn("key", out["routes"][0])

    def test_replace_origins_resets_origin_template_connect(self):
        cfg = {
            "monitor_window": {"begin": "2027-02-01", "end": "2027-02-05"},
            "query": {"end_date": "2027-02-05"},
            "rules": {},
            "routes": [{
                "label": "广州→北京", "from": "CAN", "to": "PEK",
                "connect_cost": 100, "connect_note": "广州白云机场城际大巴接驳",
                "surcharge": 200, "enabled": True,
            }],
        }
        out, notes = config_tool.replace_origins(cfg, "珠海")
        r = out["routes"][0]
        self.assertEqual(r["from"], "ZUH")
        self.assertEqual(r["connect_cost"], 0)  # ZUH 模板为本地出发 0 元
        self.assertNotIn("广州", r.get("connect_note", ""))
        self.assertTrue(any("接驳" in n for n in notes))

    def test_find_running_instance_reuses_matching_server(self):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"ok": True, "app": "feibi-flight-watch"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_port
            self.assertEqual(app.find_running_instance("127.0.0.1", port, span=1, timeout=1), port)
            # 主入口检测到已运行实例时直接返回 0，不新建常驻服务
            with mock.patch.object(app, "FlightService") as fs:
                rc = app.main(["--no-browser", "--port", str(port)])
            self.assertEqual(rc, 0)
            fs.assert_not_called()
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertIsNone(app.find_running_instance("127.0.0.1", port, span=1, timeout=0.2))

    def test_ctrip_cid_override_and_cookie_extract(self):
        cookies = [
            "a=1; Path=/; HttpOnly",
            '_fxpcqlniredt="1234567890123.123456"; Path=/; Domain=.ctrip.com; Max-Age=3600',
        ]
        self.assertEqual(source_http.extract_ctrip_cid(cookies), "1234567890123.123456")
        self.assertEqual(source_http.extract_ctrip_cid(["foo=bar"]), "")
        self.assertEqual(source_http._ctrip_head("my-cid-999")["cid"], "my-cid-999")

    def test_workflow_has_daytime_and_night_cron(self):
        y = (BASE_DIR / ".github" / "workflows" / "update.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "9,39 0-15 * * *"', y)
        self.assertIn('cron: "19 16-23 * * *"', y)


if __name__ == "__main__":
    unittest.main()
