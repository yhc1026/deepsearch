#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""加载真实的纳斯达克综合指数近 5 年点位到 nasdaq_index 表。

数据源：FRED（圣路易斯联储）免费 CSV，序列 ID = NASDAQCOM（纳斯达克综合指数，
日频收盘点位）。无需 API key，但需要能访问外网。

用法（在可联网环境）：
    cd docker/postgres && python load_nasdaq.py            # 生成 nasdaq_data.sql
    # 然后导入 PostgreSQL（本机 5433 映射）：
    #   docker exec -i deepsearch-postgres psql -U root -d deepsearch_db < nasdaq_data.sql
    # 或直接写入（需要 psycopg，项目已依赖）：
    #   python load_nasdaq.py --write

生成的 SQL 使用 INSERT ... ON CONFLICT ... DO UPDATE，可重复执行、幂等覆盖。
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys
import urllib.request

FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=NASDAQCOM"
OUT = pathlib.Path(__file__).resolve().parent / "nasdaq_data.sql"
YEARS = 5


def fetch() -> list[tuple[str, str]]:
    """返回 [(date, close), ...] 升序，date 为 YYYY-MM-DD。"""
    req = urllib.request.Request(FRED_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read().decode("utf-8", "replace")
    rows: list[tuple[str, str]] = []
    for i, line in enumerate(data.splitlines()):
        if not line.strip() or i == 0:  # 跳过表头 DATE,VALUE
            continue
        parts = line.split(",")
        if len(parts) < 2 or not parts[0] or parts[1].strip() in ("", "."):
            continue
        date, close = parts[0].strip(), parts[1].strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            continue
        rows.append((date, close))
    return rows


def sql_lit(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "''") + "'"


def build_sql(rows: list[tuple[str, str]], cutoff: str) -> list[str]:
    out: list[str] = []
    kept = [(d, c) for d, c in rows if d >= cutoff]
    for date, close in kept:
        out.append(
            "INSERT INTO nasdaq_index "
            "(trade_date, close_price, source) VALUES "
            f"({sql_lit(date)}, {sql_lit(close)}, 'FRED NASDAQCOM') "
            "ON CONFLICT (trade_date) DO UPDATE SET close_price = EXCLUDED.close_price, "
            "source = EXCLUDED.source;"
        )
    return out


def write_db(rows: list[tuple[str, str]], cutoff: str) -> int:
    # 让脚本可从任意目录运行：把项目根加入 sys.path 并加载 .env
    root = pathlib.Path(__file__).resolve().parent.parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from dotenv import load_dotenv

    load_dotenv(root / ".env")
    import psycopg

    from agents.database_query.db_tools import get_db_config  # 复用项目连接配置

    kept = [(d, c) for d, c in rows if d >= cutoff]
    with psycopg.connect(**get_db_config()) as cn:
        with cn.cursor() as cur:
            for date, close in kept:
                cur.execute(
                    "INSERT INTO nasdaq_index (trade_date, close_price, source) "
                    "VALUES (%s, %s, 'FRED NASDAQCOM') "
                    "ON CONFLICT (trade_date) DO UPDATE SET close_price = EXCLUDED.close_price, "
                    "source = EXCLUDED.source",
                    (date, close),
                )
    return len(kept)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="加载纳斯达克近 5 年点位")
    ap.add_argument("--years", type=int, default=YEARS)
    ap.add_argument("--write", action="store_true", help="直接写入 PostgreSQL（需连接配置）")
    args = ap.parse_args()

    print(f"从 FRED 拉取 NASDAQCOM（近 {args.years} 年）…")
    rows = fetch()
    # 近 N 年：以「今天 - N 年」为界（取整到年）
    from datetime import date

    today = date.today()
    cutoff = (today.replace(year=today.year - args.years)).isoformat()
    print(f"共 {len(rows)} 行，近 {args.years} 年（>= {cutoff}）保留 {sum(1 for d, _ in rows if d >= cutoff)} 行。")

    if args.write:
        n = write_db(rows, cutoff)
        print(f"已写入 PostgreSQL：{n} 行。")
        return

    sql = build_sql(rows, cutoff)
    OUT.write_text("\n".join(sql) + "\n", encoding="utf-8")
    print(f"已生成 {OUT}（{len(sql)} 行 INSERT）。\n"
          "导入方式见文件头部注释，或加 --write 直接写入。")


if __name__ == "__main__":
    main()
