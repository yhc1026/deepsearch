#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从「美股日线CSV_20261226」目录生成美股日线表 SQL（三张表）。

用法：
    cd docker/mysql && python generate_us_stock.py

产物：同目录 us_stock.sql（DDL + INSERT），挂载为
      docker-entrypoint-initdb.d/03-us-stock.sql。

数据来源：新浪财经历史行情（akshare stock_us_hist_sina），复权口径同时保留
不复权与前复权（qfq）两套 OHLCV 与涨跌幅。数据为公开行情，非本项目虚构。

三张表：
  1. us_stocks         —— 股票/公司元数据（7 姐妹 + Anthropic + OpenAI）
  2. us_stock_daily    —— 日线 OHLCV（不复权 + 前复权）
  3. us_stock_events   —— OpenAI/Anthropic 融资/IPO 等事件
"""
from __future__ import annotations

import csv
import pathlib
import sys

BASE = pathlib.Path(__file__).resolve().parent
CSV_DIR = BASE / "美股日线CSV_20261226"
OUT = BASE / "us_stock.sql"

SOURCE = "新浪财经历史行情（akshare stock_us_hist_sina）"

# 有日线数据的股票代码（顺序即插入顺序）
STOCK_FILES = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "ANT"]

DDL = """-- ===========================================================================
-- DeepSearch 专业知识库：美股日线数据（七姐妹 + Anthropic；OpenAI 未上市）
-- 三张表（按外键依赖顺序）：us_stocks → us_stock_daily → us_stock_events
-- 由 docker-compose 挂载为 docker-entrypoint-initdb.d/03-us-stock.sql
-- 数据来源：新浪财经历史行情（akshare stock_us_hist_sina），2025-12-26 ~ 2026-12-26
-- ===========================================================================

SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci;

USE deepsearch_db;

-- ---------------------------------------------------------------------------
-- 1. 股票/公司元数据
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS us_stocks (
    symbol           VARCHAR(20)  NOT NULL COMMENT '代码：AAPL/MSFT/NVDA/AMZN/GOOGL/META/TSLA/ANT/OPENAI',
    company_name_cn  VARCHAR(100) NULL COMMENT '公司中文名',
    company_name_en  VARCHAR(100) NULL COMMENT '公司英文名',
    listing_status   VARCHAR(30)  NULL COMMENT '上市状态：已上市/未上市',
    first_trade_date DATE         NULL COMMENT '数据起始交易日',
    last_trade_date  DATE         NULL COMMENT '最新交易日',
    trading_days     INT          NULL COMMENT '交易日数',
    source           VARCHAR(200) NULL COMMENT '数据来源',
    note             TEXT         NULL COMMENT '备注',
    PRIMARY KEY (symbol)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------------
-- 2. 美股日线表（不复权 + 前复权 qfq 两套口径）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS us_stock_daily (
    id             INT PRIMARY KEY AUTO_INCREMENT,
    symbol         VARCHAR(20)   NOT NULL COMMENT '代码',
    trade_date     DATE          NOT NULL COMMENT '交易日',
    open_price     DECIMAL(14,4) NULL COMMENT '开盘（不复权）',
    high_price     DECIMAL(14,4) NULL COMMENT '最高（不复权）',
    low_price      DECIMAL(14,4) NULL COMMENT '最低（不复权）',
    close_price    DECIMAL(14,4) NULL COMMENT '收盘（不复权）',
    volume         BIGINT        NULL COMMENT '成交量（不复权）',
    pct_change     DECIMAL(18,10) NULL COMMENT '涨跌幅（不复权，收盘/昨收-1）',
    open_qfq       DECIMAL(14,4) NULL COMMENT '开盘（前复权）',
    high_qfq       DECIMAL(14,4) NULL COMMENT '最高（前复权）',
    low_qfq        DECIMAL(14,4) NULL COMMENT '最低（前复权）',
    close_qfq      DECIMAL(14,4) NULL COMMENT '收盘（前复权）',
    volume_qfq     BIGINT        NULL COMMENT '成交量（前复权）',
    pct_change_qfq DECIMAL(18,10) NULL COMMENT '涨跌幅（前复权）',
    note           VARCHAR(500)  NULL COMMENT '数据备注',
    source         VARCHAR(200)  NULL COMMENT '数据来源',
    created_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_stock_daily (symbol, trade_date),
    KEY idx_stock_symbol (symbol),
    KEY idx_stock_date (trade_date),
    CONSTRAINT fk_us_stock_daily FOREIGN KEY (symbol) REFERENCES us_stocks(symbol) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------------
-- 3. OpenAI / Anthropic 融资与 IPO 事件（未上市主体无日线，仅事件）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS us_stock_events (
    id          INT PRIMARY KEY AUTO_INCREMENT,
    symbol      VARCHAR(20)   NULL COMMENT '主体代码（OPENAI/ANT）',
    entity      VARCHAR(100)  NOT NULL COMMENT '主体名（OpenAI/Anthropic）',
    event_date  DATE          NULL COMMENT '事件日期',
    event       VARCHAR(200)  NOT NULL COMMENT '事件（融资/S-1/IPO/上市首日）',
    key_value   TEXT          NULL COMMENT '关键数值',
    description TEXT          NULL COMMENT '口径/说明',
    source_name VARCHAR(100)  NULL COMMENT '来源名称',
    source_url  VARCHAR(500)  NULL COMMENT '来源链接',
    created_at  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_events_entity (entity),
    KEY idx_events_date (event_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""


def esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "''")


def lit(s: str | None) -> str:
    if s is None or s == "":
        return "NULL"
    return "'" + esc(str(s)) + "'"


def read_csv_rows(path: pathlib.Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return [row for row in reader]


def parse_date(s: str) -> str | None:
    s = (s or "").strip()
    if not s or s == "":
        return None
    # 形如 2026-11-18 或含 "2026-11-18定价；..."，取首个日期
    import re
    m = re.search(r"\d{4}-\d{2}-\d{2}", s)
    return m.group(0) if m else None


def parse_int(s: str) -> str:
    s = (s or "").strip()
    if s == "":
        return "NULL"
    try:
        return str(int(float(s)))
    except ValueError:
        return "NULL"


def parse_dec(s: str) -> str:
    s = (s or "").strip()
    if s == "":
        return "NULL"
    try:
        return str(float(s))
    except ValueError:
        return "NULL"


def build_stocks() -> list[str]:
    rows = read_csv_rows(CSV_DIR / "覆盖说明.csv")
    out: list[str] = []
    for r in rows:
        symbol = (r.get("代码") or "").strip()
        if not symbol:
            continue
        # OPENAI（无公开代码） -> OPENAI
        symbol = symbol.split("（")[0].strip()
        company = (r.get("公司") or "").strip()
        if " / " in company:
            cn, en = company.split(" / ", 1)
        else:
            cn, en = company, company
        status = (r.get("上市状态") or "").strip()
        if "未上市" in status:
            status = "未上市"
        elif "已上市" in status:
            status = "已上市"
        first = parse_date(r.get("数据起始日") or "")
        last = parse_date(r.get("最新交易日") or "")
        days = parse_int(r.get("交易日数") or "")
        note = (r.get("备注") or "").strip()
        out.append(
            "(" + ", ".join([
                lit(symbol), lit(cn), lit(en), lit(status),
                lit(first), lit(last), days if days else "NULL",
                lit(SOURCE), lit(note),
            ]) + ")"
        )
    return out


def build_daily() -> list[str]:
    out: list[str] = []
    for symbol in STOCK_FILES:
        rows = read_csv_rows(CSV_DIR / f"{symbol}.csv")
        for r in rows:
            d = (r.get("日期") or "").strip()
            if not d:
                continue
            note = (r.get("数据备注") or "").strip()
            out.append(
                "(" + ", ".join([
                    lit(symbol), lit(d),
                    parse_dec(r.get("开盘_不复权") or ""),
                    parse_dec(r.get("最高_不复权") or ""),
                    parse_dec(r.get("最低_不复权") or ""),
                    parse_dec(r.get("收盘_不复权") or ""),
                    parse_int(r.get("成交量_不复权") or ""),
                    parse_dec(r.get("涨跌幅_不复权") or ""),
                    parse_dec(r.get("开盘_前复权") or ""),
                    parse_dec(r.get("最高_前复权") or ""),
                    parse_dec(r.get("最低_前复权") or ""),
                    parse_dec(r.get("收盘_前复权") or ""),
                    parse_int(r.get("成交量_前复权") or ""),
                    parse_dec(r.get("涨跌幅_前复权") or ""),
                    lit(note), lit(SOURCE),
                ]) + ")"
            )
    return out


def build_events() -> list[str]:
    rows = read_csv_rows(CSV_DIR / "OpenAI_Anthropic核验.csv")
    out: list[str] = []
    for r in rows:
        entity = (r.get("主体") or "").strip()
        if not entity:
            continue
        symbol = "ANT" if entity == "Anthropic" else "OPENAI"
        event = (r.get("事项") or "").strip()
        date = parse_date(r.get("状态/日期") or "")
        key = (r.get("关键数值") or "").strip()
        desc = (r.get("口径/说明") or "").strip()
        src_name = (r.get("来源名称") or "").strip()
        src_url = (r.get("来源URL") or "").strip()
        out.append(
            "(" + ", ".join([
                lit(symbol), lit(entity), lit(date), lit(event),
                lit(key), lit(desc), lit(src_name), lit(src_url),
            ]) + ")"
        )
    return out


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    stocks = build_stocks()
    daily = build_daily()
    events = build_events()

    parts = [DDL.rstrip()]
    parts.append("\n-- 股票元数据（%d 条）" % len(stocks))
    parts.append(
        "INSERT INTO us_stocks "
        "(symbol, company_name_cn, company_name_en, listing_status, "
        "first_trade_date, last_trade_date, trading_days, source, note) VALUES"
    )
    parts.append(",\n".join(stocks) + ";")

    parts.append("\n-- 日线数据（%d 条）" % len(daily))
    parts.append(
        "INSERT INTO us_stock_daily "
        "(symbol, trade_date, open_price, high_price, low_price, close_price, "
        "volume, pct_change, open_qfq, high_qfq, low_qfq, close_qfq, volume_qfq, "
        "pct_change_qfq, note, source) VALUES"
    )
    parts.append(",\n".join(daily) + ";")

    parts.append("\n-- 融资/IPO 事件（%d 条）" % len(events))
    parts.append(
        "INSERT INTO us_stock_events "
        "(symbol, entity, event_date, event, key_value, description, source_name, source_url) VALUES"
    )
    parts.append(",\n".join(events) + ";")

    OUT.write_text("\n".join(parts) + "\n", encoding="utf-8")
    print(
        f"已生成 {OUT}\n"
        f"  us_stocks:      {len(stocks)} 条\n"
        f"  us_stock_daily: {len(daily)} 条\n"
        f"  us_stock_events:{len(events)} 条"
    )


if __name__ == "__main__":
    main()
