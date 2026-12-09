"""记忆存储（SQLite 持久化版）。

GLM-Realtime 单次通话记忆只有约 2 分钟，长期记忆由我们自己管理：
通话开始时把近期对话拼成摘要注入 instructions，通话中累积双方转写落盘。
TODO: 摘要生成（定期用 LLM 把旧对话压缩成长期摘要）与向量检索。
"""
import os
import sqlite3
import threading
import time

DB_PATH = os.environ.get("MEMORY_DB", "data/memory.db")
MAX_TURNS_IN_SUMMARY = 20


class MemoryStore:
    def __init__(self, db_path: str = DB_PATH) -> None:
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS turns ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, role TEXT, "
            "text TEXT, ts REAL)"
        )
        self._conn.commit()

    async def load_summary(self, user_id: str) -> str:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, text FROM turns WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, MAX_TURNS_IN_SUMMARY),
            ).fetchall()
        rows.reverse()
        return "\n".join(f"{role}: {text}" for role, text in rows)

    async def load_history(self, user_id: str, limit: int = 10) -> list[dict]:
        """级联模式用：返回最近若干轮的结构化对话历史（时间正序）。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, text FROM turns WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, limit * 2),
            ).fetchall()
        rows.reverse()
        return [{"role": role, "content": text} for role, text in rows]

    async def save_turn(self, user_id: str, role: str, text: str) -> None:
        if not text.strip():
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO turns (user_id, role, text, ts) VALUES (?,?,?,?)",
                (user_id, role, text, time.time()),
            )
            self._conn.commit()


memory_store = MemoryStore()
