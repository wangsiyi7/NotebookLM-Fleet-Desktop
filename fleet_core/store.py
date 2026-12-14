"""一个工作区一份独立台账。业务主库、浏览器和 SDK 数据库均不由本模块打开。"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .contracts import Entry, Problem, canonical, digest, positive, string
from .prompts import DEFAULTS, validate_template

APP_ID = 0x464c5431
SCHEMA = 1
DDL = (
    "CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, "
    "sha TEXT UNIQUE NOT NULL, created INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS prompts (name TEXT NOT NULL, version INTEGER NOT NULL, template TEXT NOT NULL, "
    "template_hash TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(name,version))",
    "CREATE TABLE IF NOT EXISTS collections (name TEXT PRIMARY KEY, targets TEXT NOT NULL, revision INTEGER NOT NULL, "
    "updated INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL, "
    "created INTEGER NOT NULL, updated INTEGER NOT NULL, payload TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS runs_recent ON runs(updated DESC)",
)


class Store:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / "knowledge.sqlite3"
        if self.path.resolve() != self.path:
            raise Problem("path", "工作区内不允许使用数据库链接")
        with self.connection(write=True) as db:
            marker = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if marker != APP_ID and (marker or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()):
                raise Problem("wrong_database", "此文件不属于 Fleet Core，已停止打开", 409)
            if version > SCHEMA:
                raise Problem("newer_database", "此工作区来自较新版本，请先更新程序", 409)
            if version < SCHEMA:
                for statement in DDL:
                    db.execute(statement)
                for name, body in DEFAULTS:
                    db.execute("INSERT OR IGNORE INTO prompts VALUES(?,1,?,?,?)",
                               (name, body, digest(body), int(time.time())))
                db.execute(f"PRAGMA application_id={APP_ID}")
                db.execute(f"PRAGMA user_version={SCHEMA}")

    @contextmanager
    def connection(self, *, write: bool = False):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            else:
                db.execute("PRAGMA query_only=ON")
            yield db
            if write:
                db.commit()
        except sqlite3.OperationalError as exc:
            raise Problem("storage", "工作区暂时无法读写，请检查磁盘与其他运行实例", 503) from exc
        finally:
            db.close()  # 任何未提交写事务回滚

    def add_document(self, title: str, body: str) -> dict:
        title = string(title, "标题", 180)
        string(body, "文档", 2_000_000)  # 保留原始空格、行尾和偏移
        checksum = digest(body)
        with self.connection(write=True) as db:
            rows = db.execute("SELECT id,title FROM documents WHERE sha=?", (checksum,)).fetchone()
            if rows:
                return {"entry": rows["id"], "title": rows["title"], "sha": checksum, "reused": True}
            key = "doc-" + uuid.uuid4().hex
            db.execute("INSERT INTO documents VALUES(?,?,?,?,?)", (key, title, body, checksum, int(time.time())))
            return {"entry": key, "title": title, "sha": checksum, "reused": False}

    def documents(self) -> list[Entry]:
        with self.connection() as db:
            return [Entry(r["id"], r["id"], r["title"], "local", "本机", "local", "owner", 1)
                    for r in db.execute("SELECT id,title FROM documents ORDER BY created DESC,rowid DESC")]

    def document(self, entry: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT id AS entry,title,body,sha FROM documents WHERE id=?", (entry,)).fetchone()
            if not row:
                raise Problem("no_document", "本地资料不存在或已移除", 404)
            return dict(row)

    @staticmethod
    def _related(db, entry: str) -> tuple[list[tuple[str, list]], list[str]]:
        sets = []
        for row in db.execute("SELECT name,targets FROM collections WHERE instr(targets,?)>0", (entry,)):
            old = json.loads(row["targets"])
            keep = [s for s in old if s["entry"] != entry]
            if len(keep) != len(old):
                sets.append((row["name"], keep))
        runs = []
        for row in db.execute("SELECT id,payload FROM runs WHERE instr(payload,?)>0", (entry,)):
            data = json.loads(row["payload"])
            if any(item["entry"] == entry for item in data.get("items", [])):
                runs.append(row["id"])
        return sets, runs

    def impact(self, entry: str) -> dict:
        entry = string(entry, "资料标识", 100)
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM documents WHERE id=?", (entry,)).fetchone():
                raise Problem("no_document", "本地资料不存在", 404)
            sets, runs = self._related(db, entry)
            return {"sets": [name for name, _ in sets], "empty": [name for name, keep in sets if not keep],
                    "runs": len(runs), "fingerprint": digest(canonical([entry, sets, runs]))}

    def remove_document(self, entry: str, fingerprint: str | None = None) -> dict:
        entry = string(entry, "资料标识", 100)
        with self.connection(write=True) as db:
            if not db.execute("DELETE FROM documents WHERE id=?", (entry,)).rowcount:
                raise Problem("no_document", "本地资料不存在", 404)
            sets, runs = self._related(db, entry)
            if fingerprint is not None and fingerprint != digest(canonical([entry, sets, runs])):
                raise Problem("changed", "关联对象发生变化，请重新核对删除范围", 409)
            for name, keep in sets:
                if keep:
                    db.execute("UPDATE collections SET revision=revision+1,targets=?,updated=? WHERE name=?",
                               (canonical(keep), int(time.time()), name))
                else:
                    db.execute("DELETE FROM collections WHERE name=?", (name,))
            # 删除包含原文的混合结果，保留任务编号及幂等摘要。
            db.executemany("UPDATE runs SET state='removed',payload='{}' WHERE id=?", [(k,) for k in runs])
            return {"removed": entry, "collections": len(sets), "runs": len(runs)}

    def prompts(self) -> list[dict]:
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM prompts ORDER BY name,version DESC")]

    def prompt(self, name: str, version: int) -> dict:
        name = string(name, "模板名", 80)
        with self.connection() as db:
            row = db.execute("SELECT * FROM prompts WHERE name=? AND version=?", (name, positive(version))).fetchone()
            if not row:
                raise Problem("no_prompt", "找不到该提示词版本", 404)
            return dict(row)

    def save_prompt(self, name: str, template: str, base: int) -> dict:
        name = string(name, "模板名", 80)
        body = validate_template(template)
        with self.connection(write=True) as db:
            version = db.execute("SELECT COALESCE(MAX(version),0) FROM prompts WHERE name=?", (name,)).fetchone()[0]
            if type(base) is not int or version != base:
                raise Problem("revision", "该模板已更新，请重新载入最新版本或另取名称", 409)
            row = dict(name=name, version=version + 1, template=body, template_hash=digest(body), created=int(time.time()))
            db.execute("INSERT INTO prompts VALUES(:name,:version,:template,:template_hash,:created)", row)
            return row

    def collections(self) -> list[dict]:
        with self.connection() as db:
            return [dict(dict(r), targets=json.loads(r["targets"]))
                    for r in db.execute("SELECT * FROM collections ORDER BY updated DESC,name")]

    def save_collection(self, name: str, targets: list[dict], base: int) -> dict:
        name = string(name, "集合名", 80)
        with self.connection(write=True) as db:
            old = db.execute("SELECT revision FROM collections WHERE name=?", (name,)).fetchone()
            if type(base) is not int or base != (old["revision"] if old else 0):
                raise Problem("revision", "集合版本已变化，请重新载入或另取名称", 409)
            db.execute("INSERT INTO collections VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                       "revision=excluded.revision,targets=excluded.targets,updated=excluded.updated",
                       (name, canonical(targets), base+1, int(time.time())))
            return {"name": name, "revision": base+1, "targets": targets}

    def remove_collection(self, name: str, base: int) -> dict:
        with self.connection(write=True) as db:
            if not db.execute("DELETE FROM collections WHERE name=? AND revision=?",
                              (string(name, "集合名", 80), positive(base))).rowcount:
                raise Problem("revision", "集合已移除或版本发生变化", 409)
            return {"removed": name}

    def exists(self, key: str, fingerprint: str) -> bool:
        with self.connection() as db:
            row = db.execute("SELECT fingerprint FROM runs WHERE id=?", (key,)).fetchone()
            if row and row[0] != fingerprint:
                raise Problem("id_conflict", "该请求编号已绑定其他参数", 409)
            return bool(row)

    def claim(self, key: str, fingerprint: str, payload: dict) -> bool:
        now = int(time.time())
        with self.connection(write=True) as db:
            row = db.execute("SELECT fingerprint FROM runs WHERE id=?", (key,)).fetchone()
            if row:
                if row[0] != fingerprint:
                    raise Problem("id_conflict", "该请求编号已绑定其他参数", 409)
                return False
            db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?)", (key, fingerprint, "running", now, now, canonical(payload)))
            return True

    def save(self, key: str, state: str, payload: dict) -> bool:
        with self.connection(write=True) as db:
            return bool(db.execute("UPDATE runs SET state=?,payload=?,updated=? WHERE id=? AND state='running'",
                                   (state, canonical(payload), int(time.time()), key)).rowcount)

    def run(self, key: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT id,state,created,updated,payload FROM runs WHERE id=?", (key,)).fetchone()
            if not row:
                raise Problem("no_run", "没有找到该任务", 404)
            result = dict(row)
            payload = json.loads(result.pop("payload"))
            if result["state"] == "running" and time.time()-result["updated"] > 1800:
                result["state"] = "uncertain"
                for item in payload.get("items", []):
                    if item["state"] in ("running", "queued"):
                        item.update(state="uncertain", reason="上次任务中断，请先核对实际结果")
            return {**result, **payload}

    def recent(self) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("SELECT id,state,created,updated,substr(json_extract(payload,'$.topic'),1,96) AS preview "
                              "FROM runs ORDER BY updated DESC,rowid DESC LIMIT 40")
            return [dict(dict(r), state="uncertain" if r["state"] == "running" and time.time()-r["updated"] > 1800
                         else r["state"]) for r in rows]
