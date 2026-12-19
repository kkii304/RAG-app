"""幂等补齐数据库表结构（修复 V1.2 新表缺失导致的问答失败）。

背景
----
2026-12-19 排查发现：生产 supabase 库缺少 V1.2 新增的 5 张表
（qa_queries / qa_events / message_feedback / badcase_queue / prompt_registry）。
提问时 record_qa_query 往 qa_queries 插入抛 "relation does not exist"，
流式问答被前端误判为"回答生成失败"并删除答案 —— 表现为"提问后没有回答"。

本脚本复用应用 SCHEMA 中的全部 DDL（都是 CREATE TABLE/INDEX IF NOT EXISTS），
逐条执行、每条自动重试：已存在的表不受影响，只补齐缺失的表；中途网络中断也不会
让已成功的语句回滚，重跑可幂等续上。专门针对 supabase pooler 多节点网络抖动。

用法
----
    # 使用 .env 里的 DATABASE_URL（生产 supabase）
    .venv/Scripts/python.exe scripts/ensure_schema.py

    # 或显式指定连接串
    .venv/Scripts/python.exe scripts/ensure_schema.py --database-url "postgresql://..."

    # 只检查不修改
    .venv/Scripts/python.exe scripts/ensure_schema.py --check
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

from app.db import Database, SCHEMA

EXPECTED_TABLES = (
    "users",
    "sessions",
    "workspaces",
    "workspace_members",
    "knowledge_bases",
    "documents",
    "chunks",
    "audit_events",
    "jobs",
    "topics",
    "conversations",
    "messages",
    "workspace_model_configs",
    "workspace_quotas",
    # V1.2 新表
    "message_feedback",
    "qa_queries",
    "qa_events",
    "badcase_queue",
    "prompt_registry",
)

CONNECT_TIMEOUT = 15
MAX_RETRIES = 5
RETRY_BACKOFF = 3


def _existing_tables(db: Database, database_url: str) -> set[str]:
    from psycopg.rows import dict_row

    if db.is_postgres:
        conn = _connect_with_retry(database_url)
        try:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public'"
                )
                return {r["table_name"] for r in cur.fetchall()}
        finally:
            conn.close()
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        return {r["name"] for r in rows}


def _schema_statements() -> list[str]:
    """把 SCHEMA 拆成一条条 DDL（纯 CREATE TABLE/INDEX，无函数体）。"""
    return [s.strip() for s in SCHEMA.split(";") if s.strip()]


def _clear_db_proxy() -> None:
    """清除 HTTP 代理：psycopg 走原生 TCP，不经过 HTTP 代理，否则连接会被代理拦截超时。"""
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        os.environ.pop(key, None)


def _connect_with_retry(database_url: str):
    """直连 psycopg，带 connect_timeout；对 pooler 节点抖动做重试。"""
    import psycopg

    _clear_db_proxy()
    last_exc = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return psycopg.connect(
                database_url,
                connect_timeout=CONNECT_TIMEOUT,
                autocommit=True,
            )
        except Exception as exc:
            last_exc = exc
            print(f"  连接失败（第 {attempt}/{MAX_RETRIES} 次）：{str(exc).splitlines()[0]}")
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF)
    raise RuntimeError(f"数据库连接失败（已重试 {MAX_RETRIES} 次）：{last_exc}")


def _ensure_postgres(database_url: str) -> None:
    statements = _schema_statements()
    print(f"共 {len(statements)} 条 DDL，逐条执行（幂等，带重试）...")
    conn = _connect_with_retry(database_url)
    applied = 0
    failed: list[str] = []
    try:
        with conn.cursor() as cur:
            for index, stmt in enumerate(statements, 1):
                ok = False
                for attempt in range(1, MAX_RETRIES + 1):
                    try:
                        cur.execute(stmt, prepare=False)
                        ok = True
                        applied += 1
                        break
                    except Exception as exc:
                        # 连接被重置后需要重连
                        head = str(exc).splitlines()[0]
                        print(f"  [{index}/{len(statements)}] 失败（{attempt}/{MAX_RETRIES}）：{head}")
                        if attempt < MAX_RETRIES:
                            time.sleep(RETRY_BACKOFF)
                            try:
                                conn.close()
                            except Exception:
                                pass
                            conn = _connect_with_retry(database_url)
                            cur = conn.cursor()
                if not ok:
                    failed.append(stmt[:60])
                if index % 5 == 0 or index == len(statements):
                    print(f"  进度 {index}/{len(statements)}，成功 {applied}，失败 {len(failed)}")
    finally:
        try:
            conn.close()
        except Exception:
            pass
    if failed:
        print("以下 DDL 最终失败：" + " | ".join(failed))
        raise RuntimeError(f"{len(failed)} 条 DDL 执行失败")


def main() -> int:
    parser = argparse.ArgumentParser(description="幂等补齐数据库表结构")
    parser.add_argument("--database-url", default="", help="数据库连接串；留空则读 .env")
    parser.add_argument("--check", action="store_true", help="只检查缺失表，不修改")
    args = parser.parse_args()

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    database_url = args.database_url or os.getenv("DATABASE_URL", "") or os.getenv("DB_PATH", "")
    if not database_url:
        print("错误：未提供数据库地址（--database-url 或 .env 的 DATABASE_URL）")
        return 2

    db = Database(database_url)
    try:
        before = _existing_tables(db, database_url)
    except Exception as exc:
        print(f"无法连接数据库，无法检查表结构：{exc}")
        return 3
    missing = [t for t in EXPECTED_TABLES if t not in before]
    print(f"目标库：{'PostgreSQL' if db.is_postgres else 'SQLite'}")
    print(f"检查 {len(EXPECTED_TABLES)} 张表，缺失 {len(missing)} 张：" + (", ".join(missing) or "无"))

    if args.check:
        return 1 if missing else 0

    if not missing:
        print("表结构完整，无需修改。")
        return 0

    print("执行幂等 SCHEMA 迁移（带网络重试）...")
    if db.is_postgres:
        _ensure_postgres(database_url)
    else:
        db.initialize()

    after = _existing_tables(db, database_url)
    still_missing = [t for t in EXPECTED_TABLES if t not in after]
    if still_missing:
        print("仍缺失：" + ", ".join(still_missing))
        return 1
    print("完成：所有表已就绪。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
