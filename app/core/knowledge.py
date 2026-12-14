"""桌面宿主绑定。索引只投影必要字段，授权材料永远不离开当前实例。"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from fleet_core.contracts import Entry, Problem, canonical, digest, string
from fleet_core.engine import Workspace

from ..adapters import knowledge_chat, official_api
from ..config import get_data_dir, get_db_path
from ..db import fetch_all, fetch_one, get_settings_map
from . import knowledge_studio


def _home_reason() -> str:
    home = os.environ.get("NOTEBOOKLM_HOME", "")
    if not home or os.environ.get("NOTEBOOKLM_AUTH_JSON"):
        return "请在独立的桌面授权目录中登录"
    current = Path(home).absolute()
    expected = get_data_dir().absolute() / "notebooklm"
    if (current != expected or current != current.resolve()
            or (os.name == "nt" and current.drive.casefold() != "d:")):
        return "当前实例未使用独立的桌面授权目录"
    return ""


def _block(account: dict, reason: str) -> str:
    if not account["enabled"]:
        return "账号已停用"
    if reason:
        return reason
    if account["nlm_auth_status"] != "ok":
        return "CH2 会话已过期" if account["nlm_auth_status"] == "expired" else "需要在桌面完成 CH2 登录"
    return ""


def _identity(account: dict) -> str:
    payload = [int(account["id"]), account["email"].strip().casefold(), account["nlm_profile"]]
    return "account-" + digest(canonical(payload))[:24]


def _entry(nb: dict, account: dict, reason: str) -> Entry:
    actor = _identity(account)
    remote = (nb["remote_notebook_id"] or "").strip()
    row = int(nb["id"])
    book = "book-" + digest(remote or f"missing:{row}")[:32]
    key = digest(canonical([row, actor, book]))
    blocked = _block(account, reason) or ("" if remote else "缺少云端笔记本标识")
    return Entry(entry=f"link-{row}-{key[:32]}", account=actor, book=book,
                 label=account["alias"], title=nb["title"], kind="notebook",
                 role=nb["role"], row_id=row, sources=nb["source_count"],
                 blocked=blocked, readable=not bool(blocked))


_ACCOUNT = """
    SELECT a.id,a.alias,a.email,a.nlm_profile,a.enabled,a.tier,a.tier_verified_at,
           a.nlm_auth_status,a.official_oauth_status,a.source_browser,a.authuser_slot,
           a.last_discovered_at,q.captured_at,q.status AS quota_status,
           q.five_hour_remaining_pct,q.weekly_remaining_pct,q.is_exhausted
      FROM accounts a
 LEFT JOIN quota_snapshots q ON q.id=(
            SELECT q2.id FROM quota_snapshots q2 WHERE q2.account_id=a.id ORDER BY q2.id DESC LIMIT 1)
"""
_BOOK = """
    SELECT id,account_id,remote_notebook_id,title,role,source_count
      FROM notebooks
"""


class DesktopProvider:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    async def catalog(self) -> tuple[list[Entry], list[dict]]:
        reason = _home_reason()
        people = await fetch_all(_ACCOUNT + " ORDER BY a.id", db_path=self.db_path)
        by_id = {p["id"]: p for p in people}
        books = await fetch_all(_BOOK + " ORDER BY synced_at DESC,id", db_path=self.db_path)
        entries = [_entry(nb, by_id[nb["account_id"]], reason) for nb in books if nb["account_id"] in by_id]
        accounts = []
        for person in people:
            block = _block(person, reason)
            measured = not block and person["quota_status"] in {"ready", "exhausted", "depleted"}
            accounts.append({
                "key": _identity(person), "id": person["id"], "label": person["alias"],
                "enabled": bool(person["enabled"]), "ch1": person["official_oauth_status"],
                "ch2": person["nlm_auth_status"], "blocked": block,
                "discovered": person["last_discovered_at"], "browser": person["source_browser"],
                "slot": person["authuser_slot"], "tier": person["tier"] if person["tier_verified_at"] else None,
                "quota": {"source": "desktop_snapshot" if measured else "unknown",
                          "measured_at": person["captured_at"] if measured else None,
                          "five": person["five_hour_remaining_pct"] if measured else None,
                          "week": person["weekly_remaining_pct"] if measured else None},
            })
        return entries, accounts

    async def bind(self, entry: Entry, *, official: bool = False) -> tuple[dict, dict]:
        if self.db_path != get_db_path().resolve():
            raise Problem("database", "台账已切换，请重新载入", 409)
        nb = await fetch_one(_BOOK + " WHERE id=?", (entry.row_id,), db_path=self.db_path)
        person = (await fetch_one(_ACCOUNT + " WHERE a.id=?", (nb["account_id"],), db_path=self.db_path)
                  if nb else None)
        if not person or not nb:
            raise Problem("identity", "已找不到关联账号或笔记本", 409)
        current = _entry(nb, person, _home_reason())
        if current.entry != entry.entry or not person["enabled"]:
            raise Problem("identity", "账号已停用或笔记本已变化，请重新选择", 403)
        if official:
            if person["official_oauth_status"] != "ok":
                raise Problem("ch1", "请核对当前账号的 CH1 官方授权", 403)
        elif current.blocked:
            raise Problem("identity", current.blocked, 403)
        return nb, person

    async def metadata(self, entry: str) -> dict:
        """CH1 只读取官方来源目录，不将元数据当成全文或 CH2 授权。"""
        entry = string(entry, "访问关系", 160)
        items, _ = await self.catalog()
        selected = next((item for item in items if item.entry == entry), None)
        if not selected:
            raise Problem("identity", "账号或笔记本已变化，请重新选择", 409)
        nb, person = await self.bind(selected, official=True)
        settings = await get_settings_map(db_path=self.db_path)
        project = settings.get("official_api_project_id", "").strip()
        if not project or settings.get("official_api_enabled") != "true":
            raise Problem("ch1", "请先在桌面设置中启用官方 API 并配置项目", 409)
        try:
            async with asyncio.timeout(90):
                rows = await official_api.source_directory(
                    person["alias"], project, nb["remote_notebook_id"],
                    proxy=settings.get("official_proxy_url", "").strip() or None)
        except Exception:
            raise Problem("ch1", "未能通过官方 API 读完来源目录，请检查授权和网络", 502) from None
        _, latest = await self.bind(selected, official=True)
        if latest["alias"] != person["alias"]:
            raise Problem("identity", "账号发生变化，请重新选择", 409)
        return {"provider": "official_rest", "entry": selected.entry, "sources": [
            {"title": str(s.get("displayName") or "未命名来源")[:500],
             "state": str(s.get("state") or "")[:80], "kind": str(s.get("mimeType") or "")[:100]}
            for s in rows]}

    async def sources(self, entry: Entry) -> list[dict]:
        nb, person = await self.bind(entry)
        return await knowledge_chat.sources(person["nlm_profile"], nb["remote_notebook_id"], person["email"])

    async def ask(self, entry: Entry, prompt: str, source_ids: tuple[str, ...] | None,
                  conversation_id: str | None) -> dict:
        nb, person = await self.bind(entry)
        return await knowledge_chat.ask(person["nlm_profile"], nb["remote_notebook_id"], person["email"],
                                        prompt, source_ids, conversation_id)

    async def capabilities(self) -> dict:
        return {"studio": knowledge_studio.manifest(), "chat": "notebooklm-py",
                "session_mode": "resume_latest_or_verify_id",
                "catalog": "desktop_ledger", "studio_handoff": "review_required"}


def current_workspace() -> Workspace:
    root = get_data_dir().absolute()
    folder = root / "knowledge"
    if (root != root.resolve() or folder != folder.resolve()
            or (os.name == "nt" and folder.drive.casefold() != "d:")):
        raise Problem("storage", "请为知识工作区选择本机独立的数据目录", 409)
    return Workspace(folder, DesktopProvider(get_db_path().resolve()))
