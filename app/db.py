"""SQLite 持久层：连接、建表、十进制迁移、事务助手。"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from .decimal_math import decimal_text, to_decimal

# 新库把所有额度/用量按录入十进制值以 TEXT 保存，避免 SQLite REAL/float 误差。
# 名称和接口字段不变；旧 REAL 库由 init_db 无损迁移为 TEXT。
SCHEMA_STATEMENTS = [
    """
CREATE TABLE IF NOT EXISTS exhibits (
    code        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    daily_quota TEXT NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS sessions (
    day         TEXT NOT NULL,
    code        TEXT NOT NULL,
    seq         INTEGER NOT NULL CHECK (seq BETWEEN 1 AND 18),
    mandatory   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (day, code),
    UNIQUE (day, seq)
)
""",
    """
CREATE TABLE IF NOT EXISTS session_estimates (
    day          TEXT NOT NULL,
    session_code TEXT NOT NULL,
    exhibit_code TEXT NOT NULL REFERENCES exhibits(code),
    amount       TEXT NOT NULL,
    PRIMARY KEY (day, session_code, exhibit_code),
    FOREIGN KEY (day, session_code) REFERENCES sessions(day, code)
)
""",
    """
CREATE TABLE IF NOT EXISTS lighting_records (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    day          TEXT NOT NULL,
    session_code TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('estimated', 'actual')),
    note         TEXT,
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL,
    FOREIGN KEY (day, session_code) REFERENCES sessions(day, code)
)
""",
    """
CREATE UNIQUE INDEX IF NOT EXISTS one_active_record_per_session
    ON lighting_records(day, session_code) WHERE active = 1
""",
    """
CREATE TABLE IF NOT EXISTS record_amounts (
    record_id    INTEGER NOT NULL REFERENCES lighting_records(id),
    exhibit_code TEXT NOT NULL REFERENCES exhibits(code),
    amount       TEXT NOT NULL,
    PRIMARY KEY (record_id, exhibit_code)
)
""",
    """
CREATE TABLE IF NOT EXISTS plans (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    day        TEXT NOT NULL,
    status     TEXT NOT NULL CHECK (status IN ('active', 'superseded', 'withdrawn')),
    reason     TEXT,
    created_at TEXT NOT NULL
)
""",
    """
CREATE UNIQUE INDEX IF NOT EXISTS one_active_plan_per_day
    ON plans(day) WHERE status = 'active'
""",
    """
CREATE TABLE IF NOT EXISTS plan_items (
    plan_id      INTEGER NOT NULL REFERENCES plans(id),
    session_code TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('mandatory', 'optional')),
    PRIMARY KEY (plan_id, session_code)
)
""",
]

SCHEMA = ";\n".join(SCHEMA_STATEMENTS) + ";\n"

AMOUNT_COLUMNS: dict[str, set[str]] = {
    "exhibits": {"daily_quota"},
    "session_estimates": {"amount"},
    "record_amounts": {"amount"},
}


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        ).fetchone()
        is not None
    )


def _column_type(conn: sqlite3.Connection, table: str, column: str) -> str:
    for row in conn.execute(f"PRAGMA table_info({table})"):
        if row["name"] == column:
            return (row["type"] or "").upper()
    return ""


def _needs_decimal_migration(conn: sqlite3.Connection) -> bool:
    """旧版本三张金额表使用 REAL；检测到后重建为 TEXT。"""
    for table, columns in AMOUNT_COLUMNS.items():
        if not _table_exists(conn, table):
            continue
        for column in columns:
            column_type = _column_type(conn, table, column)
            # 本项目历史 schema 为 REAL；也兼容 FLOAT/NUMERIC/未声明类型的旧库。
            # 已迁移版本固定为 TEXT，不会重复重建。
            if column_type and column_type != "TEXT":
                return True
            if not column_type:
                return True
    return False


def _migrate_decimal_columns(conn: sqlite3.Connection) -> None:
    """在保留原库全部行、ID、计划状态的前提下迁移金额列。

    旧 REAL 经 Python float 读出后用 ``str(float)`` 转 Decimal；这正是升级前
    JSON API 可查到的最短十进制值。迁移期间关闭外键并打开 legacy_alter_table，
    使子表外键仍指向原表名，这是 SQLite 推荐的表重建注意事项。
    """
    conn.rollback()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("PRAGMA legacy_alter_table = ON")
    try:
        conn.execute("BEGIN IMMEDIATE")
        legacy_names: dict[str, str] = {}

        for table in AMOUNT_COLUMNS:
            if _table_exists(conn, table):
                legacy = f"__legacy_{table}_decimal"
                # 若上次迁移异常留下同名表，说明没有完成提交；正常情况下不会存在。
                conn.execute(f"DROP TABLE IF EXISTS {legacy}")
                conn.execute(f"ALTER TABLE {table} RENAME TO {legacy}")
                legacy_names[table] = legacy

        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)

        for table, legacy in legacy_names.items():
            old_columns = [
                row["name"] for row in conn.execute(f"PRAGMA table_info({legacy})")
            ]
            new_columns = [
                row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
            ]
            columns = [c for c in old_columns if c in new_columns]
            rows = conn.execute(f"SELECT * FROM {legacy}").fetchall()
            for row in rows:
                values = []
                for column in columns:
                    value = row[column]
                    if column in AMOUNT_COLUMNS[table] and value is not None:
                        # 旧 REAL/float：to_decimal 使用 repr(float)，与旧 API 一致。
                        value = decimal_text(to_decimal(value))
                    values.append(value)
                placeholders = ",".join("?" for _ in columns)
                conn.execute(
                    f"INSERT INTO {table} ({','.join(columns)}) "
                    f"VALUES ({placeholders})",
                    values,
                )
            conn.execute(f"DROP TABLE {legacy}")

        issues = conn.execute("PRAGMA foreign_key_check").fetchall()
        if issues:
            raise sqlite3.IntegrityError(f"十进制迁移后外键检查失败: {issues!r}")

        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("PRAGMA foreign_keys = ON")


def init_db(conn: sqlite3.Connection) -> None:
    if _needs_decimal_migration(conn):
        _migrate_decimal_columns(conn)
        return

    for statement in SCHEMA_STATEMENTS:
        conn.execute(statement)
    conn.execute("PRAGMA user_version = 1")
    conn.commit()


@contextmanager
def tx(conn: sqlite3.Connection):
    """记账与重排在同一事务内提交，任一步失败整体回滚。"""
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
