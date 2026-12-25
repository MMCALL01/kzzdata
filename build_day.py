#!/usr/bin/env python3
"""把每日可转债 CSV 转成网站用的 JSON，并重建派生目录与汇总索引。

用法:
    python3 build_day.py 2026-12-11 daily.csv

CSV 需包含列（与现有报告一致）:
    代码,名称,状态,开盘,最高,最低,收盘,成交量,成交额,振幅%,涨跌幅%,一年涨跌幅%
"""
from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

from publisher import (
    COLMAP,
    DATA,
    DEFAULT_NOTES,
    NUMERIC,
    ROOT,
    TABLE_TITLES,
    ValidationError,
    parse_num as num,
    publish_day,
    validate_date,
)

REQUIRED_CSV_COLUMNS = ("代码", "名称", "状态", "收盘", "成交额", "振幅%", "涨跌幅%")

PRICE_BUCKET_BOUNDS = (
    ("<100", lambda p: p < 100),
    ("100-110", lambda p: 100 <= p < 110),
    ("110-120", lambda p: 110 <= p < 120),
    ("120-130", lambda p: 120 <= p < 130),
    ("130-150", lambda p: 130 <= p < 150),
    (">150", lambda p: p >= 150),
)


def build_day(date: str, csv_path: str | Path, data_dir: Path = DATA) -> dict:
    date = validate_date(date)
    csv_file = Path(csv_path)
    if not csv_file.is_file():
        raise FileNotFoundError(f"找不到 CSV 文件：{csv_file}")

    with csv_file.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = set(reader.fieldnames or [])
        missing_cols = [c for c in REQUIRED_CSV_COLUMNS if c not in fieldnames]
        if missing_cols:
            raise ValidationError(f"CSV 缺少必要列：{', '.join(missing_cols)}")

        rows = []
        seen_codes = set()
        for raw in reader:
            code = (raw.get("代码") or "").strip()
            name = (raw.get("名称") or "").strip()
            if not code and not name:
                # 忽略纯空行
                continue
            if code in seen_codes:
                raise ValidationError(f"CSV 存在重复转债代码：{code}")
            seen_codes.add(code)

            row = {}
            for cn, en in COLMAP.items():
                if cn not in fieldnames:
                    continue
                v = raw.get(cn)
                row[en] = num(v) if en in NUMERIC else (v or "").strip()
            rows.append(row)

    tradable = [r for r in rows if r.get("status") == "可交易"]
    if not tradable:
        raise ValidationError(f"{date} 没有状态为「可交易」的有效记录，拒绝发布")

    def top(key: str, reverse: bool = True, positive_only: bool = False) -> list[dict]:
        eligible = [
            row for row in tradable
            if row.get(key) is not None and (not positive_only or row[key] > 0)
        ]
        return sorted(
            eligible,
            key=lambda row: (row[key], row.get("code", "")),
            reverse=reverse,
        )[:10]

    closes = [r["close"] for r in tradable if r.get("close") is not None and r["close"] > 0]
    changes = [r["change"] for r in tradable if r.get("change") is not None]
    premiums = [r["premium"] for r in tradable if r.get("premium") is not None]
    double_lows = [r["double_low"] for r in tradable if r.get("double_low") is not None]

    metrics = {
        "tradable": len(tradable),
        "suspended": len(rows) - len(tradable),
        "total_amount": sum(r.get("amount") or 0 for r in tradable),
        "up_count": sum(1 for c in changes if c > 0),
        "flat_count": sum(1 for c in changes if c == 0),
        "down_count": sum(1 for c in changes if c < 0),
    }
    if closes:
        metrics["median_price"] = statistics.median(closes)
        metrics["avg_price"] = sum(closes) / len(closes)
        metrics["price_buckets"] = [
            {"label": label, "count": sum(1 for p in closes if pred(p))}
            for label, pred in PRICE_BUCKET_BOUNDS
        ]
    if changes:
        metrics["avg_change"] = sum(changes) / len(changes)
    if premiums:
        metrics["median_premium"] = statistics.median(premiums)
    if double_lows:
        metrics["median_double_low"] = statistics.median(double_lows)

    tables = {
        "amount_top10": top("amount"),
        "amplitude_top10": top("amplitude"),
        "gain_top10": top("change"),
        "loss_top10": top("change", reverse=False),
        "year_loss_top10": top("year_change", reverse=False),
    }
    double_low_top = top("double_low", reverse=False)
    low_premium_top = top("premium", reverse=False)
    low_price_top = top("close", reverse=False, positive_only=True)
    if double_low_top:
        tables["double_low_top10"] = double_low_top
    if low_premium_top:
        tables["low_premium_top10"] = low_premium_top
    if low_price_top and (double_low_top or low_premium_top):
        tables["low_price_top10"] = low_price_top

    all_bonds = sorted(
        tradable,
        key=lambda row: (row.get("amount") or 0, row.get("code", "")),
        reverse=True,
    )

    day = {
        "date": date,
        "metrics": metrics,
        "table_titles": {k: TABLE_TITLES[k] for k in tables},
        "tables": tables,
        "all_bonds": all_bonds,
        "notes": DEFAULT_NOTES,
    }

    normalized, changed = publish_day(day, data_dir=data_dir, source="csv")
    status = "已生成/更新" if changed else "内容无变化（幂等跳过）"
    index_dates = len(list(data_dir.glob("????-??-??.json")))
    print(f"{status} data/{date}.json，目录共 {index_dates} 天")
    return normalized


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        build_day(sys.argv[1], sys.argv[2])
    except (ValidationError, FileNotFoundError) as exc:
        sys.exit(f"发布失败：{exc}")
