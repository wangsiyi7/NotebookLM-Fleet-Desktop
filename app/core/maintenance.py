"""桌面维护。备份包含 WAL 中已提交的事务，恢复只切换到通过校验的新副本。"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sqlite3
import threading
import uuid
import zipfile
from collections import deque
from contextlib import closing
from datetime import datetime
from pathlib import Path

from ..config import get_data_dir, get_db_path

TABLES = ("accounts", "quota_snapshots", "topics", "notebooks", "tasks", "artifacts", "app_settings",
          "cloud_bridge_jobs", "cloud_bridge_items", "colab_jobs", "browser_bridges", "studio_batches")
_EVENTS: deque[dict] = deque(maxlen=350)
_EVENT_LOCK = threading.Lock()
_FILES = threading.RLock()
_BACKUP = re.compile(r"fleet_\d{8}_\d{6}_[0-9a-f]{12}\.db")


def log_event(operation: str, status: int, ms: int = 0) -> None:
    # 仅记录由应用提供的路由模板或内部事件名。绝不写请求地址、查询串、请求体及上游返回。
    if not re.fullmatch(r"[\w /{}.-]{1,150}", operation):
        operation = "请求"
    with _EVENT_LOCK:
        _EVENTS.appendleft({"time": datetime.now().isoformat(timespec="seconds"), "operation": operation,
                            "status": int(status), "ms": int(ms)})


def events(limit: int = 100) -> list[dict]:
    with _EVENT_LOCK:
        return list(_EVENTS)[:limit]


def directory(name: str) -> Path:
    root = get_data_dir().resolve()
    folder = (root / name).resolve()
    if folder.parent != root or (os.name == "nt" and folder.drive.lower() != "d:"):
        raise ValueError("维护目录路径无效")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def allocate(folder: str, prefix: str, suffix: str) -> Path:
    base = directory(folder)
    path = (base / f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:12]}{suffix}").resolve()
    if path.parent != base or path.exists():
        raise ValueError("输出文件路径无效")
    return path


def digest(path: Path) -> str:
    with path.open("rb") as reader:
        return hashlib.file_digest(reader, "sha256").hexdigest()


def _read(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=20)


def _validate(path: Path) -> None:
    with closing(_read(path)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("SQLite 完整性检查失败")
        existing = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not set(TABLES[:7]).issubset(existing):
            raise ValueError("不是有效的 Fleet 备份")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("备份中存在失效的外键关联")


def _copy(source: Path, target: Path) -> None:
    if source.resolve() == target.resolve() or target.exists():
        raise ValueError("禁止覆盖既有数据库")
    with closing(_read(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst, pages=256, sleep=0.05)
        dst.execute("PRAGMA journal_mode=DELETE")
    _validate(target)


def _list() -> list[dict]:
    base = directory("backups")
    return [{"name": f.name, "bytes": f.stat().st_size, "created_at":
             datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds")}
            for f in sorted(base.glob("fleet_*.db"), reverse=True)
            if _BACKUP.fullmatch(f.name) and f.is_file() and f.resolve().parent == base and not f.is_symlink()]


def health() -> dict:
    path = get_db_path().resolve()
    wal = Path(str(path) + "-wal")
    with closing(_read(path)) as db:
        counts = {key: db.execute(f"SELECT count(*) FROM {key}").fetchone()[0] for key in TABLES}
        integrity = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        links = db.execute("PRAGMA foreign_key_check").fetchone() is None
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
    pending = get_data_dir() / "restore.pending.json"
    return {
        "database": str(path), "bytes": path.stat().st_size,
        "wal_bytes": wal.stat().st_size if wal.exists() else 0, "mode": mode,
        "quick_check": integrity, "foreign_keys_ok": links, "tables": counts,
        "backups": _list(), "pending_restore": pending.is_file(),
        "restored": path.parent.name == "restored",
    }


def backup() -> dict:
    with _FILES:
        target = allocate("backups", "fleet", ".db")
        scratch = target.with_suffix(".part")
        _copy(get_db_path().resolve(), scratch)
        scratch.rename(target)
        return {"name": target.name, "path": str(target), "bytes": target.stat().st_size, "sha256": digest(target)}


def _marker(kind: str, value: dict) -> None:
    root = get_data_dir().resolve()
    file = root / f"restore.{kind}.json"
    temp = root / f".restore-{uuid.uuid4().hex}.tmp"
    if file.resolve().parent != root:
        raise ValueError("配置文件路径无效")
    with temp.open("x", encoding="utf-8") as fp:
        json.dump(value, fp)
        fp.flush()
        os.fsync(fp.fileno())
    temp.replace(file)


def _checked_backup(name: str) -> Path:
    if not _BACKUP.fullmatch(name):
        raise ValueError("备份名称无效")
    root = directory("backups")
    path = root / name
    if not path.is_file() or path.is_symlink() or path.resolve().parent != root:
        raise ValueError("找不到此本地备份")
    return path


def stage_restore(name: str, checksum: str = "") -> dict:
    with _FILES:
        source = _checked_backup(name)
        _validate(source)
        sha = digest(source)
        with closing(_read(source)) as db:
            counts = {key: db.execute(f"SELECT count(*) FROM {key}").fetchone()[0]
                      for key in ("accounts", "notebooks", "tasks")}
        if checksum:
            if sha != checksum:
                raise ValueError("备份在预览后发生了变化，请重新核对")
            with closing(_read(get_db_path().resolve())) as active:
                if active.execute("SELECT 1 FROM tasks WHERE status='running' LIMIT 1").fetchone():
                    raise ValueError("当前有任务在派发，完成后再安排恢复")
            _marker("pending", {"name": name, "sha256": sha})
        return {"name": name, "sha256": sha, "counts": counts, "pending": bool(checksum)}


def cancel_restore() -> None:
    with _FILES:
        marker = get_data_dir() / "restore.pending.json"
        if marker.resolve().parent == get_data_dir().resolve():
            marker.unlink(missing_ok=True)


def _prepare_next() -> Path | None:
    marker = get_data_dir() / "restore.pending.json"
    if not marker.exists():
        return None
    data = json.loads(marker.read_text(encoding="utf-8"))
    source = _checked_backup(data["name"])
    if digest(source) != data["sha256"]:
        raise ValueError("待恢复文件校验失败")
    target = allocate("restored", "restored", ".db")
    _copy(source, target)
    # 备份是历史状态。恢复时不重放其中的生成请求或传输作业。
    with closing(sqlite3.connect(target)) as db:
        db.execute("""UPDATE tasks SET status='canceled', error_msg='恢复的历史任务不会自动重发'
                      WHERE status IN ('pending','waiting_quota','running')""")
        db.execute("UPDATE app_settings SET value='' WHERE key='cookie_heartbeat_token'")
        db.execute("UPDATE accounts SET nlm_auth_status='unauthenticated',official_oauth_status='not_configured'")
        db.execute("UPDATE cloud_bridge_jobs SET status='failed',error_message='历史备份，未恢复传输' "
                   "WHERE status IN ('queued','scanning','running')")
        db.execute("DELETE FROM browser_bridges")
        db.commit()
    return target


async def activate_pending() -> str | None:
    import asyncio
    from ..db import init_db
    try:
        target = await asyncio.to_thread(_prepare_next)
        if not target:
            return None
        await init_db(db_path=target)
        await asyncio.to_thread(_validate, target)
        _marker("active", {"name": target.name})
        cancel_restore()
        log_event("切换到已校验的恢复副本", 200)
        return "已从备份切换到独立副本，原数据库保留，请重新核对账号"
    except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
        log_event("备份恢复检查未通过", 409)
        return "恢复检查未通过，已继续使用原库，请核对或撤销待恢复项"


def diagnostics(version: str) -> dict:
    state = health()
    report = {k: state[k] for k in ("bytes", "wal_bytes", "mode", "quick_check", "foreign_keys_ok", "tables")}
    report.update(version=version, python=platform.python_version(), arch=platform.machine(),
                  system=platform.system(), timestamp=datetime.now().isoformat(timespec="seconds"))
    target = allocate("diagnostics", "fleet-diagnostics", ".zip")
    with zipfile.ZipFile(target, mode="x", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("health.json", json.dumps(report, indent=2, ensure_ascii=False))
        archive.writestr("operations.json", json.dumps(events(300), indent=2, ensure_ascii=False))
    return {"path": str(target), "bytes": target.stat().st_size, "sha256": digest(target)}
