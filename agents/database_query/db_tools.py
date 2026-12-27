"""
PostgreSQL 数据库查询工具模块

封装数据库查询助手使用的三个 LangChain 工具：
list_sql_tables 用于发现真实表名，get_table_data 用于预览字段和样例数据，
execute_sql_query 用于在确认结构后执行自定义查询。
"""

import logging
import os

from dotenv import load_dotenv
from langchain_core.tools import tool
import psycopg

from shared.monitor import monitor

logger = logging.getLogger(__name__)

load_dotenv()


# 集中读取数据库配置，后续三个工具都复用这份连接参数
def get_db_config():
    """
    从环境变量读取 PostgreSQL 连接配置

    所有数据库工具都通过此函数拿到同一份连接参数，避免每个工具重复读取环境变量
    :return: psycopg.connect 可直接使用的连接参数
    """
    config = {
        "host": os.getenv("POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER"),
        "password": os.getenv("POSTGRES_PASSWORD"),
        "dbname": os.getenv("POSTGRES_DB"),
        "autocommit": True,
        # 避免数据库不可达时 connect 无限阻塞，导致 A2A 整条链路假死
        "connect_timeout": int(os.getenv("POSTGRES_CONNECTION_TIMEOUT", "10")),
    }

    # 去掉未配置的可选项，避免把 None 传给 psycopg 造成连接参数异常
    config = {k: v for k, v in config.items() if v is not None}

    # user/password/dbname 是本教程工具能正常查询业务库的最小必要配置
    required_keys = ["user", "password", "dbname"]
    missing_keys = [k for k in required_keys if k not in config]
    if missing_keys:
        raise ValueError(f"缺失数据库核心配置：{', '.join(missing_keys)}")

    return config


@tool
def list_sql_tables() -> str:
    """
    查询当前数据库中所有可用表

    作用：让模型先识别真实可用的表名，方便后续预览表结构和编写自定义 SQL。
    :return: 有表：可用的表有：表1,表2,表3...
             没有表：没有可用的表
             出现异常：查询出现异常：异常信息
    """

    # 埋点：工具一被调用，前端可以展示当前正在查询数据库表名
    monitor.report_tool(tool_name="数据库表名查询工具：list_sql_tables", args={})
    print("\033[37m[数据库] 查询可用表…\033[0m")

    # 加载数据库连接信息
    config = get_db_config()

    try:
        # 使用 with 管理连接和游标，查询结束后自动释放数据库资源
        with psycopg.connect(**config) as conn:
            with conn.cursor() as cursor:
                sql = (
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' ORDER BY tablename"
                )
                cursor.execute(sql)

                # 返回形如：[("model_releases",), ("nasdaq_index",), ("us_stock_daily",)]
                tables = cursor.fetchall()
                if not tables:
                    return "没有可用的表"

                # 取每个元组的第一个元素，拼成模型容易阅读的表名列表
                table_names = [table[0] for table in tables]
                return f"可用的表有：{', '.join(table_names)}"
    except psycopg.Error as e:
        return f"查询出现异常：{str(e)}"


@tool
def get_table_data(table_name) -> str:
    """
    查询指定表的前 100 行数据

    当前工具调用之前，应先调用 list_sql_tables 完成表名校验。
    此工具的作用：
    1. 完成单表样例数据查询
    2. 为多表查询提供表结构信息和数据格式参考
    :param table_name: 表名
    :return: CSV 格式数据
             1. 第一行是列信息，列之间使用英文逗号分隔
             2. 第二行开始是表数据，值之间也使用英文逗号分隔
             3. 行和行之间使用 \n 分隔
             4. 至多查询 100 条表数据
             例如：
                id,name,age\n -> 列头
                1,张三,18\n
                1,张三,18\n
                1,张三,18\n -> 至多查询 100 条
    """
    # 埋点：工具二被调用，前端可以展示当前正在预览哪张表
    monitor.report_tool(
        tool_name="数据库表数据查询工具：get_table_data",
        args={"table_name": table_name},
    )
    print(f"\033[37m[数据库] 预览 {table_name}…\033[0m")

    # 获取数据库参数
    config = get_db_config()

    try:
        with psycopg.connect(**config) as conn:
            with conn.cursor() as cursor:
                sql = f"SELECT * FROM {table_name} LIMIT 100"
                cursor.execute(sql)

                description = cursor.description
                if not description:
                    return f"数据表 {table_name} 暂无数据。"

                columns = [desc[0] for desc in description]
                rows = cursor.fetchall()
                results = [",".join(map(str, row)) for row in rows]

                header_str = ",".join(columns)
                data_str = "\n".join(results)
                return f"{header_str}\n{data_str}"
    except psycopg.Error as e:
        return f"查询出现异常：{str(e)}"


@tool
def execute_sql_query(query) -> str:
    """
    执行自定义 SQL 查询

    切记：执行之前，需要通过 list_sql_tables 明确真实表名，
    再通过 get_table_data 明确表结构和数据格式。
    适合多表关联、筛选、聚合、排序等复杂查询。
    :param query: 要执行的自定义 SQL 语句
    :return: CSV 格式数据
             1. 第一行是列信息，列之间使用英文逗号分隔
             2. 第二行开始是表数据，值之间也使用英文逗号分隔
             3. 行和行之间使用 \n 分隔
             例如：
                id,name,age\n -> 列头
                1,张三,18\n
                1,张三,18\n
    """
    if len(query) > 120:
        query_suffix = "…"
    else:
        query_suffix = ""
    print(f"\033[37m[数据库] 执行 SQL: {query[:120]}{query_suffix}\033[0m")
    monitor.report_tool(
        tool_name="数据库表数据查询工具：execute_sql_query", args={"query": query}
    )

    # 获取数据库参数
    config = get_db_config()

    try:
        with psycopg.connect(**config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query)

                description = cursor.description
                if not description:
                    return f"执行自定义 SQL 语句没有查询结果，SQL 为：{query}"
                columns = [desc[0] for desc in description]
                rows = cursor.fetchall()
                results = [",".join(map(str, row)) for row in rows]

                header_str = ",".join(columns)
                data_str = "\n".join(results)
                return f"{header_str}\n{data_str}"
    except psycopg.Error as e:
        return f"查询出现异常：{str(e)}"


def get_schema() -> str:
    """读取 public 下所有表的列结构，供 SQL 生成 prompt 使用。"""
    config = get_db_config()
    with psycopg.connect(**config) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position"
            )
            rows = cursor.fetchall()
    tables: dict[str, list[str]] = {}
    for table_name, column_name, data_type in rows:
        tables.setdefault(table_name, []).append(f"{column_name} {data_type}")
    return "\n".join(f"- {name}({', '.join(cols)})" for name, cols in tables.items())


def fetch_rows(sql: str) -> tuple[list[str], list[tuple]]:
    """执行 SQL 并返回 (列名列表, 数据行)；异常由调用方处理。"""
    config = get_db_config()
    with psycopg.connect(**config) as conn:
        with conn.cursor() as cursor:
            cursor.execute(sql)
            if not cursor.description:
                return [], []
            columns = [desc[0] for desc in cursor.description]
            return columns, cursor.fetchall()


if __name__ == "__main__":
    # 本地调试入口：直接运行本文件可验证 .env 中的 PostgreSQL 连接配置是否可用
    print(
        execute_sql_query.invoke(
            {
                "query": "SELECT symbol, trade_date, close_price, pct_change FROM us_stock_daily WHERE symbol='NVDA' ORDER BY trade_date DESC LIMIT 10"
            }
        )
    )
