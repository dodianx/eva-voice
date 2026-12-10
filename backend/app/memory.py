"""记忆存储（SQLite 持久化版）。

GLM-Realtime 单次通话记忆只有约 2 分钟，长期记忆由我们自己管理：
通话开始时把近期对话拼成摘要注入 instructions，通话中累积双方转写落盘。
长期记忆：旧对话由 LLM 定期压缩成一份长期摘要（long_term 表），
级联模式在 cascade_session 里触发总结并把摘要注入 system prompt。
TODO: 向量检索。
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
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS long_term ("
            "user_id TEXT PRIMARY KEY, summary TEXT NOT NULL DEFAULT '', "
            "upto_id INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL DEFAULT 0)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS eva_mood ("
            "user_id TEXT PRIMARY KEY, mood TEXT NOT NULL DEFAULT '', "
            "note TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL DEFAULT 0)"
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

    async def load_long_term(self, user_id: str) -> tuple[str, int]:
        """返回 (长期摘要, 已总结到的 turn id)；没有记录时返回 ("", 0)。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT summary, upto_id FROM long_term WHERE user_id=?",
                (user_id,),
            ).fetchone()
        return (row[0], row[1]) if row else ("", 0)

    async def save_long_term(self, user_id: str, summary: str, upto_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO long_term (user_id, summary, upto_id, updated_at) "
                "VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "summary=excluded.summary, upto_id=excluded.upto_id, "
                "updated_at=excluded.updated_at",
                (user_id, summary, upto_id, time.time()),
            )
            self._conn.commit()

    async def unsummarized_turns(self, user_id: str, upto_id: int,
                                 keep_recent: int) -> list[tuple[int, str, str]]:
        """id 大于 upto_id 的轮次（时间正序），去掉最后 keep_recent 轮。

        最近 keep_recent 轮始终以原文留在短期上下文里，不进摘要，
        所以这里把它们留给短期窗口，只返回更旧的那部分。
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, role, text FROM turns WHERE user_id=? AND id>? "
                "ORDER BY id ASC",
                (user_id, upto_id),
            ).fetchall()
        if keep_recent > 0:
            rows = rows[:-keep_recent] if len(rows) > keep_recent else []
        return rows

    async def last_turn_time(self, user_id: str) -> float | None:
        """最近一轮对话的时间戳；从没聊过返回 None（给 Eva 算时间距离感）。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(ts) FROM turns WHERE user_id=?", (user_id,)
            ).fetchone()
        return row[0] if row and row[0] is not None else None

    async def load_mood(self, user_id: str) -> tuple[str, str, float] | None:
        """Eva 上次留下的心情 (mood, note, updated_at)；没有返回 None。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT mood, note, updated_at FROM eva_mood WHERE user_id=?",
                (user_id,),
            ).fetchone()
        return (row[0], row[1], row[2]) if row else None

    async def save_mood(self, user_id: str, mood: str, note: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO eva_mood (user_id, mood, note, updated_at) "
                "VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "mood=excluded.mood, note=excluded.note, "
                "updated_at=excluded.updated_at",
                (user_id, mood, note, time.time()),
            )
            self._conn.commit()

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
