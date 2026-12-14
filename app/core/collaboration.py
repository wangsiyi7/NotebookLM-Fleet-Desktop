"""基于原笔记本的协作。先校验，再授权，最后以一个事务登记整批任务。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import uuid
import weakref
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StrictBool

from ..adapters import nlm_py_adapter as sdk
from ..db import fetch_all, fetch_one, get_accounts_with_latest_quota, get_db, get_settings_map
from .quota_poller import record_usage
from .studio_rules import POLICIES, SLOT_LIMIT, STUDIO_TASKS, candidate, generation_options, rank

log = logging.getLogger(__name__)
Strategy = Literal["imminent_reset", "max_remaining", "conserve_ultra", "balanced"]
_locks: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


class GrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_account_ids: list[PositiveInt] = Field(default_factory=list, max_length=64)
    set_public: StrictBool = False
    notify: StrictBool = False


class BorrowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    executor_account_id: PositiveInt | None = None
    auto_pick_strategy: Strategy | None = None
    auto_grant_editor: StrictBool | None = None
    ensure_public: StrictBool = False
    actions: list[str] = Field(min_length=1, max_length=SLOT_LIMIT)
    instructions: str | None = Field(default=None, max_length=12000)
    language: str | None = Field(default=None, max_length=24)
    source_ids: list[str] | None = Field(default=None, min_length=1, max_length=1000)
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,120}$")


@asynccontextmanager
async def _serialize(remote: str):
    # 同一本的多次点击和不同本对同一笔配额的预留，均须串行确认。
    loop = asyncio.get_running_loop()
    pool = _locks.setdefault(loop, weakref.WeakValueDictionary())
    lock = pool.setdefault(remote, asyncio.Lock())
    async with lock:
        yield


async def notebook_owner(notebook_id: int) -> dict:
    nb = await fetch_one("SELECT remote_notebook_id FROM notebooks WHERE id=?", (notebook_id,))
    if not nb:
        raise HTTPException(404, "台账中没有此笔记本")
    rows = await fetch_all(
        """SELECT n.*, a.alias, a.email, a.nlm_profile, a.tier, a.enabled, a.nlm_auth_status
             FROM notebooks n JOIN accounts a ON a.id=n.account_id
            WHERE n.remote_notebook_id=? AND lower(n.role)='owner' ORDER BY n.is_master DESC,n.id""",
        (nb["remote_notebook_id"],),
    )
    if not rows or (len(rows) > 1 and rows[0]["is_master"] == rows[1]["is_master"]):
        raise HTTPException(409, "未能唯一定位所有者，请先用所有者账号同步笔记本清单")
    owner = rows[0]
    if not owner["enabled"] or owner["nlm_auth_status"] != "ok":
        raise HTTPException(409, "所有者尚未授权或已停用，请先在账号与同步中核对状态")
    return owner


async def _sharing(owner: dict) -> dict:
    try:
        state = await sdk.sharing_status(owner["nlm_profile"], owner["remote_notebook_id"])
    except Exception as exc:
        raise HTTPException(502, "无法读取实时共享状态，请检查所有者登录与网络") from exc
    owners = {u["email"] for u in state["members"] if u["role"] == "owner"}
    if owners and owner["email"].lower() not in owners:
        raise HTTPException(409, "上游所有者与台账不符，请重新同步笔记本清单")
    state["editors"] = sorted({u["email"] for u in state["members"] if u["role"] == "editor"})
    return state


async def _sources(owner: dict) -> list[dict]:
    try:
        data = await sdk.list_sources(owner["nlm_profile"], owner["remote_notebook_id"])
    except Exception as exc:
        raise HTTPException(502, "无法读取来源，请检查所有者登录与网络") from exc
    return [{"id": s["id"], "title": s.get("title") or "未命名来源", "kind": s.get("kind"),
             "status": s.get("status"), "ready": str(s.get("status", "ready")) in {"ready", "2"}}
            for s in data if s.get("id")]


async def _remember(owner: dict, state: dict, target: dict | None = None) -> None:
    async with get_db() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        if target:
            await conn.execute(
                """INSERT INTO notebooks(account_id,remote_notebook_id,title,topic_id,role,source_count,is_master)
                   VALUES (?,?,?,?,'editor',?,0)
                   ON CONFLICT(account_id,remote_notebook_id) DO UPDATE SET role='editor',
                       title=excluded.title,source_count=excluded.source_count,
                       topic_id=COALESCE(notebooks.topic_id,excluded.topic_id),
                       synced_at=datetime('now','localtime')""",
                (target["id"], owner["remote_notebook_id"], owner["title"], owner["topic_id"], owner["source_count"]),
            )
        await conn.execute(
            """UPDATE notebooks SET shared_emails_json=?,is_public=?,sharing_synced_at=datetime('now','localtime')
                WHERE remote_notebook_id=?""",
            (json.dumps(state["editors"], ensure_ascii=False), int(state["is_public"]), owner["remote_notebook_id"]),
        )
        await conn.execute("UPDATE notebooks SET source_count=? WHERE id=?", (owner["source_count"], owner["id"]))
        await conn.commit()


async def _refresh(account: dict) -> None:
    try:
        usage = await sdk.poll_account_usage(account["nlm_profile"])
        if usage.get("auth_status") != "ok" or (usage.get("email") or "").lower() != account["email"].lower():
            raise ValueError("身份校验未通过")
        await record_usage(account["id"], usage)
    except Exception as exc:
        raise HTTPException(409, f"无法核实账号 {account['alias']} 的身份与配额，请重新测额") from exc


async def _candidates(owner: dict, state: dict, actions: list[str], settings: dict, strategy: str) -> list[dict]:
    types = tuple(sorted(STUDIO_TASKS))
    placeholders = ",".join("?" for _ in types)
    rows = await fetch_all(
        f"""SELECT COALESCE(t.assigned_account_id,t.preferred_account_id) AS aid,
                  COUNT(*) AS cnt,
                  COALESCE(SUM(CASE WHEN t.status IN ('pending','waiting_quota','running')
                             THEN t.est_cost_pct ELSE 0 END),0) AS reserved
             FROM tasks t LEFT JOIN studio_batches b ON b.batch_id=t.batch_id
            WHERE (b.batch_id IS NOT NULL AND t.status IN ('pending','waiting_quota'))
               OR (t.status IN ('running','deferred_later') AND t.task_type IN ({placeholders}))
            GROUP BY aid""", types,
    )
    held = {r["aid"]: r for r in rows}
    items = []
    for account in await get_accounts_with_latest_quota():
        if not account["enabled"]:
            continue
        pending = held.get(account["id"], {})
        info = candidate(account, owner_id=owner["account_id"], editors=set(state["editors"]), actions=actions,
                         buffer=float(settings["borrow_safety_buffer_pct"]) + pending.get("reserved", 0),
                         occupied=pending.get("cnt", 0))
        slot_limit = int(settings.get("max_studio_slots", SLOT_LIMIT))
        info["slot_limit"] = slot_limit
        if not info["blocked"] and info["local_in_flight"] + max(1, len(actions)) > slot_limit:
            info.update(eligible=False, blocked="已达到设置中的单号生成上限")
        items.append(info)
    return sorted(items, key=lambda entry: rank(entry, strategy))


def _strategy(settings: dict, strategy: str | None) -> str:
    policy = strategy or settings["borrow_strategy"]
    if policy not in POLICIES:
        raise HTTPException(422, "不支持此调度策略")
    return policy


def _actions(names: list[str]) -> None:
    from .knowledge_studio import require_creation
    require_creation(names)
    if len(set(names)) != len(names) or not set(names) <= STUDIO_TASKS or len(names) > SLOT_LIMIT:
        raise HTTPException(422, "请选择至多 6 种不同的 API 生成类型，漫画和交互站请使用原生 Studio")


async def overview(notebook_id: int, actions: list[str], strategy: str | None) -> dict:
    _actions(actions)
    owner = await notebook_owner(notebook_id)
    settings = await get_settings_map()
    policy = _strategy(settings, strategy)
    async with _serialize(owner["remote_notebook_id"]):
        state = await _sharing(owner)
        sources = await _sources(owner)
        owner["source_count"] = len(sources)
        await _remember(owner, state)
    items = await _candidates(owner, state, actions, settings, policy)
    return {
        "notebook_id": owner["id"], "title": owner["title"], "remote_notebook_id": owner["remote_notebook_id"],
        "owner": {"id": owner["account_id"], "email": owner["email"], "alias": owner["alias"], "tier": owner["tier"]},
        "source_count": len(sources), "sources": sources, "strategy": policy, **state, "candidates": items,
        "auto_grant_editor": settings["borrow_auto_grant"] == "true",
        "language": settings["default_language"],
        "recommended_account_id": next((c["id"] for c in items if c["eligible"] and not c["is_owner"]), None),
    }


async def _target(target_id: int) -> dict:
    target = await fetch_one("SELECT * FROM accounts WHERE enabled=1 AND id=?", (target_id,))
    if not target:
        raise HTTPException(404, f"未找到已启用的账号 #{target_id}")
    if target["nlm_auth_status"] != "ok" or not target["email"] or target["email"].endswith("@pending.local"):
        raise HTTPException(409, f"账号 #{target_id} 尚未完成授权与邮箱核验")
    return target


async def _grant_one(owner: dict, state: dict, target: dict, notify: bool, auto: bool = True) -> str:
    email = target["email"].strip().lower()
    remote = owner["remote_notebook_id"]
    if target["id"] == owner["account_id"]:
        return "owner"
    check = "existing"
    if email not in state["editors"]:
        if not auto:
            raise HTTPException(409, "该账号还没有 Editor 权限，请先授权或开启自动授权")
        try:
            await sdk.share_editor(owner["nlm_profile"], remote, email, notify=notify)
            check = "granted"
        except sdk.RPCError as exc:
            if "Sharing readback did not confirm" not in str(exc):
                raise HTTPException(502, "NotebookLM 未接受授权，请核对实时共享列表") from exc
            try:
                # 仅此特定读回异常允许用目标身份探测。空来源的成功响应也有效。
                await sdk.list_sources(target["nlm_profile"], remote)
            except Exception as probe:
                raise HTTPException(502, "授权读回有延迟，目标账号仍无法读取来源，请稍后核对") from probe
            check = "verified_by_sources"
            if state["is_public"] or any(m["email"] == email for m in state["members"]):
                # 对原本就可读的账号，另外复查编辑权限，避免将查看者误判为编辑者。
                follow = await _sharing(owner)
                if email not in follow["editors"]:
                    raise HTTPException(409, "此账号原已可读，暂未核实 Editor 权限，请稍后刷新")
        except Exception as exc:
            raise HTTPException(502, "授权未确认，请刷新共享列表后核对") from exc
        state["editors"] = sorted({email, *state["editors"]})
    await _remember(owner, state, target)
    return check


async def _publish(owner: dict, state: dict) -> None:
    if state["is_public"]:
        return
    if state.get("can_publish") is False:
        raise HTTPException(409, "此笔记本的组织策略禁止公开链接")
    try:
        state["share_url"] = await sdk.publish_notebook(owner["nlm_profile"], owner["remote_notebook_id"])
    except Exception as exc:
        raise HTTPException(502, "公开链接未确认，请刷新共享状态") from exc
    state["is_public"] = True
    await _remember(owner, state)


async def grant(notebook_id: int, request: GrantRequest) -> dict:
    if not request.target_account_ids and not request.set_public:
        raise HTTPException(422, "请选择至少一个目标账号或明确开启公开链接")
    owner = await notebook_owner(notebook_id)
    targets = [await _target(aid) for aid in dict.fromkeys(request.target_account_ids)]
    async with _serialize(owner["remote_notebook_id"]):
        state = await _sharing(owner)
        for target in targets:
            await _refresh(target)
        results = []
        for target in targets:
            check = await _grant_one(owner, state, target, request.notify)
            results.append({"account_id": target["id"], "verification": check})
        if request.set_public:
            await _publish(owner, state)
    return {"notebook_id": owner["id"], "granted": results, "editors": state["editors"],
            "is_public": state["is_public"], "share_url": state.get("share_url")}


async def _receipt(batch: dict, replay: bool) -> dict:
    tasks = await fetch_all("SELECT id,status FROM tasks WHERE batch_id=? ORDER BY id", (batch["batch_id"],))
    return {
        "batch_id": batch["batch_id"], "task_ids": [t["id"] for t in tasks], "replayed": replay,
        "created_count": 0 if replay else len(tasks),
        "dispatched_count": sum(t["status"] in {"running", "deferred_later", "done"} for t in tasks),
        "estimated_cost_pct": batch["estimated_cost_pct"], "executor_account_id": batch["executor_id"],
        "owner_account_id": batch["owner_id"], "editor_check": batch["editor_check"],
        "source_count": batch["source_count"],
    }


async def _choose(owner: dict, state: dict, request: BorrowRequest, settings: dict, strategy: str,
                  count: int) -> tuple[dict, dict]:
    aid = request.executor_account_id
    if aid is not None:
        await _refresh(await _target(aid))
    else:
        # 自动模式只考虑已登记且刚刚核验成功的副号，不回退到主号扣额。
        options = [r for r in await get_accounts_with_latest_quota()
                   if r["enabled"] and r["id"] != owner["account_id"] and r["nlm_auth_status"] == "ok"]
        async def check(account: dict) -> int | None:
            try:
                await _refresh(account)
                return account["id"]
            except HTTPException:
                return None
        verified = set(await asyncio.gather(*(check(a) for a in options)))
    items = await _candidates(owner, state, request.actions, settings, strategy)
    for item in items:
        if (aid is not None and aid != item["id"]) or (aid is None and item["id"] not in verified):
            continue
        reason = item["blocked"]
        if count > (item.get("source_limit") or 1000):
            reason = "所选来源超过此账号的来源上限"
        if not reason:
            return await _target(item["id"]), item
        if aid is not None:
            raise HTTPException(409, reason)
    raise HTTPException(409, "没有已核验且满足等级、配额和来源限制的副号，请检查额度面板")


async def borrow(notebook_id: int, request: BorrowRequest, tick) -> dict:
    _actions(request.actions)
    reqid = request.request_id or uuid.uuid4().hex
    digest = hashlib.sha256(f"{notebook_id}\n{request.model_dump_json()}".encode()).hexdigest()
    owner = await notebook_owner(notebook_id)
    remote = owner["remote_notebook_id"]
    async with _serialize("submit"), _serialize(remote):
        prior = await fetch_one("SELECT * FROM studio_batches WHERE request_id=?", (reqid,))
        if prior:
            if prior["request_hash"] != digest:
                raise HTTPException(409, "此请求编号已用于其他参数，请先核对审计台账")
            return await _receipt(prior, True)
        settings = await get_settings_map()
        policy = _strategy(settings, request.auto_pick_strategy)
        try:
            lang = sdk.normalize_studio_language(request.language or settings["default_language"])
        except ValueError as exc:
            raise HTTPException(422, "不支持该生成语言") from exc
        state = await _sharing(owner)
        sources = await _sources(owner)
        owner["source_count"] = len(sources)
        ready = {s["id"] for s in sources if s["ready"]}
        selected = list(dict.fromkeys(request.source_ids or [s["id"] for s in sources]))
        if not selected:
            raise HTTPException(409, "此笔记本暂无来源，请先添加来源")
        if not set(selected) <= ready:
            raise HTTPException(409, "所选来源已经移除或尚未就绪，请刷新后重新选择")
        executor, item = await _choose(owner, state, request, settings, policy, len(selected))
        auto = request.auto_grant_editor
        if auto is None:
            auto = settings["borrow_auto_grant"] == "true"
        check = await _grant_one(owner, state, executor, False, auto)
        if request.ensure_public:
            await _publish(owner, state)
        batch_id = "ST-" + uuid.uuid4().hex[:16]
        try:
            async with get_db() as conn:
                await conn.execute("BEGIN IMMEDIATE")
                await conn.execute(
                    """INSERT INTO studio_batches(batch_id,request_id,request_hash,notebook_id,owner_id,
                             executor_id,policy,editor_check,source_count,estimated_cost_pct)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (batch_id, reqid, digest, owner["id"], owner["account_id"], executor["id"],
                     "manual" if request.executor_account_id else policy, check, len(selected), item["estimated_cost_pct"]),
                )
                for action in request.actions:
                    options = generation_options(action, lang, request.instructions,
                                                 chinese=settings["cinematic_chinese"] == "true")
                    payload = {
                        **options, "remote_notebook_id": remote, "source_ids": selected,
                        "submit_only": True, "collaborative": True, "strict_account": True,
                    }
                    await conn.execute(
                        """INSERT INTO tasks(batch_id,topic_id,notebook_id,task_type,payload_json,preferred_account_id,
                               borrowed_from_owner_id,tier_requirement,priority,est_cost_pct)
                           VALUES(?,?,?,?,?,?,?,?,30,?)""",
                        (batch_id, owner["topic_id"], owner["id"], action, json.dumps(payload, ensure_ascii=False),
                         executor["id"], None if item["is_owner"] else owner["account_id"],
                         "ultra" if action == "cinematic_video" else "any", item["costs"][action]),
                    )
                await conn.commit()
        except sqlite3.IntegrityError as exc:
            prior = await fetch_one("SELECT * FROM studio_batches WHERE request_id=?", (reqid,))
            if prior and prior["request_hash"] == digest:
                return await _receipt(prior, True)
            raise HTTPException(409, "协作台账已变化，请核对该请求编号") from exc
    try:
        await tick()
    except Exception:
        log.exception("协作批次 %s 已保存，等待调度器下次派发", batch_id)
    return await _receipt(await fetch_one("SELECT * FROM studio_batches WHERE batch_id=?", (batch_id,)), False)
