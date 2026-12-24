#!/usr/bin/env python3
"""把每日可转债 CSV 转成网站用的 JSON，并重建派生目录与汇总索引。

用法:
    python3 build_day.py 2026-12-11 daily.csv

CSV 需包含列（与现有报告一致）:
    代码,名称,状态,开盘,最高,最低,收盘,成交量,成交额,振幅%,涨跌幅%,一年涨跌幅%
"""
from __future__ import annotations

import csv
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

    def top(key: str, reverse: bool = True) -> list[dict]:
        eligible = [row for row in tradable if row.get(key) is not None]
        return sorted(
            eligible,
            key=lambda row: (row[key], row.get("code", "")),
            reverse=reverse,
        )[:10]

    day = {
        "date": date,
        "metrics": {
            "tradable": len(tradable),
            "suspended": len(rows) - len(tradable),
            "total_amount": sum(r.get("amount") or 0 for r in tradable),
        },
        "table_titles": dict(TABLE_TITLES),
        "tables": {
            "amount_top10": top("amount"),
            "amplitude_top10": top("amplitude"),
            "gain_top10": top("change"),
            "loss_top10": top("change", reverse=False),
            "year_loss_top10": top("year_change", reverse=False),
        },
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
