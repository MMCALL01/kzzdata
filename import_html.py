#!/usr/bin/env python3
"""把每日程序输出的 HTML 报告解析成网站 JSON，并重建派生目录与汇总索引。

用法:
    python3 import_html.py upload.html                     # 日期从文件名或正文「分析日期」识别
    python3 import_html.py a.html b.html reports/          # 多个文件/整个文件夹批量导入
    python3 import_html.py history.zip                     # zip 包里的 HTML 批量导入
    python3 import_html.py 2026-12-11 report.html          # 或显式给日期（单个文件）

只用标准库，无需安装任何包。识别规则:
- 指标：正文里「可交易数量 / 停牌/无行情数量 / 总成交额」后面的数字
- 表格：表头含「代码、名称」的表格，优先按就近标题语义匹配五张排行榜，无标题时回退至默认顺序
"""
from __future__ import annotations

import re
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path

from publisher import (
    COLMAP,
    DATA,
    DEFAULT_NOTES,
    NUMERIC,
    ROOT,
    TABLE_KEYS,
    TABLE_TITLES,
    ValidationError,
    parse_int,
    parse_num as num,
    publish_day,
    rebuild_indexes,
    validate_date,
)

# 兼容历史 HTML 报告中常见的表格出现顺序（仅在无法从标题识别时作为回退）
LEGACY_HTML_TABLE_ORDER = [
    "amount_top10",
    "amplitude_top10",
    "year_loss_top10",
    "gain_top10",
    "loss_top10",
]

# 按标题关键词识别每张排行榜
TITLE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("amount_top10", re.compile(r"成交额")),
    ("amplitude_top10", re.compile(r"振幅")),
    ("year_loss_top10", re.compile(r"一年.*跌幅|近一年.*跌")),
    ("gain_top10", re.compile(r"涨幅")),
    ("loss_top10", re.compile(r"跌幅")),
]

HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "caption", "p", "div", "section", "strong"}


class TableParser(HTMLParser):
    """提取正文文本及带上下文标题的表格。"""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[tuple[str, list[list[str]]]] = []
        self._table: list[list[str]] | None = None
        self._table_title: str = ""
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._caption: list[str] | None = None
        self._block: list[str] | None = None
        self._last_heading: str = ""
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "table":
            self._table = []
            self._table_title = self._last_heading
        elif tag == "caption" and self._table is not None:
            self._caption = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag in HEADING_TAGS and self._table is None:
            self._block = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("td", "th") and self._cell is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "caption" and self._caption is not None:
            cap = "".join(self._caption).strip()
            if cap:
                self._table_title = cap
            self._caption = None
        elif tag == "tr" and self._row is not None:
            if any(self._row):
                self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            self.tables.append((self._table_title, self._table))
            self._table = None
            self._table_title = ""
        elif tag in HEADING_TAGS and self._block is not None and self._table is None:
            txt = " ".join("".join(self._block).split())
            if txt and len(txt) <= 80:
                self._last_heading = txt
            self._block = None

    def handle_data(self, data: str) -> None:
        self.text.append(data)
        if self._cell is not None:
            self._cell.append(data)
        elif self._caption is not None:
            self._caption.append(data)
        elif self._block is not None and self._table is None:
            self._block.append(data)


def metric(text: str, label: str) -> float | None:
    m = re.search(label + r"[^0-9\-]{0,20}([\d,]+\.?\d*)", text)
    return num(m.group(1)) if m else None


def match_table_key(title: str) -> str | None:
    if not title:
        return None
    for key, pattern in TITLE_PATTERNS:
        if pattern.search(title):
            return key
    return None


def _table_to_rows(table: list[list[str]]) -> list[dict]:
    header = [COLMAP.get(h.strip(), h.strip()) for h in table[0]]
    rows = []
    for cells in table[1:]:
        row = {}
        for en, v in zip(header, cells):
            row[en] = num(v) if en in NUMERIC else v.strip()
        rows.append(row)
    return rows


def parse(html: str, date: str) -> dict:
    p = TableParser()
    p.feed(html)
    text = " ".join(p.text)

    found = [
        (title, t)
        for title, t in p.tables
        if t and "代码" in t[0] and "名称" in t[0]
    ]

    tables: dict[str, list[dict]] = {}
    unmatched: list[list[list[str]]] = []

    # 第一轮：按标题语义精准匹配，避免报告调换表格顺序时静默错位
    for title, t in found:
        key = match_table_key(title)
        if key and key not in tables:
            tables[key] = _table_to_rows(t)
        else:
            unmatched.append(t)

    # 第二轮：若有未能通过标题识别的表格，再按传统顺序填充空缺
    remaining_keys = [k for k in LEGACY_HTML_TABLE_ORDER if k not in tables]
    for key, t in zip(remaining_keys, unmatched):
        tables[key] = _table_to_rows(t)

    # 统一按标准 TABLE_KEYS 顺序输出
    ordered_tables = {k: tables[k] for k in TABLE_KEYS if k in tables}

    return {
        "date": date,
        "metrics": {
            "tradable": parse_int(metric(text, "可交易数量")),
            "suspended": parse_int(metric(text, "停牌/无行情数量")),
            "total_amount": metric(text, "总成交额"),
        },
        "table_titles": dict(TABLE_TITLES),
        "tables": ordered_tables,
        "notes": DEFAULT_NOTES,
    }


def _extract_valid_date(pattern: str, text: str, group: int = 0) -> str | None:
    for m in re.finditer(pattern, text):
        candidate = m.group(group)
        try:
            return validate_date(candidate)
        except ValidationError:
            continue
    return None


def detect_date(html: str, name: str) -> str | None:
    """优先从文件名 basename 提取合法日期，其次从正文「分析日期 / 收盘复盘」提取。"""
    basename = Path(name).name
    file_date = _extract_valid_date(r"\d{4}-\d{2}-\d{2}", basename, 0)

    body_date = None
    for pat in (
        r"分析日期[^0-9]{0,20}(\d{4}-\d{2}-\d{2})",
        r"收盘复盘[^0-9]{0,10}(\d{4}-\d{2}-\d{2})",
    ):
        body_date = _extract_valid_date(pat, html, 1)
        if body_date:
            break

    if file_date and body_date and file_date != body_date:
        print(
            f"警告 {name}：文件名日期 ({file_date}) 与正文日期 ({body_date}) 不一致，优先采用正文日期",
            file=sys.stderr,
        )
        return body_date

    return file_date or body_date


def collect(argv: list[str]) -> list[tuple[str, str]]:
    """展开参数为 (显示名, HTML文本) 列表：文件、文件夹、zip 包都可。"""
    items: list[tuple[str, str]] = []
    for arg in argv:
        path = Path(arg)
        if path.is_dir():
            for f in sorted(path.rglob("*")):
                if f.is_file() and f.suffix.lower() in (".html", ".htm"):
                    items.append((str(f), f.read_text(encoding="utf-8", errors="ignore")))
        elif path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as z:
                for info in sorted(z.infolist(), key=lambda i: i.filename):
                    if not info.is_dir() and info.filename.lower().endswith((".html", ".htm")):
                        items.append(
                            (info.filename, z.read(info).decode("utf-8", errors="ignore"))
                        )
        elif path.is_file():
            items.append((str(path), path.read_text(encoding="utf-8", errors="ignore")))
        else:
            print(f"跳过（找不到）: {arg}")
    return items


def import_one(
    name: str,
    html: str,
    date: str | None = None,
    *,
    data_dir: Path = DATA,
    rebuild_index: bool = True,
) -> bool:
    resolved_date = date or detect_date(html, name)
    if not resolved_date:
        print(f"跳过 {name}：文件名和正文里都没找到合法日期")
        return False

    try:
        resolved_date = validate_date(resolved_date)
    except ValidationError as exc:
        print(f"跳过 {name}：{exc}")
        return False

    day = parse(html, resolved_date)
    try:
        normalized, changed = publish_day(
            day,
            data_dir=data_dir,
            source="html",
            rebuild_index=rebuild_index,
        )
    except ValidationError as exc:
        print(f"跳过 {name}（{resolved_date}）：{exc}")
        return False

    counts = {k: len(v) for k, v in normalized["tables"].items()}
    status = "已生成/更新" if changed else "内容无变化（幂等跳过）"
    print(
        f"{status} data/{resolved_date}.json（来自 {name}），指标 {normalized['metrics']}，表格行数 {counts}"
    )
    return True


def main(argv: list[str], data_dir: Path = DATA) -> int:
    if not argv:
        sys.exit(__doc__)

    if len(argv) == 2 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", argv[0]):
        items = collect(argv[1:])
        ok = sum(
            import_one(name, html, argv[0], data_dir=data_dir, rebuild_index=False)
            for name, html in items
        )
    else:
        items = collect(argv)
        ok = sum(
            import_one(name, html, data_dir=data_dir, rebuild_index=False)
            for name, html in items
        )

    if ok > 0:
        rebuild_indexes(data_dir)

    print(
        f"完成：成功导入 {ok}/{len(items)} 个文件，目录与汇总见 data/index.json、data/summary.json"
    )
    if ok == 0:
        sys.exit(1)
    return ok


if __name__ == "__main__":
    main(sys.argv[1:])
