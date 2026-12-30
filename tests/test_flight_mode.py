"""默认行程类型（是否只看直飞）配置校验与持久化测试。"""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flight_core import config as config_tool


def _base_cfg():
    return {
        "monitor_window": {"begin": "2027-02-02", "end": "2027-02-04"},
        "query": {"begin_date": "2027-02-02", "end_date": "2027-02-04"},
        "rules": {"below_price": 1000},
        "routes": [{"label": "珠海→北京", "from": "ZUH", "to": "PEK", "enabled": True, "sources": ["tongcheng"]}],
    }


class FlightModeConfigTests(unittest.TestCase):
    def test_default_is_direct(self):
        c, _ = config_tool.normalize_config(_base_cfg())
        self.assertEqual(c["rules"]["flight_mode"], "direct")

    def test_explicit_all_preserved_in_clean_for_save(self):
        cfg = _base_cfg()
        cfg["rules"]["flight_mode"] = "all"
        c, _ = config_tool.normalize_config(cfg)
        saved = config_tool.clean_for_save(c)
        self.assertEqual(saved["rules"]["flight_mode"], "all")
        # 模拟往返一次仍不丢
        c2, _ = config_tool.normalize_config(copy.deepcopy(saved))
        self.assertEqual(c2["rules"]["flight_mode"], "all")

    def test_invalid_mode_rejected(self):
        cfg = _base_cfg()
        cfg["rules"]["flight_mode"] = "transit_only"
        with self.assertRaises(config_tool.ConfigError):
            config_tool.normalize_config(cfg)

    def test_pages_and_local_console_have_flight_mode_selector(self):
        pages = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
        console = (ROOT / "web" / "console.html").read_text(encoding="utf-8")
        self.assertIn("data-flight-mode", pages)
        self.assertIn("flightChoice", pages)
        self.assertNotIn("r.route.single_flight));", pages)  # 旧直飞筛选 bug 已修
        self.assertIn('data-rkey="flight_mode"', console)


if __name__ == "__main__":
    unittest.main()
