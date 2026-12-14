"""Idempotent browser identity discovery, distinct from NotebookLM authorization."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..adapters import nlm_py_adapter
from ..config import get_data_dir
from ..db import TIER_LIMITS, get_db, get_settings_map
from .browser_profiles import EMAIL
from .quota_poller import poll_one_account, record_usage

logger = logging.getLogger(__name__)
_pending: dict[tuple[asyncio.AbstractEventLoop, int], asyncio.Task[None]] = {}


class Identity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    authuser: int = Field(ge=0, le=15, strict=True)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, raw: str) -> str:
        email = raw.strip().lower()
        if not EMAIL.fullmatch(email):
            raise ValueError("无效的 Google 账号邮箱")
        return email


class DiscoveryBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    browser_kind: Literal["chrome", "edge"]
    accounts: list[Identity] = Field(max_length=16)
    auto_register: bool = True
    instance_id: str = Field(default="default", pattern=r"^[a-zA-Z0-9_-]{1,64}$")

    @model_validator(mode="after")
    def unique_slots(self) -> "DiscoveryBatch":
        if len({entry.authuser for entry in self.accounts}) != len(self.accounts):
            raise ValueError("同一槽位不能对应多个邮箱")
        return self


def _free_name(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")[:44] or "account"
    if re.fullmatch(r"con|prn|aux|nul|(?:lpt|com)\d", base):
        base = "nlm-" + base
    choice = base
    index = 1
    while choice in taken:
        index += 1
        choice = f"{base}-{index}"
    taken.add(choice)
    return choice


async def _poll(aid: int) -> None:
    try:
        # Browser metadata alone never grants Ch2 rights, even on a valid bridge heartbeat.
        await poll_one_account(aid, auto_refresh=False)
    except Exception as exc:
        logger.warning("发现后测额失败 #%d (%s)", aid, type(exc).__name__)


def schedule_poll(aid: int) -> None:
    key = (asyncio.get_running_loop(), aid)
    if key not in _pending:
        task = asyncio.create_task(_poll(aid))
        _pending[key] = task
        task.add_done_callback(lambda done: _pending.pop(key, None))


async def finish_discovery() -> None:
    tasks = [task for (loop, _), task in _pending.items() if loop is asyncio.get_running_loop()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def sync_discovered(batch: DiscoveryBatch) -> dict[str, Any]:
    settings = await get_settings_map()
    register = batch.auto_register and settings.get("browser_auto_register") == "true"
    profile_dir = get_data_dir() / "chrome_profiles"
    outcomes = []
    kind = batch.browser_kind
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        async with db.execute("SELECT id, alias, email, nlm_profile, enabled, cdp_port FROM accounts ORDER BY id") as cur:
            rows = await cur.fetchall()
        by_email = {r["email"].lower().strip(): r for r in reversed(rows)}
        aliases = {r["alias"].lower() for r in rows}
        aliases.update(re.sub("[^a-z0-9_-]", "_", name) for name in list(aliases))
        profiles = {r["nlm_profile"].lower() for r in rows}
        port = max([9221] + [r["cdp_port"] or 0 for r in rows])
        seen: set[str] = set()
        for item in sorted(batch.accounts, key=lambda entry: entry.authuser):
            if item.email in seen:
                continue
            seen.add(item.email)
            row = by_email.get(item.email)
            created = row is None
            outcome: dict[str, Any] = {"email": item.email, "authuser": item.authuser}
            outcomes.append(outcome)
            if row is None:
                if not register:
                    outcome.update(ok=False, status="registration_disabled")
                    continue
                alias = _free_name(item.email.partition("@")[0], aliases)
                digest = hashlib.sha256(item.email.encode()).hexdigest()[:12]
                profile = _free_name("fleet-" + alias[:24] + "-" + digest, profiles)
                port += 1
                async with db.execute(
                    """INSERT INTO accounts
                    (alias,email,tier,nlm_profile,chrome_profile_dir,cdp_port,note,notebook_limit,source_limit,
                     source_browser,preferred_browser,authuser_slot,last_discovered_at)
                    VALUES (?,?,'free',?,?,?,?,?,?,?,?,?,?)""",
                    (alias, item.email, profile, str(profile_dir / profile), port,
                     f"自动发现({kind.capitalize()} slot={item.authuser})", *TIER_LIMITS["free"],
                     kind, kind, item.authuser, now),
                ) as cur:
                    aid = int(cur.lastrowid)
            elif not row["enabled"]:
                outcome.update(ok=False, status="disabled")
                continue
            else:
                aid, alias = row["id"], row["alias"]
                await db.execute(
                    """UPDATE accounts SET preferred_browser=?, authuser_slot=?, last_discovered_at=?,
                       updated_at=datetime('now','localtime') WHERE id=?""", (kind, item.authuser, now, aid),
                )
            outcome.update(ok=True, status="created" if created else "matched", account_id=aid, alias=alias)
        await db.execute(
            """INSERT INTO browser_bridges(browser_kind,instance_id,last_seen,detected_count) VALUES (?,?,?,?)
            ON CONFLICT(browser_kind,instance_id) DO UPDATE SET last_seen=excluded.last_seen,
            detected_count=excluded.detected_count""", (kind, batch.instance_id, now, len(seen)),
        )
        await db.commit()
    for outcome in outcomes:
        if outcome["ok"]:
            schedule_poll(outcome["account_id"])
    return {"ok": True, "results": outcomes, "synced_count": sum(r["ok"] for r in outcomes),
            "created_count": sum(r["status"] == "created" for r in outcomes), "heartbeat_at": now}


async def import_authorized_profiles() -> dict[str, Any]:
    """Resolve configured SDK profiles to verified emails before creating ledger entries."""
    profiles = await asyncio.to_thread(nlm_py_adapter.discover_existing_profiles)
    imported, skipped, discovered = [], [], []
    for item in profiles:
        profile = item["profile"]
        discovered.append({"profile": profile, "status": item["status"]})
        if item["status"] != "ok":
            skipped.append({"profile": profile, "reason": "需要授权"})
            continue
        try:
            async with asyncio.timeout(35):
                usage = await nlm_py_adapter.poll_account_usage(profile)
        except Exception as exc:
            skipped.append({"profile": profile, "reason": f"无法确认身份（{type(exc).__name__}）"})
            continue
        email = str(usage.get("email") or "").strip().casefold()
        if usage.get("auth_status") != "ok" or not EMAIL.fullmatch(email):
            skipped.append({"profile": profile, "reason": "未能验证邮箱"})
            continue
        async with get_db() as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT * FROM accounts") as cur:
                rows = list(await cur.fetchall())
            same_profile = next((a for a in rows if a["nlm_profile"] == profile), None)
            same_email = next((a for a in rows if a["email"].strip().casefold() == email), None)
            if same_profile and (not same_profile["enabled"] or (
                same_profile["email"].strip().casefold() != email
                and not same_profile["email"].endswith("@pending.local")
            )):
                skipped.append({"profile": profile, "reason": "配置已停用或与登记邮箱不符"})
                continue
            if same_email and same_email != same_profile and (
                same_profile or not same_email["enabled"] or same_email["nlm_auth_status"] == "ok"
                or same_email["source_browser"] not in ("edge", "chrome")
            ):
                skipped.append({"profile": profile, "reason": "邮箱已有其他配置"})
                continue
            current = same_profile or same_email
            if current:
                aid = current["id"]
                await db.execute("UPDATE accounts SET email=?, nlm_profile=? WHERE id=?", (email,profile,aid))
                if not same_profile or same_profile["email"] != email:
                    imported.append(profile)
            else:
                alias = _free_name(profile, {a["alias"].casefold() for a in rows})
                port = max([9221] + [a["cdp_port"] or 0 for a in rows]) + 1
                async with db.execute(
                    """INSERT INTO accounts(alias,email,tier,nlm_profile,chrome_profile_dir,cdp_port,
                    source_browser,notebook_limit,source_limit,note)
                    VALUES(?,?,'free',?,?,?,'isolated',?,?,'本机 NotebookLM 授权配置')""",
                    (alias,email,profile,str(get_data_dir() / "chrome_profiles" / alias), port,*TIER_LIMITS["free"]),
                ) as cur:
                    aid = int(cur.lastrowid)
                imported.append(profile)
            await db.commit()
        await record_usage(aid, usage)
    return {"discovered": discovered, "imported": imported, "skipped": skipped}
