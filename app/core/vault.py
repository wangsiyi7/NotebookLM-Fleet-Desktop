"""FleetVault v1。只携带经用户选择的业务元数据，不复制浏览器会话或访问令牌。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
from datetime import datetime, timezone
from typing import Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from ..config import get_chrome_profile_dir
from ..db import get_db
from .desktop_settings import MIGRATABLE_KEYS
from .maintenance import allocate

MAGIC = b"FLEETVAULT\x01"
LIMIT = 16 * 1024 * 1024


class Export(BaseModel):
    passphrase: SecretStr


class Account(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str = Field(min_length=1, max_length=180)
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    tier: Literal["free", "plus", "pro", "ultra"]
    enabled: bool


class Book(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    remote: str = Field(min_length=1, max_length=256, pattern=r"^[a-zA-Z0-9_-]+$")
    title: str = Field(max_length=2000)
    role: Literal["owner", "editor", "viewer", "shared"]
    source_count: int = Field(ge=0, le=100000)


class Bundle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    exported_at: str
    accounts: list[Account] = Field(max_length=5000)
    notebooks: list[Book] = Field(max_length=60000)
    preferences: dict[str, str]


def _key(passphrase: str, salt: bytes) -> bytes:
    if not 10 <= len(passphrase) <= 256:
        raise ValueError("请使用 10 至 256 位的迁移口令")
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8"))


def _seal(clear: bytes, password: str) -> bytes:
    if len(clear) + 128 > LIMIT:
        raise ValueError("迁移包超过 16 MiB，请先整理台账")
    salt, nonce = os.urandom(16), os.urandom(12)
    header = MAGIC + salt + nonce
    return header + AESGCM(_key(password, salt)).encrypt(nonce, clear, header)


def _open(raw: bytes, password: str) -> Bundle:
    pos = len(MAGIC)
    if not raw.startswith(MAGIC) or len(raw) > LIMIT or len(raw) < pos + 44:
        raise ValueError("这不是可识别的 FleetVault v1 文件")
    salt, nonce = raw[pos:pos + 16], raw[pos + 16:pos + 28]
    try:
        msg = AESGCM(_key(password, salt)).decrypt(nonce, raw[pos + 28:], raw[:pos + 28])
        data = Bundle.model_validate_json(msg)
    except (InvalidTag, ValidationError) as exc:
        raise ValueError("口令不匹配或迁移包已损坏") from exc
    accounts = {a.email.casefold() for a in data.accounts}
    if (len(accounts) != len(data.accounts) or any(b.email.casefold() not in accounts for b in data.notebooks)
            or not set(data.preferences).issubset(MIGRATABLE_KEYS)):
        raise ValueError("迁移包包含冲突记录或不支持的设置")
    return data


async def export_file(passphrase: str) -> dict:
    async with get_db() as db:
        await db.execute("BEGIN")
        users = await db.execute_fetchall(
            "SELECT alias,lower(email) email,tier,enabled FROM accounts WHERE email NOT LIKE '%@pending.local'")
        books = await db.execute_fetchall(
            """SELECT lower(a.email) email, n.remote_notebook_id remote,n.title,n.role,n.source_count
               FROM notebooks n JOIN accounts a ON a.id=n.account_id WHERE a.email NOT LIKE '%@pending.local'""")
        prefs = await db.execute_fetchall("SELECT key,value FROM app_settings")
    try:
        bundle = Bundle(schema_version=1, exported_at=datetime.now(timezone.utc).isoformat(),
                        accounts=[Account(**dict(a)) for a in users],
                        notebooks=[Book(**dict(b)) for b in books],
                        preferences={p["key"]:p["value"] for p in prefs if p["key"] in MIGRATABLE_KEYS})
    except ValidationError as exc:
        raise ValueError("台账中存在不符合迁移格式的邮箱、笔记本编号或角色，请先核对") from exc
    raw = await asyncio.to_thread(_seal, bundle.model_dump_json().encode(), passphrase)
    path = allocate("vault", "fleet", ".fleetvault")
    with path.open("xb") as out:
        out.write(raw)
    return {"path": str(path), "accounts": len(users), "notebooks": len(books), "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(), "credentials_included": False}


def _unique_name(alias: str, used: set[str]) -> str:
    name, i = alias, 1
    while name.casefold() in used:
        i += 1
        name = f"{alias}-{i}"
    used.add(name.casefold())
    return name


async def import_file(raw: bytes, password: str, *, preview_id: str = "", apply_prefs: bool = False) -> dict:
    from ..main import _sanitize_settings_updates
    from .desktop_settings import validate_changes

    data = await asyncio.to_thread(_open, raw, password)
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE" if preview_id else "BEGIN")
        users = await db.execute_fetchall("SELECT id,lower(email) email,alias,nlm_profile,cdp_port FROM accounts")
        known = {a["email"].casefold(): a["id"] for a in users}
        saved = await db.execute_fetchall("SELECT key,value FROM app_settings")
        original = {r["key"]: r["value"] for r in saved}
        prefs = validate_changes(_sanitize_settings_updates(data.preferences), original)
        diffs = {k: {"old": original.get(k), "new": v} for k, v in prefs.items() if v != original.get(k)}
        links = {(b["account_id"], b["remote_notebook_id"]) for b in await db.execute_fetchall(
            "SELECT account_id, remote_notebook_id FROM notebooks")}
        additions = [a for a in data.accounts if a.email.casefold() not in known]
        books = [b for b in data.notebooks if (known.get(b.email.casefold()), b.remote) not in links]
        summary = {"new_accounts": [a.email for a in additions], "matched_accounts": len(data.accounts)-len(additions),
                   "new_notebooks": len(books), "matched_notebooks": len(data.notebooks)-len(books),
                   "preference_diff": diffs, "exported_at": data.exported_at, "credentials_included": False}
        fingerprint = hashlib.sha256(raw + json.dumps([summary, sorted(known.items()), sorted(links)],
                                                     sort_keys=True).encode()).hexdigest()
        if not preview_id:
            return {**summary, "preview_id": fingerprint, "applied": False}
        if not secrets.compare_digest(preview_id, fingerprint):
            raise HTTPException(409, "包或目标台账已变化，请重新预览")
        aliases = {a["alias"].casefold() for a in users}
        profiles = {a["nlm_profile"].casefold() for a in users}
        port = max([9221] + [a["cdp_port"] or 0 for a in users])
        reauthorize = []
        for a in additions:
            port += 1
            alias = _unique_name(a.alias, aliases)
            profile = _unique_name("fleet-" + uuid_suffix(), profiles)
            inserted = await db.execute(
                """INSERT INTO accounts(alias,email,tier,enabled,nlm_profile,chrome_profile_dir,cdp_port,note)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (alias, a.email.lower(), a.tier, int(a.enabled), profile, str(get_chrome_profile_dir(profile)),
                 port if port <= 65535 else None, "自迁移包导入，请在本机核对授权与等级"),
            )
            known[a.email.casefold()] = inserted.lastrowid
            reauthorize.append(inserted.lastrowid)
        for b in books:
            await db.execute(
                """INSERT INTO notebooks(account_id,remote_notebook_id,title,role,is_master,source_count)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(account_id,remote_notebook_id) DO NOTHING""",
                (known[b.email.casefold()], b.remote, b.title, b.role, int(b.role=="owner"), b.source_count),
            )
        if apply_prefs:
            for k, v in diffs.items():
                await db.execute("UPDATE app_settings SET value=?,updated_at=datetime('now','localtime') WHERE key=?",
                                 (v["new"], k))
        await db.commit()
    return {**summary, "applied": True, "reauthorization_ids": reauthorize,
            "preferences_applied": len(diffs) if apply_prefs else 0}


def uuid_suffix() -> str:
    return secrets.token_hex(8)
