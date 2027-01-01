# -*- coding: utf-8 -*-
"""系统计划任务参数/状态解析、跨进程文件锁、逐航班历史接口与安全推送护栏测试。"""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from flight_core import local_tasks  # noqa: E402
from flight_core.locks import FileLock, FetchLockBusy  # noqa: E402
from flight_core.server import make_server  # noqa: E402
from flight_core.service import FlightService  # noqa: E402


class LockAndScheduleTests(unittest.TestCase):
    def test_file_lock_excludes_second_holder(self):
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / ".fetch.lock"
            with FileLock(lp, blocking=False):
                with self.assertRaises(FetchLockBusy):
                    with FileLock(lp, blocking=False):
                        pass
            # 释放后可再次获取
            with FileLock(lp, blocking=False):
                pass

    def test_build_tr_command_and_interval_parser(self):
        tr, args = local_tasks.build_tr_command(
            30, base_dir=r"C:\测试 目录\flight-watch", pythonw=r"C:\Py 3.15\pythonw.exe")
        self.assertIn('"C:\\Py 3.15\\pythonw.exe"', tr)
        self.assertIn("scheduled_fetch.py", tr)
        self.assertEqual(args[args.index("/MO") + 1], "30")
        with self.assertRaises(ValueError):
            local_tasks.build_tr_command(45)
        self.assertEqual(local_tasks.parse_interval_minutes("PT30M"), 30)
        self.assertEqual(local_tasks.parse_interval_minutes("PT1H"), 60)
        self.assertEqual(local_tasks.parse_interval_minutes("PT1H30M"), 90)
        self.assertIsNone(local_tasks.parse_interval_minutes("P1D"))

    def test_pythonw_for_prefers_sibling_pythonw(self):
        if local_tasks.os.name != "nt":
            self.skipTest("pythonw 仅 Windows 需要")
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "python.exe"
            pyw = Path(td) / "pythonw.exe"
            exe.write_bytes(b"")
            pyw.write_bytes(b"")
            self.assertEqual(local_tasks.pythonw_for(str(exe)), str(pyw))

    def test_git_push_bat_has_guard_and_complete_add_list(self):
        raw = (BASE_DIR / "push_to_github.bat").read_bytes()
        txt = raw.decode("gbk")
        self.assertIn("github.com", txt)
        self.assertIn("拒绝执行", txt)
        self.assertIn("scheduled_fetch.py", txt)
        self.assertIn("push_to_github.bat", txt)
        self.assertNotIn(".local_secrets.json", txt.split("git add", 1)[1].splitlines()[0])


class FlightHistoryServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / "docs").mkdir()
        cfg = {
            "brand_name": "测试",
            "monitor_window": {"begin": "2027-02-01", "end": "2027-02-05"},
            "query": {"end_date": "2027-02-05"},
            "rules": {"below_price": 1000},
            "routes": [{"from": "ZUH", "to": "PEK", "label": "珠海→北京", "surcharge": 200,
                        "connect_cost": 0, "sources": ["tongcheng", "ctrip"]}],
        }
        (self.base / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        data = {
            "window": {"begin": "2027-02-01", "end": "2027-02-05"},
            "routes": [{
                "key": "ZUH-PEK", "label": "珠海→北京", "from": "ZUH", "to": "PEK",
                "surcharge": 200, "connect_cost": 0,
                "days": [{"date": "2027-02-03", "week": "周三", "offers": [
                    {"source": "tongcheng", "name": "同程", "price": 800, "total": 1000,
                     "flightno": "CZ1234", "dep": "08:10", "arr": "11:20", "discount": "4.5",
                     "transit": False}
                ]}],
            }],
        }
        (self.base / "docs" / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        rows = [
            {"ts": "2027-01-10T10:00:00", "route": "ZUH-PEK", "source": "tongcheng",
             "date": "2027-02-03", "price": 900, "direct": True, "flightno": "CZ1234",
             "dep": "08:10", "arr": "11:20", "discount": "5.0", "surcharge": 200, "connect_cost": 0},
            {"ts": "2027-01-10T10:00:00", "route": "ZUH-PEK", "source": "ctrip",
             "date": "2027-02-03", "price": 880, "direct": True, "surcharge": 200, "connect_cost": 0},
            {"ts": "2027-01-10T10:30:00", "route": "ZUH-PEK", "source": "tongcheng",
             "date": "2027-02-03", "price": 800, "direct": True, "flightno": "CZ1234",
             "dep": "08:10", "arr": "11:20", "discount": "4.5", "surcharge": 200, "connect_cost": 0},
            # 中转记录不应进入直飞历史明细
            {"ts": "2027-01-10T10:30:00", "route": "ZUH-PEK", "source": "ctrip",
             "date": "2027-02-03", "price": 500, "direct": False},
        ]
        (self.base / "docs" / "history.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        self.svc = FlightService(self.base, enable_auto=False)
        self.addCleanup(self.svc.close)

    def test_flight_history_grouping_and_series(self):
        out = self.svc.flight_history("ZUH-PEK", "2027-02-03")
        self.assertTrue(out["available"])
        self.assertEqual(out["selected_date"], "2027-02-03")
        self.assertEqual(len(out["offers"]), 1)
        self.assertEqual(len(out["flights"]), 1)
        f = out["flights"][0]
        self.assertEqual(f["flightno"], "CZ1234")
        self.assertEqual(f["count"], 2)
        self.assertEqual(f["min_price"], 800)
        self.assertEqual(f["min_total"], 1000)
        self.assertEqual(out["series_data"]["available"], True)
        self.assertEqual(len(out["series_data"]["series"]), 2)
        # ctrip 中转价 500 被过滤，最低含税总价应为 1080
        ctrip_s = [s for s in out["series_data"]["series"] if s["key"] == "ctrip"][0]
        self.assertEqual(min(v for v in ctrip_s["points"] if v is not None), 1080)
        with self.assertRaises(ValueError):
            self.svc.flight_history("BAD!!")

    def test_http_endpoints(self):
        srv = make_server(self.svc, "127.0.0.1", 0)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_port}"
        with urllib.request.urlopen(base + "/api/flight-history?route=ZUH-PEK&date=2027-02-03", timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertTrue(json.loads(r.read().decode())["available"])
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(base + "/api/flight-history?route=BAD!!", timeout=5)
        self.assertEqual(cm.exception.code, 400)
        # schedule GET 不抛异常（非 Windows 或查询环境均返回 JSON）
        with urllib.request.urlopen(base + "/api/schedule", timeout=15) as r:
            self.assertEqual(r.status, 200)
            self.assertIsInstance(json.loads(r.read().decode()), dict)
        # 非法 action 返回 400
        req = urllib.request.Request(
            base + "/api/schedule",
            data=json.dumps({"action": "hack"}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as cm2:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(cm2.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
