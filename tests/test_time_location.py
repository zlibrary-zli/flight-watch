# -*- coding: utf-8 -*-
import os
os.environ['FW_DISABLE_THROTTLE'] = '1'
"""针对复刻新增「时间修改」与「地点修改」的自动化测试（不联网）。"""
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

import watch  # noqa: E402
from flight_core import config as config_tool, airports  # noqa: E402

TODAY = date(2026, 12, 29)


def base_cfg():
    return {
        "monitor_window": {"begin": "2027-01-23", "end": "2027-01-31"},
        "query": {"end_date": "auto"},
        "rules": {"below_price": 1000, "drop_pct": 0.10, "drop_min": 30,
                  "rise_pct": 0.15, "rise_min": 50},
        "routes": [
            {"label": "杭州→玉林", "from": "HGH", "to": "YLX", "single_flight": True, "surcharge": 200},
            {"label": "杭州→南宁", "from": "HGH", "to": "NNG", "surcharge": 200, "connect_cost": 100},
        ],
    }


class PlaceResolve(unittest.TestCase):
    def test_city_name_and_code(self):
        self.assertEqual(airports.resolve_code("珠海"), "ZUH")
        self.assertEqual(airports.resolve_code("zuh"), "ZUH")
        self.assertEqual(airports.resolve_code("邯郸"), "HDG")
        self.assertEqual(airports.resolve_code("金湾"), "ZUH")
        self.assertEqual(airports.city_name("YLX"), "玉林")

    def test_multi_airport_city_defaults(self):
        self.assertEqual(airports.resolve_code("上海"), "SHA")
        self.assertEqual(airports.resolve_code("北京"), "PEK")

    def test_unknown_raises_with_message(self):
        with self.assertRaises(ValueError):
            airports.resolve_code("火星基地")


class WindowAndLocationEdit(unittest.TestCase):
    def test_end_date_auto_covers_window_end(self):
        c = base_cfg()
        c["query"]["end_date"] = "2027-01-25"  # 原版这里会漏抓 26~31 号
        nc, notes = config_tool.normalize_config(c, today=TODAY)
        self.assertEqual(nc["query"]["end_date"], "2027-01-31")
        self.assertTrue(any("抓取截止日期" in n for n in notes))

    def test_begin_end_swap_and_past_clamp(self):
        c = base_cfg()
        c["monitor_window"] = {"begin": "2027-02-05", "end": "2027-01-20"}
        nc, notes = config_tool.normalize_config(c, today=TODAY)
        self.assertEqual(nc["monitor_window"]["begin"], "2027-01-20")
        self.assertEqual(nc["monitor_window"]["end"], "2027-02-05")
        c2 = base_cfg()
        c2["monitor_window"] = {"begin": "2026-12-01", "end": "2027-01-05"}
        nc2, _ = config_tool.normalize_config(c2, today=TODAY)
        self.assertEqual(nc2["monitor_window"]["begin"], "2026-12-29")

    def test_build_route_label_and_chinese_input(self):
        r = config_tool.build_route("珠海", "杭州", base={"surcharge": 200, "label": "旧名字"})
        self.assertEqual(r["from"], "ZUH")
        self.assertEqual(r["to"], "HGH")
        self.assertEqual(r["label"], "珠海→杭州")
        with self.assertRaises(ValueError):
            config_tool.build_route("珠海", "ZUH")

    def test_shift_window(self):
        nc, _ = config_tool.shift_window(base_cfg(), 7, today=TODAY)
        self.assertEqual(nc["monitor_window"]["begin"], "2027-01-30")
        self.assertEqual(nc["monitor_window"]["end"], "2027-02-07")

    def test_replace_origins_and_dedup(self):
        cfg = base_cfg()
        # 加一条 珠海→玉林，批量把出发地改成珠海时它应该去重而不是报错
        cfg["routes"].append(config_tool.build_route("ZUH", "YLX"))
        nc, notes = config_tool.replace_origins(cfg, "珠海")
        for r in nc["routes"]:
            self.assertEqual(r["from"], "ZUH")
        keys = [(r["from"], r["to"]) for r in nc["routes"]]
        self.assertEqual(len(keys), len(set(keys)))

    def test_replace_origin_disables_same_dest(self):
        nc, _ = config_tool.replace_origins(base_cfg(), "玉林")  # 杭州→玉林会变成 玉林→玉林
        ylx = next(r for r in nc["routes"] if r["to"] == "YLX")
        self.assertFalse(ylx["enabled"])

    def test_env_overrides(self):
        env = {"FW_BEGIN_DATE": "2027-02-01", "FW_END_DATE": "2027-02-10", "FW_FROM": "邯郸"}
        nc, _ = config_tool.apply_env_overrides(base_cfg(), env=env, today=TODAY)
        self.assertEqual(nc["monitor_window"], {"begin": "2027-02-01", "end": "2027-02-10"})
        self.assertTrue(all(r["from"] == "HDG" for r in nc["routes"] if r["enabled"]))

    def test_env_pairs_override(self):
        nc, _ = config_tool.apply_env_overrides(base_cfg(), env={"FW_PAIRS": "ZUH-HGH, HDG-HGH"}, today=TODAY)
        keys = {(r["from"], r["to"]) for r in nc["routes"]}
        self.assertEqual(keys, {("ZUH", "HGH"), ("HDG", "HGH")})


class ConfigSaveAndBoard(unittest.TestCase):
    def test_save_and_load_roundtrip_chinese(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "config.json"
            c = base_cfg()
            c["routes"][0]["from"] = "珠海"  # 手写中文也支持
            watch.save_config(p, c)
            loaded = watch.load_config(p)
            self.assertEqual(loaded["routes"][0]["from"], "ZUH")
            c["monitor_window"]["end"] = "2027-02-05"
            watch.save_config(p, c)  # 第二次覆盖保存才生成 .bak
            self.assertTrue((Path(td) / "config.json.bak").exists())

    def test_render_inline_board(self):
        with tempfile.TemporaryDirectory() as td:
            docs = Path(td)
            html = (BASE_DIR / "docs" / "index.html").read_text(encoding="utf-8")
            (docs / "index.html").write_text(html, encoding="utf-8")
            data = {"window": {"begin": "2027-01-01", "end": "2027-01-05"}, "routes": [], "brand": "飞比"}
            (docs / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            out = watch.render_inline_board(docs_dir=docs)
            text = out.read_text(encoding="utf-8")
            self.assertIn("window.__INLINE_DATA__", text)
            self.assertIn("2027-01-01", text)

    def test_frontend_no_hangzhou_hardcode(self):
        html = (BASE_DIR / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("杭州出发返乡", html)
        self.assertNotIn("杭州出发 · 返乡", html)
        self.assertNotIn("icecode03.github.io", (BASE_DIR / "web_fetch.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
