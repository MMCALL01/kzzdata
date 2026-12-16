#!/usr/bin/env python3
"""把每日程序输出的 HTML 报告解析成网站 JSON，并更新日期目录。

用法:
    python3 import_html.py upload.html                     # 日期从正文「分析日期」识别
    python3 import_html.py a.html b.html reports/          # 多个文件/整个文件夹批量导入
    python3 import_html.py history.zip                     # zip 包里的 HTML 批量导入
    python3 import_html.py 2026-12-11 report.html          # 或显式给日期（单个文件）

只用标准库，无需安装任何包。识别规则:
- 指标：正文里「可交易数量 / 停牌/无行情数量 / 总成交额」后面的数字
- 表格：表头含「代码、名称」的表格，按出现顺序对应五张排行榜
"""
import json
import re
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"

COLMAP = {
    "代码": "code", "名称": "name", "状态": "status",
    "开盘": "open", "最高": "high", "最低": "low", "收盘": "close",
    "成交量": "volume", "成交额": "amount",
    "振幅%": "amplitude", "涨跌幅%": "change", "一年涨跌幅%": "year_change",
}
NUMERIC = {"open", "high", "low", "close", "volume", "amount",
           "amplitude", "change", "year_change"}
TABLE_KEYS = ["amount_top10", "amplitude_top10", "year_loss_top10",
              "gain_top10", "loss_top10"]
TABLE_TITLES = {
    "amount_top10": "成交额前10", "amplitude_top10": "日内振幅前10",
    "year_loss_top10": "一年跌幅前10", "gain_top10": "当日涨幅前10",
    "loss_top10": "当日跌幅前10",
}


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables, self._table, self._row, self._cell = [], None, None, None
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if any(self._row):
                self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None

    def handle_data(self, data):
        self.text.append(data)
        if self._cell is not None:
            self._cell.append(data)


def num(v):
    try:
        return float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None


def metric(text, label):
    m = re.search(label + r"[^0-9\-]{0,20}([\d,]+\.?\d*)", text)
    return num(m.group(1)) if m else None


def parse(html: str, date: str) -> dict:
    p = TableParser()
    p.feed(html)
    text = " ".join(p.text)

    tables = {}
    found = [t for t in p.tables if t and "代码" in t[0] and "名称" in t[0]]
    for key, table in zip(TABLE_KEYS, found):
        header = [COLMAP.get(h, h) for h in table[0]]
        rows = []
        for cells in table[1:]:
            row = {}
            for en, v in zip(header, cells):
                row[en] = num(v) if en in NUMERIC else v
            rows.append(row)
        tables[key] = rows

    return {
        "date": date,
        "metrics": {
            "tradable": metric(text, "可交易数量"),
            "suspended": metric(text, "停牌/无行情数量"),
            "total_amount": metric(text, "总成交额"),
        },
        "table_titles": TABLE_TITLES,
        "tables": tables,
        "notes": "口径：仅统计状态为可交易的可转债；一年涨跌幅为相对约一年前首个可用收盘价的涨跌。",
    }


def detect_date(html: str, name: str):
    """文件名日期优先，其次正文「分析日期 / 收盘复盘｜日期」。"""
    m = re.search(r"\d{4}-\d{2}-\d{2}", name)
    if m:
        return m.group(0)
    for pat in (r"分析日期[^0-9]{0,20}(\d{4}-\d{2}-\d{2})",
                r"收盘复盘[^0-9]{0,10}(\d{4}-\d{2}-\d{2})"):
        m = re.search(pat, html)
        if m:
            return m.group(1)
    return None


def collect(argv):
    """展开参数为 (显示名, HTML文本) 列表：文件、文件夹、zip 包都可。"""
    items = []
    for arg in argv:
        path = Path(arg)
        if path.is_dir():
            for f in sorted(path.rglob("*.html")):
                items.append((str(f), f.read_text(encoding="utf-8", errors="ignore")))
        elif path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as z:
                for info in sorted(z.infolist(), key=lambda i: i.filename):
                    if info.filename.lower().endswith((".html", ".htm")):
                        items.append((info.filename,
                                      z.read(info).decode("utf-8", errors="ignore")))
        elif path.is_file():
            items.append((str(path), path.read_text(encoding="utf-8", errors="ignore")))
        else:
            print(f"跳过（找不到）: {arg}")
    return items


def import_one(name: str, html: str, date: str = None) -> bool:
    date = date or detect_date(html, name)
    if not date:
        print(f"跳过 {name}：文件名和正文里都没找到日期")
        return False
    day = parse(html, date)
    if not day["tables"] or day["metrics"]["tradable"] is None:
        print(f"跳过 {name}（{date}）：没解析到指标或排行榜表格，格式可能变了")
        return False
    DATA.mkdir(exist_ok=True)
    (DATA / f"{date}.json").write_text(
        json.dumps(day, ensure_ascii=False, indent=1), encoding="utf-8")
    index_path = DATA / "index.json"
    dates = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    if date not in dates:
        dates.append(date)
    index_path.write_text(json.dumps(sorted(dates), ensure_ascii=False), encoding="utf-8")
    counts = {k: len(v) for k, v in day["tables"].items()}
    print(f"已生成 data/{date}.json（来自 {name}），指标 {day['metrics']}，表格行数 {counts}")
    return True


def main(argv):
    if not argv:
        sys.exit(__doc__)
    if len(argv) == 2 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", argv[0]):
        items = collect(argv[1:])
        ok = sum(import_one(name, html, argv[0]) for name, html in items)
    else:
        items = collect(argv)
        ok = sum(import_one(name, html) for name, html in items)
    print(f"完成：成功导入 {ok}/{len(items)} 个文件，目录现有日期见 data/index.json")
    if ok == 0:
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
