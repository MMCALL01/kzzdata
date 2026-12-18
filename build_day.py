#!/usr/bin/env python3
"""把每日可转债 CSV 转成网站用的 JSON，并更新日期目录。

用法:
    python3 build_day.py 2026-12-11 daily.csv

CSV 需包含列（与现有报告一致）:
    代码,名称,状态,开盘,最高,最低,收盘,成交量,成交额,振幅%,涨跌幅%,一年涨跌幅%
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"

COLMAP = {
    "代码": "code", "名称": "name", "状态": "status",
    "开盘": "open", "最高": "high", "最低": "low", "收盘": "close",
    "昨收": "pre_close",
    "成交量": "volume", "成交额": "amount",
    "振幅%": "amplitude", "涨跌幅%": "change", "一年涨跌幅%": "year_change",
}
NUMERIC = {"open", "high", "low", "close", "pre_close", "volume", "amount",
           "amplitude", "change", "year_change"}


def num(v):
    try:
        return float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None


def build_day(date: str, csv_path: str, data_dir: Path = DATA) -> dict:
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        rows = []
        for raw in csv.DictReader(f):
            row = {}
            for cn, en in COLMAP.items():
                v = raw.get(cn)
                row[en] = num(v) if en in NUMERIC else (v or "").strip()
            rows.append(row)

    tradable = [r for r in rows if r["status"] == "可交易"]
    def top(key, reverse=True):
        eligible = [row for row in tradable if row[key] is not None]
        return sorted(eligible, key=lambda row: row[key], reverse=reverse)[:10]

    day = {
        "date": date,
        "metrics": {
            "tradable": len(tradable),
            "suspended": len(rows) - len(tradable),
            "total_amount": sum(r["amount"] or 0 for r in tradable),
        },
        "table_titles": {
            "amount_top10": "成交额前10",
            "amplitude_top10": "日内振幅前10",
            "gain_top10": "当日涨幅前10",
            "loss_top10": "当日跌幅前10",
            "year_loss_top10": "一年跌幅前10",
        },
        "tables": {
            "amount_top10": top("amount"),
            "amplitude_top10": top("amplitude"),
            "gain_top10": top("change"),
            "loss_top10": top("change", reverse=False),
            "year_loss_top10": top("year_change", reverse=False),
        },
        "notes": "口径：仅统计状态为可交易的可转债；一年涨跌幅为相对约一年前首个可用收盘价的涨跌。",
    }

    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / f"{date}.json").write_text(
        json.dumps(day, ensure_ascii=False, indent=1), encoding="utf-8")

    index_path = data_dir / "index.json"
    dates = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    if date not in dates:
        dates.append(date)
    index_path.write_text(json.dumps(sorted(dates), ensure_ascii=False), encoding="utf-8")
    print(f"已生成 data/{date}.json，目录共 {len(dates)} 天")
    return day


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    build_day(sys.argv[1], sys.argv[2])
