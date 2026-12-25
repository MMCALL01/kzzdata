#!/usr/bin/env python3
"""统一数据规范化、校验、原子发布与派生索引重建模块。

用法:
    python3 publisher.py validate              # 校验全部数据文件与派生索引一致性
    python3 publisher.py rebuild               # 从 data/YYYY-MM-DD.json 重建 index.json 和 summary.json
    python3 publisher.py rebuild --normalize   # 同时规范化历史数据文件（舍入/字段顺序/类型）
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent
DATA = ROOT / "data"

SCHEMA_VERSION = 1
CN_TZ = dt.timezone(dt.timedelta(hours=8))

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

COLMAP = {
    "代码": "code",
    "名称": "name",
    "状态": "status",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "昨收": "pre_close",
    "成交量": "volume",
    "成交额": "amount",
    "振幅%": "amplitude",
    "涨跌幅%": "change",
    "一年涨跌幅%": "year_change",
    "正股代码": "stock_code",
    "正股名称": "stock_name",
    "正股收盘": "stock_close",
    "正股涨跌幅%": "stock_change",
    "转股价": "conv_price",
    "转股价值": "conv_value",
    "转股溢价率%": "premium",
    "双低值": "double_low",
    "剩余年限": "remain_years",
    "转股起始日": "conv_start_date",
}

ROW_FIELD_ORDER = [
    "code",
    "name",
    "status",
    "open",
    "high",
    "low",
    "close",
    "pre_close",
    "volume",
    "amount",
    "amplitude",
    "change",
    "year_change",
    "stock_code",
    "stock_name",
    "stock_close",
    "stock_change",
    "conv_price",
    "conv_value",
    "premium",
    "double_low",
    "remain_years",
    "conv_start_date",
]

ALL_BOND_FIELD_ORDER = [
    "code",
    "name",
    "open",
    "high",
    "low",
    "close",
    "pre_close",
    "change",
    "amplitude",
    "amount",
    "year_change",
    "stock_code",
    "stock_name",
    "stock_close",
    "stock_change",
    "conv_price",
    "conv_value",
    "premium",
    "double_low",
    "remain_years",
    "conv_start_date",
]

NUMERIC = {
    "open",
    "high",
    "low",
    "close",
    "pre_close",
    "volume",
    "amount",
    "amplitude",
    "change",
    "year_change",
    "stock_close",
    "stock_change",
    "conv_price",
    "conv_value",
    "premium",
    "double_low",
    "remain_years",
}

ROUND_DIGITS = {
    "open": 4,
    "high": 4,
    "low": 4,
    "close": 4,
    "pre_close": 4,
    "volume": 2,
    "amount": 2,
    "amplitude": 4,
    "change": 4,
    "year_change": 4,
    "stock_close": 3,
    "stock_change": 4,
    "conv_price": 4,
    "conv_value": 4,
    "premium": 4,
    "double_low": 4,
    "remain_years": 2,
}

TABLE_KEYS = [
    "amount_top10",
    "amplitude_top10",
    "gain_top10",
    "loss_top10",
    "year_loss_top10",
]

EXTRA_TABLE_KEYS = [
    "double_low_top10",
    "low_premium_top10",
    "low_price_top10",
]

ALL_TABLE_KEYS = TABLE_KEYS + EXTRA_TABLE_KEYS

STREAK_TABLE_KEYS = [
    "amount_top10",
    "amplitude_top10",
    "gain_top10",
    "double_low_top10",
    "low_premium_top10",
]

TABLE_TITLES = {
    "amount_top10": "成交额前10",
    "amplitude_top10": "日内振幅前10",
    "gain_top10": "当日涨幅前10",
    "loss_top10": "当日跌幅前10",
    "year_loss_top10": "一年跌幅前10",
    "double_low_top10": "双低前10",
    "low_premium_top10": "低溢价前10",
    "low_price_top10": "低价前10",
}

REQUIRED_NONEMPTY_TABLES = {
    "amount_top10",
    "amplitude_top10",
    "gain_top10",
    "loss_top10",
}

DEFAULT_NOTES = (
    "口径：仅统计状态为可交易的可转债；振幅按标准公式(最高-最低)/昨收计算，除息日采用交易所除息昨收；"
    "转股价值=正股收盘/转股价×100，转股溢价率=(转债收盘/转股价值-1)×100%，双低值=转债收盘+转股溢价率(%)；"
    "一年涨跌幅为相对约一年前首个可用收盘价的涨跌。"
)


class ValidationError(ValueError):
    """数据校验失败异常。"""


def now_iso() -> str:
    return dt.datetime.now(CN_TZ).replace(microsecond=0).isoformat()


def validate_date(date_str: str) -> str:
    if not isinstance(date_str, str) or not DATE_RE.fullmatch(date_str):
        raise ValidationError(f"日期格式非法（需为 YYYY-MM-DD）：{date_str!r}")
    try:
        dt.datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError as exc:
        raise ValidationError(f"日期不是合法日历日期：{date_str!r}") from exc
    return date_str


def parse_num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        val = float(v)
        return val if math.isfinite(val) else None
    text = str(v).strip().replace(",", "").replace("%", "")
    if not text or text in ("—", "-", "--", "N/A", "nan", "NaN", "None", "null"):
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def parse_int(v: Any) -> int | None:
    val = parse_num(v)
    if val is None:
        return None
    if abs(val - round(val)) > 1e-6:
        return None
    return int(round(val))


def round_value(key: str, val: float | None) -> float | None:
    if val is None:
        return None
    digits = ROUND_DIGITS.get(key)
    if digits is None:
        return val
    rounded = round(val, digits)
    # 避免 -0.0
    return 0.0 if rounded == 0 else rounded


def normalize_row(raw: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for key in ROW_FIELD_ORDER:
        if key not in raw:
            continue
        val = raw[key]
        if key in NUMERIC:
            parsed = parse_num(val)
            row[key] = round_value(key, parsed)
        else:
            row[key] = "" if val is None else str(val).strip()
    # 保留不在标准顺序中的扩展字段（若有）
    for key, val in raw.items():
        if key not in row:
            row[key] = val
    return row


def normalize_compact_bond(raw: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for key in ALL_BOND_FIELD_ORDER:
        if key not in raw:
            continue
        val = raw[key]
        if val is None or val == "":
            continue
        if key in NUMERIC:
            parsed = parse_num(val)
            if parsed is not None:
                row[key] = round_value(key, parsed)
        else:
            text = str(val).strip()
            if text:
                row[key] = text
    return row


def content_hash(day: dict[str, Any]) -> str:
    """对业务数据（不含 meta.updated_at）计算确定性短哈希，用于缓存失效与幂等判定。"""
    payload = {
        "date": day.get("date"),
        "metrics": day.get("metrics"),
        "table_titles": day.get("table_titles"),
        "tables": day.get("tables"),
        "notes": day.get("notes"),
    }
    if "all_bonds" in day:
        payload["all_bonds"] = day.get("all_bonds")
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]


def normalize_day(
    day: dict[str, Any],
    *,
    source: str | None = None,
    updated_at: str | None = None,
    preserve_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    date = validate_date(str(day.get("date", "")).strip())

    raw_metrics = day.get("metrics") or {}
    tradable = parse_int(raw_metrics.get("tradable"))
    suspended = parse_int(raw_metrics.get("suspended"))
    total_amount = parse_num(raw_metrics.get("total_amount"))
    if total_amount is not None:
        total_amount = round(total_amount, 2)
        if total_amount == 0:
            total_amount = 0.0

    metrics: dict[str, Any] = {
        "tradable": tradable,
        "suspended": suspended,
        "total_amount": total_amount,
    }
    for int_key in ("up_count", "flat_count", "down_count"):
        if int_key in raw_metrics and raw_metrics[int_key] is not None:
            iv = parse_int(raw_metrics[int_key])
            if iv is not None:
                metrics[int_key] = iv
    for num_key, digits in (
        ("median_price", 3),
        ("avg_price", 3),
        ("avg_change", 4),
        ("median_premium", 4),
        ("median_double_low", 2),
    ):
        if num_key in raw_metrics and raw_metrics[num_key] is not None:
            nv = parse_num(raw_metrics[num_key])
            if nv is not None:
                rv = round(nv, digits)
                metrics[num_key] = 0.0 if rv == 0 else rv
    if isinstance(raw_metrics.get("price_buckets"), list):
        buckets = []
        for item in raw_metrics["price_buckets"]:
            if isinstance(item, dict) and item.get("label") is not None:
                cnt = parse_int(item.get("count"))
                if cnt is not None:
                    buckets.append({"label": str(item["label"]), "count": cnt})
        if buckets:
            metrics["price_buckets"] = buckets

    raw_titles = day.get("table_titles") or {}
    raw_tables = day.get("tables") or {}
    tables: dict[str, list[dict[str, Any]]] = {}
    table_titles: dict[str, str] = {}
    for key in TABLE_KEYS:
        table_titles[key] = str(raw_titles.get(key) or TABLE_TITLES[key])
        if key in raw_tables and isinstance(raw_tables[key], list):
            tables[key] = [normalize_row(r) for r in raw_tables[key] if isinstance(r, dict)]
        else:
            tables[key] = []
    for key in EXTRA_TABLE_KEYS:
        if key in raw_tables and isinstance(raw_tables[key], list) and raw_tables[key]:
            table_titles[key] = str(raw_titles.get(key) or TABLE_TITLES[key])
            tables[key] = [normalize_row(r) for r in raw_tables[key] if isinstance(r, dict)]

    notes = str(day.get("notes") or DEFAULT_NOTES).strip()

    existing_meta = dict(preserve_meta or day.get("meta") or {})
    meta: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "updated_at": updated_at or existing_meta.get("updated_at") or now_iso(),
        "source": source or existing_meta.get("source") or "unknown",
    }

    result: dict[str, Any] = {
        "date": date,
        "metrics": metrics,
        "table_titles": table_titles,
        "tables": tables,
        "notes": notes,
        "meta": meta,
    }
    if isinstance(day.get("all_bonds"), list) and day["all_bonds"]:
        result["all_bonds"] = [
            normalize_compact_bond(r) for r in day["all_bonds"] if isinstance(r, dict)
        ]
    return result


def validate_day(day: dict[str, Any], *, expected_date: str | None = None) -> list[str]:
    """校验单日数据结构与业务约束，返回错误列表（为空表示通过）。"""
    errors: list[str] = []
    if not isinstance(day, dict):
        return ["根节点必须是 JSON 对象"]

    date = day.get("date")
    try:
        validate_date(date)
    except ValidationError as exc:
        errors.append(str(exc))
    else:
        if expected_date and date != expected_date:
            errors.append(f"文件内容日期 {date} 与文件名日期 {expected_date} 不一致")

    metrics = day.get("metrics")
    if not isinstance(metrics, dict):
        errors.append("缺少 metrics 对象")
    else:
        tradable = metrics.get("tradable")
        suspended = metrics.get("suspended")
        total_amount = metrics.get("total_amount")
        if not isinstance(tradable, int) or isinstance(tradable, bool) or tradable <= 0:
            errors.append(f"metrics.tradable 必须为正整数，当前为 {tradable!r}")
        if not isinstance(suspended, int) or isinstance(suspended, bool) or suspended < 0:
            errors.append(f"metrics.suspended 必须为非负整数，当前为 {suspended!r}")
        if (
            not isinstance(total_amount, (int, float))
            or isinstance(total_amount, bool)
            or not math.isfinite(total_amount)
            or total_amount <= 0
        ):
            errors.append(f"metrics.total_amount 必须为正有限数值，当前为 {total_amount!r}")

    tables = day.get("tables")
    if not isinstance(tables, dict):
        errors.append("缺少 tables 对象")
    else:
        missing_tables = [k for k in TABLE_KEYS if k not in tables]
        if missing_tables:
            errors.append(f"缺少榜单：{', '.join(missing_tables)}")
        keys_to_check = list(TABLE_KEYS) + [k for k in EXTRA_TABLE_KEYS if k in tables]
        for key in keys_to_check:
            rows = tables.get(key)
            if not isinstance(rows, list):
                errors.append(f"榜单 {key} 必须为数组")
                continue
            if key in REQUIRED_NONEMPTY_TABLES and len(rows) == 0:
                errors.append(f"榜单 {key} 不能为空")
            if len(rows) > 10:
                errors.append(f"榜单 {key} 行数超过 10（当前 {len(rows)}）")
            seen_codes = set()
            for idx, row in enumerate(rows):
                if not isinstance(row, dict):
                    errors.append(f"榜单 {key}[{idx}] 必须为对象")
                    continue
                code = str(row.get("code") or "").strip()
                name = str(row.get("name") or "").strip()
                if not code or not name:
                    errors.append(f"榜单 {key}[{idx}] 缺少代码或名称")
                elif code in seen_codes:
                    errors.append(f"榜单 {key} 存在重复代码 {code}")
                else:
                    seen_codes.add(code)
                for num_key in NUMERIC:
                    if num_key in row and row[num_key] is not None:
                        val = row[num_key]
                        if (
                            not isinstance(val, (int, float))
                            or isinstance(val, bool)
                            or not math.isfinite(val)
                        ):
                            errors.append(f"榜单 {key}[{idx}].{num_key} 数值非法：{val!r}")

    all_bonds = day.get("all_bonds")
    if all_bonds is not None:
        if not isinstance(all_bonds, list):
            errors.append("all_bonds 必须为数组")
        else:
            seen_all = set()
            for idx, row in enumerate(all_bonds):
                if not isinstance(row, dict):
                    errors.append(f"all_bonds[{idx}] 必须为对象")
                    continue
                code = str(row.get("code") or "").strip()
                name = str(row.get("name") or "").strip()
                if not code or not name:
                    errors.append(f"all_bonds[{idx}] 缺少代码或名称")
                elif code in seen_all:
                    errors.append(f"all_bonds 存在重复代码 {code}")
                else:
                    seen_all.add(code)
                for num_key in NUMERIC:
                    if num_key in row and row[num_key] is not None:
                        val = row[num_key]
                        if (
                            not isinstance(val, (int, float))
                            or isinstance(val, bool)
                            or not math.isfinite(val)
                        ):
                            errors.append(f"all_bonds[{idx}].{num_key} 数值非法：{val!r}")
            if isinstance(metrics, dict) and isinstance(metrics.get("tradable"), int):
                if len(all_bonds) != metrics["tradable"]:
                    errors.append(
                        f"all_bonds 数量 ({len(all_bonds)}) 与 metrics.tradable ({metrics['tradable']}) 不一致"
                    )

    table_titles = day.get("table_titles")
    if not isinstance(table_titles, dict):
        errors.append("缺少 table_titles 对象")
    else:
        for key in TABLE_KEYS:
            if not table_titles.get(key):
                errors.append(f"table_titles 缺少 {key}")

    meta = day.get("meta")
    if meta is not None:
        if not isinstance(meta, dict):
            errors.append("meta 必须为对象")
        elif meta.get("schema_version") != SCHEMA_VERSION:
            errors.append(
                f"meta.schema_version 应为 {SCHEMA_VERSION}，当前为 {meta.get('schema_version')!r}"
            )

    return errors


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}"
    try:
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def iter_day_files(data_dir: Path = DATA) -> list[tuple[str, Path]]:
    if not data_dir.exists():
        return []
    files: list[tuple[str, Path]] = []
    for path in sorted(data_dir.glob("*.json")):
        if path.name in ("index.json", "summary.json", "taxonomy.json"):
            continue
        if DATE_RE.fullmatch(path.stem):
            files.append((path.stem, path))
    return files


def build_summary_entry(
    day: dict[str, Any],
    *,
    streaks: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
    metrics = day["metrics"]
    meta = day.get("meta") or {}
    entry: dict[str, Any] = {
        "date": day["date"],
        "tradable": metrics["tradable"],
        "suspended": metrics["suspended"],
        "total_amount": metrics["total_amount"],
        "hash": content_hash(day),
    }
    for key in (
        "up_count",
        "flat_count",
        "down_count",
        "median_price",
        "avg_change",
        "median_premium",
        "median_double_low",
    ):
        if key in metrics and metrics[key] is not None:
            entry[key] = metrics[key]
    top_amt_rows = (day.get("tables") or {}).get("amount_top10") or []
    if top_amt_rows:
        leader = top_amt_rows[0]
        if leader.get("code") and leader.get("name") and leader.get("amount") is not None:
            entry["top_amount"] = {
                "code": leader["code"],
                "name": leader["name"],
                "amount": leader["amount"],
            }
    if streaks:
        entry["streaks"] = streaks
    if meta.get("updated_at"):
        entry["updated_at"] = meta["updated_at"]
    return entry


def compute_summary_days(days: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按日期升序构建 summary.days，并自动计算多日连榜徽标（>=2 连续交易日）。"""
    prev_streaks: dict[str, dict[str, int]] = {k: {} for k in STREAK_TABLE_KEYS}
    summary_days: list[dict[str, Any]] = []
    for day in days:
        tables = day.get("tables") or {}
        curr_streaks: dict[str, dict[str, int]] = {}
        emit_streaks: dict[str, dict[str, int]] = {}
        for tkey in STREAK_TABLE_KEYS:
            rows = tables.get(tkey) or []
            codes = [str(r.get("code") or "").strip() for r in rows if r.get("code")]
            t_curr = {c: prev_streaks[tkey].get(c, 0) + 1 for c in codes}
            curr_streaks[tkey] = t_curr
            multi = {c: n for c, n in t_curr.items() if n >= 2}
            if multi:
                emit_streaks[tkey] = multi
        prev_streaks = curr_streaks
        summary_days.append(build_summary_entry(day, streaks=emit_streaks or None))
    return summary_days


def rebuild_indexes(data_dir: Path = DATA, *, normalize: bool = False) -> tuple[list[str], dict[str, Any]]:
    """从 data/YYYY-MM-DD.json 扫描重建 index.json 与 summary.json。"""
    day_files = iter_day_files(data_dir)
    dates: list[str] = []
    loaded_days: list[dict[str, Any]] = []

    for expected_date, path in day_files:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if normalize:
            normalized = normalize_day(raw, preserve_meta=raw.get("meta"))
            errors = validate_day(normalized, expected_date=expected_date)
            if errors:
                raise ValidationError(f"{path.name} 校验失败：\n  - " + "\n  - ".join(errors))
            rendered = json.dumps(normalized, ensure_ascii=False, indent=1) + "\n"
            if path.read_text(encoding="utf-8") != rendered:
                atomic_write_text(path, rendered)
            day = normalized
        else:
            errors = validate_day(raw, expected_date=expected_date)
            if errors:
                raise ValidationError(f"{path.name} 校验失败：\n  - " + "\n  - ".join(errors))
            day = raw

        dates.append(expected_date)
        loaded_days.append(day)

    summary = {
        "schema_version": SCHEMA_VERSION,
        "days": compute_summary_days(loaded_days),
    }

    atomic_write_text(data_dir / "index.json", json.dumps(dates, ensure_ascii=False) + "\n")
    atomic_write_text(
        data_dir / "summary.json",
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n",
    )
    return dates, summary


def publish_day(
    day: dict[str, Any],
    *,
    data_dir: Path = DATA,
    source: str = "unknown",
    updated_at: str | None = None,
    rebuild_index: bool = True,
) -> tuple[dict[str, Any], bool]:
    """规范化、校验并原子发布单日 JSON；若业务内容无变化则幂等跳过覆盖。

    Returns:
        (normalized_day, changed)
    """
    date = validate_date(str(day.get("date", "")).strip())
    target_path = data_dir / f"{date}.json"

    existing: dict[str, Any] | None = None
    if target_path.exists():
        try:
            existing = json.loads(target_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = None

    normalized = normalize_day(day, source=source, updated_at=updated_at)
    errors = validate_day(normalized, expected_date=date)
    if errors:
        raise ValidationError(f"{date} 数据校验失败：\n  - " + "\n  - ".join(errors))

    changed = True
    if existing is not None and content_hash(existing) == content_hash(normalized):
        # 业务数据完全一致时保留原 updated_at，避免无意义提交噪音
        old_meta = existing.get("meta")
        if isinstance(old_meta, dict) and old_meta.get("schema_version") == SCHEMA_VERSION:
            normalized["meta"] = {
                "schema_version": SCHEMA_VERSION,
                "updated_at": old_meta.get("updated_at") or normalized["meta"]["updated_at"],
                "source": old_meta.get("source") or source,
            }
            rendered = json.dumps(normalized, ensure_ascii=False, indent=1) + "\n"
            if target_path.read_text(encoding="utf-8") == rendered:
                changed = False

    if changed:
        rendered = json.dumps(normalized, ensure_ascii=False, indent=1) + "\n"
        atomic_write_text(target_path, rendered)

    if rebuild_index:
        rebuild_indexes(data_dir)

    return normalized, changed


def validate_repository(data_dir: Path = DATA) -> list[str]:
    """校验 data/ 目录下所有文件及派生索引的完整性和一致性。"""
    errors: list[str] = []
    if not data_dir.exists():
        return [f"数据目录不存在：{data_dir}"]

    # 检查是否存在命名不规范的 JSON 文件
    for path in sorted(data_dir.glob("*.json")):
        if path.name in ("index.json", "summary.json", "taxonomy.json"):
            continue
        if not DATE_RE.fullmatch(path.stem):
            errors.append(f"存在非规范命名的 JSON 文件：{path.name}")

    taxonomy_path = data_dir / "taxonomy.json"
    if taxonomy_path.exists():
        try:
            tax_doc = json.loads(taxonomy_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"data/taxonomy.json 不是合法 JSON：{exc}")
        else:
            if not isinstance(tax_doc, dict) or not isinstance(tax_doc.get("stocks"), dict):
                errors.append("data/taxonomy.json 结构非法（缺少 stocks 字典）")

    day_files = iter_day_files(data_dir)
    expected_dates: list[str] = []
    loaded_days: list[dict[str, Any]] = []

    for expected_date, path in day_files:
        try:
            day = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{path.name} 不是合法 JSON：{exc}")
            continue

        day_errors = validate_day(day, expected_date=expected_date)
        if day_errors:
            errors.extend(f"{path.name}: {err}" for err in day_errors)
            continue

        expected_dates.append(expected_date)
        loaded_days.append(day)

    expected_summary_days = compute_summary_days(loaded_days)

    # 校验 index.json
    index_path = data_dir / "index.json"
    if not index_path.exists():
        errors.append("缺少 data/index.json")
    else:
        try:
            actual_dates = json.loads(index_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"data/index.json 不是合法 JSON：{exc}")
        else:
            if actual_dates != expected_dates:
                errors.append(
                    "data/index.json 与实际数据文件不一致（请运行 python3 publisher.py rebuild）"
                )

    # 校验 summary.json
    summary_path = data_dir / "summary.json"
    if not summary_path.exists():
        errors.append("缺少 data/summary.json（请运行 python3 publisher.py rebuild）")
    else:
        try:
            actual_summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"data/summary.json 不是合法 JSON：{exc}")
        else:
            expected_summary = {
                "schema_version": SCHEMA_VERSION,
                "days": expected_summary_days,
            }
            if actual_summary != expected_summary:
                errors.append(
                    "data/summary.json 与实际数据文件不一致（请运行 python3 publisher.py rebuild）"
                )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="可转债数据发布校验与索引管理工具")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DATA,
        help="数据目录路径（默认 ./data）",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("validate", help="校验所有数据文件及派生索引一致性")

    p_rebuild = sub.add_parser("rebuild", help="重新扫描数据文件并重建 index.json 与 summary.json")
    p_rebuild.add_argument(
        "--normalize",
        action="store_true",
        help="同时按最新 schema 规范化所有每日 JSON 文件",
    )

    args = parser.parse_args(argv)
    if args.cmd == "validate":
        errs = validate_repository(args.data_dir)
        if errs:
            print(f"校验失败（共 {len(errs)} 项问题）：", file=sys.stderr)
            for e in errs:
                print(f"  - {e}", file=sys.stderr)
            return 1
        dates = iter_day_files(args.data_dir)
        print(f"校验通过：共 {len(dates)} 个交易日，index.json 与 summary.json 完全一致。")
        return 0

    if args.cmd == "rebuild":
        try:
            dates, _ = rebuild_indexes(args.data_dir, normalize=args.normalize)
        except ValidationError as exc:
            print(f"重建失败：{exc}", file=sys.stderr)
            return 1
        print(f"已重建 index.json 与 summary.json，共 {len(dates)} 个交易日。")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
