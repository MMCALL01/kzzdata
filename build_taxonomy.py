#!/usr/bin/env python3
"""批量拉取可转债对应正股的行业分类与核心概念题材，生成共享静态文件 data/taxonomy.json。

用法:
    python3 build_taxonomy.py              # 仅补抓 data/ 中尚未收录的正股（或增量更新）
    python3 build_taxonomy.py --refresh    # 全量刷新所有正股的行业与概念分类
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from publisher import DATA, SCHEMA_VERSION, atomic_write_text, iter_day_files, now_iso

DIRECT_OPENER = build_opener(ProxyHandler({}))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
}
API_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def gm_to_secucode(gm_stock: str) -> str | None:
    if "." not in gm_stock:
        return None
    mkt, num = gm_stock.split(".", 1)
    suffix = "SH" if mkt == "SHSE" else ("SZ" if mkt == "SZSE" else None)
    return f"{num}.{suffix}" if suffix and num.isdigit() else None


def secucode_to_gm(secucode: str) -> str | None:
    if "." not in secucode:
        return None
    num, suffix = secucode.split(".", 1)
    mkt = "SHSE" if suffix == "SH" else ("SZSE" if suffix == "SZ" else None)
    return f"{mkt}.{num}" if mkt else None


def _req_json(params: dict[str, Any]) -> dict[str, Any]:
    url = f"{API_URL}?{urlencode(params)}"
    last_err = None
    for attempt in range(3):
        try:
            with DIRECT_OPENER.open(Request(url, headers=HEADERS), timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"东财分类接口请求失败：{last_err}")


def fetch_taxonomy_batch(gm_stocks: list[str]) -> dict[str, dict[str, Any]]:
    secucodes = []
    for s in gm_stocks:
        sc = gm_to_secucode(s)
        if sc:
            secucodes.append(sc)
    if not secucodes:
        return {}

    raw_by_sc: dict[str, list[dict[str, Any]]] = {sc: [] for sc in secucodes}
    chunk_size = 20
    for i in range(0, len(secucodes), chunk_size):
        chunk = secucodes[i:i + chunk_size]
        in_clause = ",".join(f'"{sc}"' for sc in chunk)
        page = 1
        while True:
            payload = _req_json({
                "reportName": "RPT_F10_CORETHEME_BOARDTYPE",
                "columns": "SECUCODE,BOARD_NAME,BOARD_TYPE,IS_PRECISE,BOARD_RANK",
                "filter": f"(SECUCODE in ({in_clause}))",
                "pageNumber": page,
                "pageSize": 500,
                "sortColumns": "SECUCODE,BOARD_RANK",
                "sortTypes": "1,1",
            })
            res = payload.get("result") or {}
            rows = res.get("data") or []
            for r in rows:
                sc = r.get("SECUCODE")
                if sc in raw_by_sc:
                    raw_by_sc[sc].append(r)
            pages = int(res.get("pages") or 1)
            if page >= pages or not rows:
                break
            page += 1
        time.sleep(0.15)

    # 补充主行业兜底（防止个别股票 BOARD_TYPE 缺少“行业”）
    missing_ind = [
        sc for sc, rows in raw_by_sc.items()
        if not any(r.get("BOARD_TYPE") == "行业" for r in rows)
    ]
    org_ind: dict[str, list[str]] = {}
    for i in range(0, len(missing_ind), 40):
        chunk = missing_ind[i:i + 40]
        in_clause = ",".join(f'"{sc}"' for sc in chunk)
        try:
            payload = _req_json({
                "reportName": "RPT_F10_BASIC_ORGINFO",
                "columns": "SECUCODE,EM2016",
                "filter": f"(SECUCODE in ({in_clause}))",
                "pageNumber": 1,
                "pageSize": 100,
            })
            for r in (payload.get("result") or {}).get("data") or []:
                em2016 = str(r.get("EM2016") or "").strip()
                if r.get("SECUCODE") and em2016:
                    org_ind[r["SECUCODE"]] = [p.strip() for p in em2016.split("-") if p.strip()]
        except Exception:
            pass

    out: dict[str, dict[str, Any]] = {}
    for sc, rows in raw_by_sc.items():
        gm_sym = secucode_to_gm(sc)
        if not gm_sym:
            continue
        rows_sorted = sorted(rows, key=lambda r: int(r.get("BOARD_RANK") or 9999))
        industries = []
        region = ""
        concepts = []
        seen_c = set()
        for r in rows_sorted:
            bname = str(r.get("BOARD_NAME") or "").strip()
            btype = r.get("BOARD_TYPE")
            precise = str(r.get("IS_PRECISE") or "").strip()
            if not bname:
                continue
            if btype == "行业":
                if bname not in industries:
                    industries.append(bname)
            elif btype == "板块" and not region:
                region = bname
            elif precise == "1":
                if bname not in seen_c:
                    seen_c.add(bname)
                    concepts.append(bname)

        if not industries and sc in org_ind:
            industries = org_ind[sc]

        entry: dict[str, Any] = {}
        if industries:
            entry["industry"] = industries[0]
        if len(industries) >= 2:
            entry["sub_industry"] = industries[1]
        if len(industries) >= 3:
            entry["segment"] = industries[2]
        if region:
            entry["region"] = region
        if concepts:
            entry["concepts"] = concepts
        if entry:
            out[gm_sym] = entry
    return out


def collect_stock_codes(data_dir: Path = DATA) -> list[str]:
    codes: set[str] = set()
    for _, path in iter_day_files(data_dir):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        for row in doc.get("all_bonds") or []:
            sc = str(row.get("stock_code") or "").strip()
            if sc:
                codes.add(sc)
        for rows in (doc.get("tables") or {}).values():
            for row in rows:
                sc = str(row.get("stock_code") or "").strip()
                if sc:
                    codes.add(sc)
    return sorted(codes)


def update_taxonomy(data_dir: Path = DATA, *, refresh: bool = False) -> tuple[dict[str, Any], int]:
    tax_path = data_dir / "taxonomy.json"
    existing_stocks: dict[str, Any] = {}
    if tax_path.exists():
        try:
            existing_doc = json.loads(tax_path.read_text(encoding="utf-8"))
            if isinstance(existing_doc.get("stocks"), dict):
                existing_stocks = existing_doc["stocks"]
        except json.JSONDecodeError:
            existing_stocks = {}

    all_codes = collect_stock_codes(data_dir)
    to_fetch = all_codes if refresh else [c for c in all_codes if c not in existing_stocks]
    fetched = fetch_taxonomy_batch(to_fetch) if to_fetch else {}

    merged = dict(existing_stocks)
    merged.update(fetched)
    sorted_stocks = {k: merged[k] for k in sorted(merged)}

    payload = {
        "schema_version": SCHEMA_VERSION,
        "updated_at": now_iso(),
        "stocks": sorted_stocks,
    }
    if fetched or not tax_path.exists():
        atomic_write_text(tax_path, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
    return payload, len(fetched)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="更新可转债正股行业与核心概念分类库")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--refresh", action="store_true", help="全量刷新全部正股分类")
    args = parser.parse_args(argv)

    payload, updated = update_taxonomy(args.data_dir, refresh=args.refresh)
    stocks = payload["stocks"]
    with_ind = sum(1 for v in stocks.values() if v.get("industry"))
    with_con = sum(1 for v in stocks.values() if v.get("concepts"))
    print(f"已更新 data/taxonomy.json：本次拉取 {updated} 只，累计 {len(stocks)} 只正股（含行业 {with_ind}，含核心概念 {with_con}）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
