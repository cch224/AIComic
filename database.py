"""
数据库模块
- SQLite + WAL 模式
- 自动建表 & 字段迁移
- 上下文管理器自动关闭连接
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_PATH = str(Path(__file__).parent / "history.db")


def get_db_conn() -> sqlite3.Connection:
    """创建数据库连接（autocommit + WAL 模式）"""
    conn = sqlite3.connect(DB_PATH, isolation_level=None)  # autocommit
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """初始化数据库表结构"""
    conn = get_db_conn()
    c = conn.cursor()

    # 主表：故事创作记录
    c.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            keywords TEXT NOT NULL,
            extra_instructions TEXT DEFAULT '',
            outline_data TEXT DEFAULT '',
            outline_title TEXT DEFAULT '',
            full_story TEXT DEFAULT '',
            full_story_title TEXT DEFAULT '',
            storyboard_data TEXT DEFAULT '',
            storyboard_input TEXT DEFAULT '',
            storyboard_splits TEXT DEFAULT '',
            character_images TEXT DEFAULT '[]',
            novel_title TEXT DEFAULT '',
            novel_synopsis TEXT DEFAULT '',
            novel_preview TEXT DEFAULT '',
            novel_preview_chapters TEXT DEFAULT '[]',
            novel_full TEXT DEFAULT '',
            novel_full_chapters TEXT DEFAULT '[]',
            cover_data TEXT DEFAULT '',
            poster_data TEXT DEFAULT '',
            status TEXT DEFAULT 'outline_pending',
            error_message TEXT DEFAULT ''
        )
    """)

    # 字段迁移（兼容旧版本）
    migrations = [
        ("runs", "status", "TEXT DEFAULT 'outline_pending'"),
        ("runs", "error_message", "TEXT DEFAULT ''"),
        ("runs", "updated_at", "TEXT DEFAULT CURRENT_TIMESTAMP"),
        ("runs", "storyboard_input", "TEXT DEFAULT ''"),
        ("runs", "storyboard_splits", "TEXT DEFAULT ''"),
        ("runs", "character_images", "TEXT DEFAULT '[]'"),
        ("runs", "outline_data", "TEXT DEFAULT ''"),
        ("runs", "outline_title", "TEXT DEFAULT ''"),
        ("runs", "full_story", "TEXT DEFAULT ''"),
        ("runs", "full_story_title", "TEXT DEFAULT ''"),
        ("runs", "storyboard_data", "TEXT DEFAULT ''"),
    ]
    for table, col, col_def in migrations:
        _add_col(c, table, col, col_def)

    conn.close()

    # 场景对话表
    conn2 = get_db_conn()
    conn2.execute("""
        CREATE TABLE IF NOT EXISTS scene_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL DEFAULT 'default',
            role TEXT NOT NULL,
            content TEXT DEFAULT '',
            image_url TEXT DEFAULT '',
            prompt TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn2.close()


def _add_col(cursor: sqlite3.Cursor, table: str, col: str, col_def: str):
    """安全添加列（已存在则跳过）"""
    try:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
    except sqlite3.OperationalError:
        pass


@contextmanager
def get_db():
    """数据库上下文管理器，自动关闭连接"""
    conn = get_db_conn()
    try:
        yield conn
    finally:
        conn.close()
