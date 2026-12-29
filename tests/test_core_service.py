# -*- coding: utf-8 -*-
"""flight_core.service 深模块与 HTTP 接口测试（不联网、不写真实项目配置）。"""
import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib import request as urlreq, error as urlerr

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from flight_core import config as config_tool, service as service_mod, notify
from flight_core.server import make_server
from flight_core.service import FlightService

FAKE_FETCH_SRC = r'''# 假抓取脚本：模拟写 data.json + 校验密钥环境注入 + 慢模式用于取消测试
import json, os, sys, time
from datetime import date
from pathlib import Path

base = Path(__file__).resolve().parent
docs = base / "docs"
docs.mkdir(exist_ok=True)
cfg = json.loads((base / "config.json").read_text(encoding="utf-8"))
slow = cfg.get("brand_name") == "SLOW"
print("假抓取开始 brand=" + str(cfg.get("brand_name")), flush=True)
if os.environ.get("PUSHPLUS_TOKEN"):
    (docs / "secret_seen.txt").write_text(os.environ["PUSHPLUS_TOKEN"], encoding="utf-8")
if slow:
    for i in range(20):
        time.sleep(0.25)
        print("慢抓中 %d" % i, flush=True)
win = cfg["monitor_window"]
routes = []
for i, r in enumerate(cfg["routes"]):
    routes.append({
        "key": r["from"] + "-" + r["to"], "label": r["label"],
        "short": r["to"], "from": r["from"], "to": r["to"],
        "days": [{"date": win["begin"], "week": "周二", "min": 800 + i*50,
                  "total_min": 1000 + i*50, "offers": []},
                 {"date": win["end"], "week": "周三", "min": 900,
                  "total_min": 1100, "offers": []}],
    })
(docs / "data.json").write_text(json.dumps({
    "generated_at": "2026-12-29T13:00:00", "window": win, "routes": routes,
    "health": {"ok": True, "failed": []}, "alerts": []
}, ensure_ascii=False), encoding="utf-8")
print("数据已生成", flush=True)
print("本次新增历史 10 条，新增提醒 1 条", flush=True)
'''


def raw_http(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = dict(headers or {})
    payload = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if isinstance(body, (dict, list)) else body
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=payload, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    status = resp.status
    hs = dict(resp.getheaders())
    conn.close()
    return status, hs, data


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.td_obj = tempfile.TemporaryDirectory()
        self.addCleanup(self.td_obj.cleanup)
        self.base = Path(self.td_obj.name)
        self.addCleanup(self._cleanup_service)
        (self.base / "docs").mkdir()
        (self.base / "web").mkdir()
        cfg = json.loads((BASE_DIR / "config.json").read_text(encoding="utf-8"))
        (self.base / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        (self.base / "docs" / "index.html").write_text("<html><body><script></script></body></html>", encoding="utf-8")
        (self.base / "web" / "console.html").write_text("<!doctype html><title>控制台测试页</title>", encoding="utf-8")
        (self.base / "web_fetch.py").write_text(FAKE_FETCH_SRC, encoding="utf-8")
        self.svc = FlightService(self.base, enable_auto=False)

    def _cleanup_service(self):
        self.svc.close()
        time.sleep(0.1)

    def _wait_fetch_done(self, timeout=15):
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = self.svc.fetch_status()
            if not st["running"] and st["finished_at"]:
                return st
            time.sleep(0.05)
        self.fail("抓取超时未完成")

    def test_overview_and_chart_and_secrets_mask(self):
        ov = self.svc.overview()
        self.assertTrue(ov["ok"])
        self.assertIn("config", ov)
        self.assertFalse(ov["secrets"]["pushplus_set"])
        self.assertIn("zuh", {k.lower() for k in ov["city_map"].keys()})
        self.assertEqual(ov["city_map"]["ZUH"], "珠海")
        self.assertGreater(len(ov["city_map"]), 100)

        self.svc.save_config(ov["config"], secrets={"pushplus_token": "tok_abcdef123456"})
        ov2 = self.svc.overview()
        self.assertTrue(ov2["secrets"]["pushplus_set"])
        self.assertEqual(ov2["secrets"]["pushplus_mask"], "****3456")
        self.assertNotIn("tok_abcdef123456", json.dumps(ov2, ensure_ascii=False))

    def test_save_config_secrets_separated_and_blank_keeps_old(self):
        c = json.loads(self.svc.config_path.read_text(encoding="utf-8"))
        self.svc.save_config(c, secrets={"pushplus_token": "secret-token-1"})
        txt = self.svc.config_path.read_text(encoding="utf-8")
        self.assertNotIn("secret-token-1", txt)
        sec = json.loads(self.svc.secrets_path.read_text(encoding="utf-8"))
        self.assertEqual(sec["pushplus_token"], "secret-token-1")

        # 再次保存时密码框留空 -> 保留旧 token，并生成 config.json.bak
        res = self.svc.save_config(c, secrets={"pushplus_token": ""})
        self.assertTrue(res["ok"])
        self.assertTrue((self.base / "config.json.bak").exists())
        sec2 = json.loads(self.svc.secrets_path.read_text(encoding="utf-8"))
        self.assertEqual(sec2["pushplus_token"], "secret-token-1")

        self.svc.save_config(c, secrets={"clear_pushplus": True})
        sec3 = json.loads(self.svc.secrets_path.read_text(encoding="utf-8"))
        self.assertNotIn("pushplus_token", sec3)

    def test_config_errors_carry_fields_and_leave_disk_unchanged(self):
        before = self.svc.config_path.read_text(encoding="utf-8")
        ov = self.svc.overview()
        bad = json.loads(json.dumps(ov["config"]))
        bad["monitor_window"]["begin"] = "2019-01-01"
        bad["monitor_window"]["end"] = "2019-01-05"  # 整个窗口都在过去 -> end 报错
        with self.assertRaises(config_tool.ConfigError) as cm:
            self.svc.save_config(bad)
        self.assertIn("end", cm.exception.fields)
        self.assertEqual(self.svc.config_path.read_text(encoding="utf-8"), before)

        bad_fmt = json.loads(json.dumps(ov["config"]))
        bad_fmt["monitor_window"]["end"] = "不是日期"
        with self.assertRaises(config_tool.ConfigError) as cm_fmt:
            self.svc.save_config(bad_fmt)
        self.assertIn("end", cm_fmt.exception.fields)

        bad2 = json.loads(json.dumps(ov["config"]))
        bad2["routes"][1]["from"] = "火星基地"
        with self.assertRaises(config_tool.ConfigError) as cm2:
            self.svc.save_config(bad2)
        self.assertIn("from_1", cm2.exception.fields)
        self.assertIsInstance(cm2.exception, ValueError)
        self.assertEqual(self.svc.config_path.read_text(encoding="utf-8"), before)

        bad3 = json.loads(json.dumps(ov["config"]))
        bad3["routes"][0]["to"] = bad3["routes"][0]["from"]
        with self.assertRaises(config_tool.ConfigError) as cm3:
            self.svc.save_config(bad3)
        self.assertIn("to_0", cm3.exception.fields)

    def test_preview_ops_are_pure(self):
        before = self.svc.config_path.read_bytes()
        cfg = self.svc.overview()["config"]
        # 固定测试航线，避免用户在生产 config.json 改了航线后测试前提失效
        cfg["routes"] = [
            {"label": "杭州→玉林", "from": "HGH", "to": "YLX", "sources": ["tongcheng"], "surcharge": 200},
            {"label": "玉林→杭州", "from": "YLX", "to": "HGH", "sources": ["tongcheng"], "surcharge": 200},
            {"label": "杭州→南宁", "from": "HGH", "to": "NNG", "sources": ["tongcheng"], "surcharge": 200},
        ]
        r1 = self.svc.preview_op(cfg, "bulk_origin", origin="玉林")
        # 杭州→玉林 变成 玉林→玉林 自动停用
        self.assertTrue(any("停用" in n or "已把航线出发地" in n for n in r1["notes"]))
        self.assertTrue(any(n.get("enabled") is False for n in r1["config"]["routes"]))

        # 默认配置已含杭州→深圳与深圳→杭州双向：对第 0 条加返程会去重不重复加
        r2 = self.svc.preview_op(cfg, "invert_add", index=0)
        self.assertEqual(len(r2["config"]["routes"]), len(cfg["routes"]))
        self.assertTrue(any("已存在" in n for n in r2["notes"]))
        # 草稿里删掉反向航线后再加返程 -> 正确补出反向航线
        cfg_no_rev = json.loads(json.dumps(cfg))
        cfg_no_rev["routes"] = [r for r in cfg_no_rev["routes"]
                                if f"{r['from']}-{r['to']}" != f"{cfg['routes'][0]['to']}-{cfg['routes'][0]['from']}"]
        r2b = self.svc.preview_op(cfg_no_rev, "invert_add", index=0)
        self.assertEqual(len(r2b["config"]["routes"]), len(cfg_no_rev["routes"]) + 1)
        self.assertEqual(r2b["config"]["routes"][-1]["from"], cfg["routes"][0]["to"])

        r3 = self.svc.preview_op(cfg, "shift", days=3)
        self.assertNotEqual(r3["config"]["monitor_window"], cfg["monitor_window"])
        self.assertEqual(self.svc.config_path.read_bytes(), before)

    def test_fetch_subprocess_secret_env_and_inline_board(self):
        ov = self.svc.overview()
        self.svc.save_config(ov["config"], secrets={"pushplus_token": "env-inject-token-99"})
        self.svc.start_fetch()
        st = self._wait_fetch_done()
        self.assertTrue(st["ok"], st)
        self.assertEqual((self.base / "docs" / "secret_seen.txt").read_text(encoding="utf-8"), "env-inject-token-99")
        local_html = (self.base / "docs" / "local.html").read_text(encoding="utf-8")
        self.assertIn("__INLINE_DATA__", local_html)
        logs = self.svc.logs(0)["entries"]
        self.assertTrue(any("本次新增历史" in x["text"] for x in logs))

    def test_fetch_mutex_and_cancel(self):
        ov = self.svc.overview()
        cfg = json.loads(json.dumps(ov["config"]))
        cfg["brand_name"] = "SLOW"
        self.svc.save_config(cfg)
        self.svc.start_fetch()
        time.sleep(0.3)
        with self.assertRaises(RuntimeError):
            self.svc.start_fetch()  # 互斥锁拒绝重入
        res = self.svc.cancel_fetch()
        self.assertTrue(res["cancelled"])
        st = self._wait_fetch_done()
        self.assertTrue(st["cancelled"])
        self.assertFalse(st["ok"])

    def test_test_push_checks_return_code(self):
        ov = self.svc.overview()
        self.svc.save_config(ov["config"], secrets={"pushplus_token": "t1"})
        orig = notify.push_pushplus
        self.addCleanup(setattr, notify, "push_pushplus", orig)
        notify.push_pushplus = lambda token, title, text: '{"code": 200, "msg": "ok"}'
        self.assertTrue(self.svc.test_push()["ok"])
        notify.push_pushplus = lambda token, title, text: '{"code": 400, "msg": "token无效"}'
        with self.assertRaises(RuntimeError) as cm:
            self.svc.test_push()
        self.assertIn("token无效", str(cm.exception))

    def test_git_remote_safety_and_local_settings(self):
        with self.assertRaises(config_tool.ConfigError):
            FlightService.validate_remote_url("https://github.com/icecode03/flight-watch.git")
        with self.assertRaises(config_tool.ConfigError):
            FlightService.validate_remote_url("not-a-url")
        self.assertEqual(FlightService.validate_remote_url("https://github.com/me/fw"),
                         "https://github.com/me/fw")

        before_cfg = self.svc.config_path.read_bytes()
        with self.assertRaises(config_tool.ConfigError):
            self.svc.save_local_settings({"auto_interval_min": 1})
        out = self.svc.save_local_settings({"auto_enabled": True, "auto_interval_min": 20})
        self.assertTrue(out["local"]["auto_enabled"])
        self.assertEqual(out["local"]["auto_interval_min"], 20)
        self.assertEqual(self.svc.config_path.read_bytes(), before_cfg)


class HttpServerCase(unittest.TestCase):
    def setUp(self):
        self.td_obj = tempfile.TemporaryDirectory()
        self.addCleanup(self.td_obj.cleanup)
        self.base = Path(self.td_obj.name)
        (self.base / "docs").mkdir()
        (self.base / "web").mkdir()
        cfg = json.loads((BASE_DIR / "config.json").read_text(encoding="utf-8"))
        (self.base / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        (self.base / "docs" / "index.html").write_text("<html><body>BOARD OK</body></html>", encoding="utf-8")
        (self.base / "docs" / "data.json").write_text('{"routes":[]}', encoding="utf-8")
        (self.base / "web" / "console.html").write_text("<!doctype html><title>控制台测试页</title>", encoding="utf-8")
        (self.base / "web_fetch.py").write_text(FAKE_FETCH_SRC, encoding="utf-8")
        self.svc = FlightService(self.base, enable_auto=False)
        self.server = make_server(self.svc, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.th = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.svc.close()

    def test_static_board_and_api_state(self):
        st, hs, body = raw_http(self.port, "GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("控制台测试页", body.decode("utf-8"))

        st, hs, body = raw_http(self.port, "GET", "/board/")
        self.assertEqual(st, 200)
        self.assertIn("BOARD OK", body.decode("utf-8"))
        st, _, body = raw_http(self.port, "GET", "/board/data.json")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), {"routes": []})

        st, _, body = raw_http(self.port, "GET", "/api/state")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["ok"])

    def test_post_guards_and_field_error_payload(self):
        # 跨源拒绝
        st, _, _ = raw_http(self.port, "POST", "/api/fetch", {},
                            headers={"Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        # 非 JSON Content-Type 拒绝
        st, _, _ = raw_http(self.port, "POST", "/api/fetch", b"{}", headers={"Content-Type": "text/plain"})
        self.assertEqual(st, 415)
        # 非法配置返回 400 + fields 字段
        bad_cfg = self.svc.overview()["config"]
        bad_cfg["monitor_window"]["begin"] = "2019-01-01"
        bad_cfg["monitor_window"]["end"] = "2019-01-05"
        st, _, body = raw_http(self.port, "POST", "/api/config", {"config": bad_cfg})
        self.assertEqual(st, 400)
        self.assertIn("end", json.loads(body)["fields"])
        # 路径穿越拒绝
        st, _, body = raw_http(self.port, "GET", "/board/../config.json")
        self.assertIn(st, (400, 404))
        self.assertNotIn("routes", json.loads(body) if st == 200 else {})


if __name__ == "__main__":
    unittest.main()
