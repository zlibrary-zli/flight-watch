"""裸票价长期波动序列与接口测试（不联网、纯沙箱）。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flight_core.rules import build_bare_series
from flight_core.service import FlightService


class BuildBareSeriesTests(unittest.TestCase):
    def test_no_count_cap_and_bare_price_min(self):
        hist = []
        # 构造 25 个不同抓取时刻，远超旧的 7/20 次限制；同刻两条记录取最低裸票价而非含税价
        for i in range(25):
            ts = f"2026-12-{(i % 28) + 1:02d}T08:{i:02d}:00"
            hist.append({"route": "ZUH-PEK", "date": "2027-02-03", "ts": ts, "price": 900 + i, "direct": True})
            hist.append({"route": "ZUH-PEK", "date": "2027-02-03", "ts": ts, "price": 880 + i, "direct": True})
        # 混入中转、0 价、窗口外日期
        hist.append({"route": "ZUH-PEK", "date": "2027-02-03", "ts": "2026-12-29T09:00:00", "price": 100, "direct": False})
        hist.append({"route": "ZUH-PEK", "date": "2027-02-03", "ts": "2026-12-29T09:01:00", "price": 0, "direct": True})
        hist.append({"route": "ZUH-PEK", "date": "2026-05-01", "ts": "2026-12-29T09:02:00", "price": 50, "direct": True})
        out = build_bare_series(hist, {"begin": "2027-02-02", "end": "2027-02-04"})
        pts = out["ZUH-PEK"]
        self.assertEqual(len(pts), 25)
        # 时间升序，同刻取最低裸票价
        times = [t for t, _ in pts]
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(880 <= p < 905 for _, p in pts))

    def test_empty_input(self):
        self.assertEqual(build_bare_series([], {"begin": "2027-02-02", "end": "2027-02-04"}), {})


class BareFetchChartSeriesTests(unittest.TestCase):
    def test_service_returns_long_bare_series_and_range_filter(self):
        from datetime import datetime, timedelta
        with tempfile.TemporaryDirectory() as td:
            docs = Path(td) / "docs"
            docs.mkdir()
            (docs / "data.json").write_text(json.dumps({
                "window": {"begin": "2027-02-02", "end": "2027-02-04"},
                "routes": [{"key": "ZUH-PEK", "short": "北京", "surcharge": 200, "days": []}],
            }), encoding="utf-8")
            base_dt = datetime(2026, 11, 20, 8, 0)
            rows = []
            for i in range(40):
                for hh_off in (0, 12):
                    ts_full = base_dt + timedelta(days=i, hours=hh_off)
                    ts_iso = ts_full.strftime("%Y-%m-%dT%H:%M:%S")
                    p = 700 + (i % 5) * 20
                    rows.append({"route": "ZUH-PEK", "date": "2027-02-03", "ts": ts_iso, "price": p, "direct": True})
                    rows.append({"route": "ZUH-PEK", "date": "2027-02-03", "ts": ts_iso, "price": 300, "direct": False})
            (docs / "history.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            svc = FlightService(base_dir=td, enable_auto=False)
            d_all = svc.chart_series(mode="bare_fetch", range_days=0)
            self.assertTrue(d_all["available"])
            self.assertEqual(len(d_all["dates"]), 80)
            vals = d_all["series"][0]["points"]
            self.assertTrue(all(700 <= v <= 780 for v in vals if v is not None), vals)
            self.assertNotIn(900, vals)  # 不含 +200 机建燃油

            d_7 = svc.chart_series(mode="bare_fetch", range_days=7)
            self.assertTrue(d_7["available"])
            self.assertLessEqual(len(d_7["dates"]), 16)
            self.assertGreaterEqual(len(d_7["dates"]), 10)


if __name__ == "__main__":
    unittest.main()
