"""
会话持久化存储模块 (Conversation Persistence Store)

功能：
1. 管理对话元数据（标题、时间、消息计数等）
2. 持久化用户/AI 消息，支持前端刷新后恢复聊天记录
3. 使用 SQLite 单文件存储，无需额外数据库服务

数据库文件：memory/conversations.db

表结构：
  - conversations: 对话元数据
  - messages:      消息记录（JSON 序列化 logs/files）
"""

import sqlite3
import json
import time
from pathlib import Path
from typing import Optional, List, Dict, Any

# =====================================================================
# 模块级数据库连接
# =====================================================================
_conn: Optional[sqlite3.Connection] = None
_db_path: Optional[str] = None


def init_db(db_path: str):
    """初始化数据库连接并创建表结构（幂等，重复调用安全）"""
    global _conn, _db_path
    _db_path = db_path

    _conn = sqlite3.connect(db_path, check_same_thread=False)
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA wal_autocheckpoint=100")  # 每 100 页自动 checkpoint，避免 WAL 无限增长
    _conn.execute("PRAGMA foreign_keys=ON")

    _conn.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
            thread_id    TEXT PRIMARY KEY,
            title        TEXT DEFAULT '新对话',
            created_at   TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            updated_at   TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            message_count INTEGER DEFAULT 0,
            session_dir  TEXT
        );

        CREATE TABLE IF NOT EXISTS messages (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id  TEXT NOT NULL,
            role       TEXT NOT NULL CHECK(role IN ('user', 'ai', 'system')),
            content    TEXT NOT NULL DEFAULT '',
            logs       TEXT,
            files      TEXT,
            timestamp  REAL NOT NULL,
            FOREIGN KEY (thread_id) REFERENCES conversations(thread_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id);
    """)
    _conn.commit()
    print(f"[ConversationStore] 数据库已初始化: {db_path}")


def _get_conn() -> sqlite3.Connection:
    """获取数据库连接，若未初始化则自动初始化默认路径"""
    global _conn
    if _conn is None:
        # 自动推断默认路径
        default_path = str(Path(__file__).resolve().parent / "conversations.db")
        init_db(default_path)
    return _conn


# =====================================================================
# Conversation CRUD
# =====================================================================

def create_conversation(thread_id: str, title: str = "新对话", session_dir: str = None):
    """创建新对话记录（如果已存在则忽略）"""
    conn = _get_conn()
    conn.execute(
        """INSERT OR IGNORE INTO conversations (thread_id, title, session_dir)
           VALUES (?, ?, ?)""",
        (thread_id, title, session_dir)
    )
    conn.commit()


def get_conversation(thread_id: str) -> Optional[Dict[str, Any]]:
    """获取单个对话的元数据"""
    conn = _get_conn()
    row = conn.execute(
        """SELECT thread_id, title, created_at, updated_at, message_count, session_dir
           FROM conversations WHERE thread_id = ?""",
        (thread_id,)
    ).fetchone()
    if row is None:
        return None
    return {
        "thread_id": row[0],
        "title": row[1],
        "created_at": row[2],
        "updated_at": row[3],
        "message_count": row[4],
        "session_dir": row[5],
    }


def list_conversations() -> List[Dict[str, Any]]:
    """列出所有对话，按更新时间倒序"""
    conn = _get_conn()
    rows = conn.execute(
        """SELECT thread_id, title, created_at, updated_at, message_count
           FROM conversations
           ORDER BY updated_at DESC"""
    ).fetchall()
    return [
        {
            "thread_id": r[0],
            "title": r[1],
            "created_at": r[2],
            "updated_at": r[3],
            "message_count": r[4],
        }
        for r in rows
    ]


def delete_conversation(thread_id: str):
    """删除对话及其所有消息（CASCADE）"""
    conn = _get_conn()
    conn.execute("DELETE FROM conversations WHERE thread_id = ?", (thread_id,))
    conn.commit()


def update_conversation_title(thread_id: str, title: str):
    """更新对话标题"""
    conn = _get_conn()
    conn.execute(
        "UPDATE conversations SET title = ?, updated_at = datetime('now', 'localtime') WHERE thread_id = ?",
        (title, thread_id)
    )
    conn.commit()


def update_conversation_session_dir(thread_id: str, session_dir: str):
    """更新对话的 session 输出目录"""
    conn = _get_conn()
    conn.execute(
        "UPDATE conversations SET session_dir = ?, updated_at = datetime('now', 'localtime') WHERE thread_id = ?",
        (session_dir, thread_id)
    )
    conn.commit()


def touch_conversation(thread_id: str):
    """更新对话的 updated_at 时间戳"""
    conn = _get_conn()
    conn.execute(
        "UPDATE conversations SET updated_at = datetime('now', 'localtime') WHERE thread_id = ?",
        (thread_id,)
    )
    conn.commit()


def increment_message_count(thread_id: str):
    """递增消息计数"""
    conn = _get_conn()
    conn.execute(
        "UPDATE conversations SET message_count = message_count + 1, updated_at = datetime('now', 'localtime') WHERE thread_id = ?",
        (thread_id,)
    )
    conn.commit()


# =====================================================================
# Message CRUD
# =====================================================================

def save_message(
    thread_id: str,
    role: str,
    content: str,
    logs: List[Dict] = None,
    files: List[Dict] = None,
    timestamp: float = None
):
    """保存一条消息到数据库"""
    conn = _get_conn()
    ts = timestamp if timestamp is not None else time.time()
    logs_json = json.dumps(logs, ensure_ascii=False) if logs else None
    files_json = json.dumps(files, ensure_ascii=False) if files else None

    conn.execute(
        """INSERT INTO messages (thread_id, role, content, logs, files, timestamp)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (thread_id, role, content, logs_json, files_json, ts)
    )
    conn.commit()
    increment_message_count(thread_id)


def get_messages(thread_id: str) -> List[Dict[str, Any]]:
    """获取指定对话的所有消息，按时间戳升序排列"""
    conn = _get_conn()
    rows = conn.execute(
        """SELECT id, thread_id, role, content, logs, files, timestamp
           FROM messages
           WHERE thread_id = ?
           ORDER BY timestamp ASC""",
        (thread_id,)
    ).fetchall()

    messages = []
    for r in rows:
        msg = {
            "id": r[0],
            "thread_id": r[1],
            "role": r[2],
            "content": r[3],
            "timestamp": r[6],
        }
        # 反序列化 JSON 字段
        try:
            msg["logs"] = json.loads(r[4]) if r[4] else None
        except (json.JSONDecodeError, TypeError):
            msg["logs"] = None
        try:
            msg["files"] = json.loads(r[5]) if r[5] else None
        except (json.JSONDecodeError, TypeError):
            msg["files"] = None
        messages.append(msg)
    return messages


def delete_messages(thread_id: str):
    """删除指定对话的所有消息"""
    conn = _get_conn()
    conn.execute("DELETE FROM messages WHERE thread_id = ?", (thread_id,))
    conn.commit()


def checkpoint_wal():
    """强制将 WAL 数据合并回主数据库文件（TRUNCATE 模式会清空 WAL 文件）"""
    conn = _get_conn()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.commit()
