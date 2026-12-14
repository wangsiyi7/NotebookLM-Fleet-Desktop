"""软件按键协议 v1。只接受本地预设，设备不能传入任意指令或选择执行账号。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from time import time

_PRESET = "library.summary"
_COUNTS = ("accounts", "notebooks", "documents", "collections")
_PENDING_SECONDS = 60


def _event_id(event: dict) -> str:
    if (
        type(event) is not dict or set(event) != {"v", "event_id", "preset"}
        or type(event["v"]) is not int or event["v"] != 1
        or type(event["preset"]) is not str or event["preset"] != _PRESET
        or type(event["event_id"]) is not str
        or not re.fullmatch("[a-f0-9]{32}", event["event_id"])
    ):
        raise ValueError("按键事件必须使用 v1、32 位小写十六进制编号和 library.summary 预设")
    return event["event_id"]


def _counts(data: dict) -> dict[str, int]:
    if type(data) is not dict:
        raise ValueError("统计结果无效")
    result = {}
    for key in _COUNTS:
        value = data.get(key)
        if type(value) is not int or not 0 <= value < 2**63:
            raise ValueError("统计数量无效")
        result[key] = value
    return result


def _receipt(event_id: str, status: str, replayed: bool, result: dict | None = None) -> dict:
    return {
        "v": 1, "event_id": event_id, "preset": _PRESET,
        "status": status, "replayed": replayed, "result": result,
    }


class DeviceBridge:
    """按事件编号持久去重。先提交占位再执行，回调期间不占用写锁。

    同一事件只允许首次调用执行。未取得最终回执时，60 秒后重查标记为
    uncertain，不自动重跑。若原调用仍在执行，可由原调用补交最终回执。
    """

    def __init__(self, path: Path):
        if str(path) == ":memory:":
            raise ValueError("按键回执需要持久存储")
        self.path = Path(path).absolute()
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS device_receipts_v1 (
                    event_id TEXT PRIMARY KEY NOT NULL,
                    claimed_at REAL NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending','done','failed','uncertain')),
                    accounts INTEGER, notebooks INTEGER, documents INTEGER, collections INTEGER
                )
            """)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _claim(self, event_id: str) -> dict | None:
        with self._transaction() as db:
            row = db.execute("""
                SELECT status, claimed_at, accounts, notebooks, documents, collections
                FROM device_receipts_v1 WHERE event_id = ?
            """, (event_id,)).fetchone()
            now = time()
            if row is None:
                db.execute("""
                    INSERT INTO device_receipts_v1(event_id, claimed_at, status)
                    VALUES (?, ?, 'pending')
                """, (event_id, now))
                return None
            status, claimed_at, *values = row
            if status == "pending" and not 0 <= now - claimed_at < _PENDING_SECONDS:
                status = "uncertain"
                db.execute("UPDATE device_receipts_v1 SET status = ? WHERE event_id = ?",
                           (status, event_id))
            result = _counts(dict(zip(_COUNTS, values))) if status == "done" else None
            return _receipt(event_id, status, True, result)

    def dispatch(self, event: dict, summary: Callable[[], dict]) -> dict:
        event_id = _event_id(event)
        replay = self._claim(event_id)
        if replay is not None:
            return replay
        try:
            result = _counts(summary())
            status = "done"
        except Exception:
            # 设备和回执库均不得收到上游异常、凭证或用户内容。
            status, result = "failed", None
        values = [(result or {}).get(key) for key in _COUNTS]
        with self._transaction() as db:
            db.execute("""
                UPDATE device_receipts_v1
                SET status = ?, accounts = ?, notebooks = ?, documents = ?, collections = ?
                WHERE event_id = ?
            """, (status, *values, event_id))
        return _receipt(event_id, status, False, result)
