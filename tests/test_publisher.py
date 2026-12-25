#!/usr/bin/env python3
"""发布系统单元测试：覆盖 publisher.py、build_day.py、import_html.py。"""
from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import build_day
import import_html
import publisher


SAMPLE_CSV = """\
代码,名称,状态,开盘,最高,最低,收盘,昨收,成交量,成交额,振幅%,涨跌幅%,一年涨跌幅%
SHSE.111012,福新转债,可交易,785.0,875.0,767.0,822.177,775.272,17716270,14637582534.006,13.9305946816,6.05013466,118.760676
SZSE.123273,三江转债,可交易,293.0,311.754,283.0,298.231,293.5,10061228,3026716763.257,9.79693356,1.611925,-12.543219
SHSE.118027,宏图转债,可交易,44.0,44.2,37.298,38.495,44.175,25727010,1011760741.0,15.62422184,-12.857951,-63.733572
SZSE.127001,停牌转债,停牌,,,,,,,,,,,
"""


def _make_html_table(title: str, rows: list[tuple[str, str, str, str, str, str, str]]) -> str:
    trs = [
        "<tr><th>代码</th><th>名称</th><th>收盘</th><th>成交额</th><th>振幅%</th><th>涨跌幅%</th><th>一年涨跌幅%</th></tr>"
    ]
    for r in rows:
        trs.append("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
    return f"<h2>{title}</h2><table>{''.join(trs)}</table>"


SAMPLE_HTML_REORDERED = (
    """<!DOCTYPE html><html><body>
    <h1>可转债收盘复盘 2026-12-25</h1>
    <p>分析日期：2026-12-25，可交易数量：300，停牌/无行情数量：9，总成交额：67,937,843,398.24</p>
    """
    + _make_html_table("当日跌幅前10", [("SZSE.123001", "跌一转债", "98.5", "1000000", "5.2%", "-8.1%", "-20.5%")])
    + _make_html_table("当日涨幅前10", [("SHSE.111001", "涨一转债", "150.2", "2000000", "10.3%", "9.5%", "30.1%")])
    + _make_html_table("一年跌幅前10", [("SZSE.123002", "年跌转债", "80.0", "500000", "2.1%", "-1.0%", "-45.2%")])
    + _make_html_table("日内振幅前10", [("SHSE.111002", "振幅转债", "200.0", "3000000", "18.6%", "4.2%", "12.0%")])
    + _make_html_table("成交额前10", [("SHSE.111003", "成交转债", "300.0", "9000000000.129", "8.0%", "2.0%", "50.0%")])
    + "</body></html>"
)


class PublisherTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.data_dir.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_build_day_normalizes_and_is_idempotent(self) -> None:
        csv_path = Path(self.tmp.name) / "daily.csv"
        csv_path.write_text(SAMPLE_CSV, encoding="utf-8")

        day1 = build_day.build_day("2026-12-25", csv_path, data_dir=self.data_dir)
        self.assertEqual(day1["metrics"]["tradable"], 3)
        self.assertEqual(day1["metrics"]["suspended"], 1)
        self.assertIsInstance(day1["metrics"]["tradable"], int)
        # 金额按 2 位小数舍入，消除浮点尾噪
        self.assertEqual(day1["tables"]["amount_top10"][0]["amount"], 14637582534.01)
        self.assertEqual(day1["tables"]["amount_top10"][1]["amount"], 3026716763.26)
        self.assertEqual(list(day1["tables"].keys()), publisher.TABLE_KEYS)

        # 校验派生索引一致
        self.assertEqual(publisher.validate_repository(self.data_dir), [])
        summary = json.loads((self.data_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(len(summary["days"]), 1)
        self.assertEqual(summary["days"][0]["date"], "2026-12-25")
        self.assertEqual(summary["days"][0]["tradable"], 3)

        # 二次发布相同数据时幂等保留原 updated_at
        first_updated = day1["meta"]["updated_at"]
        _, changed = publisher.publish_day(
            day1,
            data_dir=self.data_dir,
            source="csv",
            updated_at="2099-01-01T00:00:00+08:00",
        )
        self.assertFalse(changed)
        reloaded = json.loads((self.data_dir / "2026-12-25.json").read_text(encoding="utf-8"))
        self.assertEqual(reloaded["meta"]["updated_at"], first_updated)

    def test_build_day_rejects_bad_date_and_missing_columns(self) -> None:
        csv_path = Path(self.tmp.name) / "daily.csv"
        csv_path.write_text(SAMPLE_CSV, encoding="utf-8")

        with self.assertRaises(publisher.ValidationError):
            build_day.build_day("2026-02-30", csv_path, data_dir=self.data_dir)

        bad_csv = Path(self.tmp.name) / "bad.csv"
        bad_csv.write_text("代码,名称\n111012,福新转债\n", encoding="utf-8")
        with self.assertRaises(publisher.ValidationError):
            build_day.build_day("2026-12-25", bad_csv, data_dir=self.data_dir)

    def test_import_html_matches_tables_by_heading_and_handles_parent_dir_date(self) -> None:
        # 父目录名包含误导日期 2020-01-01，正文分析日期为 2026-12-25
        nested = Path(self.tmp.name) / "2020-01-01_backup"
        nested.mkdir()
        html_file = nested / "report.htm"
        html_file.write_text(SAMPLE_HTML_REORDERED, encoding="utf-8")

        collected = import_html.collect([str(nested)])
        self.assertEqual(len(collected), 1)
        name, content = collected[0]

        detected = import_html.detect_date(content, name)
        self.assertEqual(detected, "2026-12-25")

        ok = import_html.import_one(name, content, data_dir=self.data_dir)
        self.assertTrue(ok)
        self.assertEqual(publisher.validate_repository(self.data_dir), [])

        saved = json.loads((self.data_dir / "2026-12-25.json").read_text(encoding="utf-8"))
        self.assertIsInstance(saved["metrics"]["tradable"], int)
        self.assertEqual(saved["metrics"]["tradable"], 300)
        # 即使 HTML 中表格顺序完全打乱，也应精准映射到对应榜单
        self.assertEqual(saved["tables"]["amount_top10"][0]["name"], "成交转债")
        self.assertEqual(saved["tables"]["amplitude_top10"][0]["name"], "振幅转债")
        self.assertEqual(saved["tables"]["gain_top10"][0]["name"], "涨一转债")
        self.assertEqual(saved["tables"]["loss_top10"][0]["name"], "跌一转债")
        self.assertEqual(saved["tables"]["year_loss_top10"][0]["name"], "年跌转债")
        self.assertEqual(saved["tables"]["amount_top10"][0]["amount"], 9000000000.13)

    def test_import_html_zip_and_incomplete_table_rejection(self) -> None:
        zip_path = Path(self.tmp.name) / "batch.zip"
        with zipfile.ZipFile(zip_path, "w") as z:
            z.writestr("2026-12-25.html", SAMPLE_HTML_REORDERED)
            z.writestr("2026-12-26.html", "<html><body>分析日期 2026-12-26 可交易数量 100</body></html>")

        ok = import_html.main([str(zip_path)], data_dir=self.data_dir)
        self.assertEqual(ok, 1)
        self.assertTrue((self.data_dir / "2026-12-25.json").exists())
        self.assertFalse((self.data_dir / "2026-12-26.json").exists())
        self.assertEqual(publisher.validate_repository(self.data_dir), [])

    def test_validate_detects_stale_index_and_rebuild_fixes_it(self) -> None:
        csv_path = Path(self.tmp.name) / "daily.csv"
        csv_path.write_text(SAMPLE_CSV, encoding="utf-8")
        build_day.build_day("2026-12-25", csv_path, data_dir=self.data_dir)
        build_day.build_day("2026-12-26", csv_path, data_dir=self.data_dir)

        # 模拟手动删除一天数据但未更新 index.json / summary.json
        (self.data_dir / "2026-12-26.json").unlink()
        errs = publisher.validate_repository(self.data_dir)
        self.assertTrue(any("index.json" in e for e in errs))
        self.assertTrue(any("summary.json" in e for e in errs))

        # 重建后恢复完全一致
        publisher.rebuild_indexes(self.data_dir)
        self.assertEqual(publisher.validate_repository(self.data_dir), [])

    def test_enriched_metrics_extra_tables_all_bonds_and_streaks(self) -> None:
        enriched_csv = """\
代码,名称,状态,开盘,最高,最低,收盘,昨收,成交量,成交额,振幅%,涨跌幅%,一年涨跌幅%,正股代码,正股名称,正股收盘,正股涨跌幅%,转股价,转股价值,转股溢价率%,双低值
SHSE.111012,福新转债,可交易,785.0,875.0,767.0,822.177,775.272,17716270,14637582534.006,13.9306,6.0501,118.7607,SHSE.605488,福莱新材,52.6,10.0,11.11,473.4473,73.6576,895.8346
SZSE.123273,三江转债,可交易,105.0,108.0,104.0,106.5,105.0,10061228,3026716763.257,3.8095,1.4286,-12.5432,SZSE.301059,金三江,14.5,2.5,14.43,100.4851,5.9859,112.4859
SHSE.118027,宏图转债,可交易,96.0,98.0,94.0,95.5,97.0,25727010,1011760741.0,4.1237,-1.5464,-63.7336,SHSE.688066,航天宏图,20.0,-3.0,22.0,90.9091,5.05,100.55
SZSE.127001,停牌转债,停牌,,,,,,,,,,,,,,,,,,
"""
        csv_path = Path(self.tmp.name) / "enriched.csv"
        csv_path.write_text(enriched_csv, encoding="utf-8")
        d1 = build_day.build_day("2026-12-24", csv_path, data_dir=self.data_dir)
        d2 = build_day.build_day("2026-12-25", csv_path, data_dir=self.data_dir)

        self.assertEqual(d1["metrics"]["up_count"], 2)
        self.assertEqual(d1["metrics"]["down_count"], 1)
        self.assertEqual(d1["metrics"]["median_price"], 106.5)
        self.assertEqual(d1["metrics"]["median_double_low"], 112.49)
        self.assertEqual(len(d1["all_bonds"]), 3)
        self.assertIn("double_low_top10", d1["tables"])
        self.assertIn("low_premium_top10", d1["tables"])
        self.assertIn("low_price_top10", d1["tables"])
        self.assertEqual(d1["tables"]["double_low_top10"][0]["code"], "SHSE.118027")
        self.assertEqual(d1["tables"]["low_price_top10"][0]["code"], "SHSE.118027")

        summary = json.loads((self.data_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["days"][1]["streaks"]["amount_top10"]["SHSE.111012"], 2)
        self.assertEqual(summary["days"][1]["streaks"]["double_low_top10"]["SHSE.118027"], 2)
        self.assertEqual(publisher.validate_repository(self.data_dir), [])


if __name__ == "__main__":
    unittest.main()
