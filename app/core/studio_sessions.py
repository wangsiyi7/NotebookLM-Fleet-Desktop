"""原生工作区。开窗与生成独立，只有回读到的新增产物才能记入审计。"""
from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, PositiveInt, StrictBool

from ..adapters import nlm_py_adapter as sdk
from ..db import get_accounts_with_latest_quota, get_db
from . import collaboration, studio_audit, studio_window
from .studio_rules import candidate


class OpenStudio(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: PositiveInt
    mode: Literal["embedded_webview", "edge_profile", "isolated_browser"] = "embedded_webview"
    auto_grant_editor: StrictBool = False


def _lookup(request: Request, session_id: str):
    sessions = getattr(request.app.state, "native_sessions", {})
    if session_id not in sessions:
        raise HTTPException(404, "此工作区已关闭，请重新打开")
    return sessions[session_id]


async def _snapshot(account_id: int) -> dict:
    rows = await get_accounts_with_latest_quota()
    account = next((a for a in rows if a["id"] == account_id and a["enabled"]), None)
    if not account:
        raise HTTPException(409, "账号已停用")
    return candidate(account, owner_id=account_id, editors=set(), actions=[], buffer=0, occupied=0)


async def open_workspace(request: Request, notebook_id: int, options: OpenStudio) -> dict:
    ctrl = getattr(request.app.state, "desktop_controller", None)
    embedded = options.mode == "embedded_webview"
    if embedded and not getattr(ctrl, "open_studio_window", None):
        raise HTTPException(409, "内嵌工作区需要桌面客户端，请启动桌面版或选择外部浏览器")
    owner = await collaboration.notebook_owner(notebook_id)
    target = await collaboration._target(options.account_id)
    remote = owner["remote_notebook_id"]
    try:
        url = studio_window.studio_url(remote, target["email"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    async with collaboration._serialize(remote):
        state = await collaboration._sharing(owner)
        await collaboration._refresh(target)
        check = await collaboration._grant_one(owner, state, target, False, options.auto_grant_editor)
    try:
        if not embedded:
            browser = await asyncio.to_thread(studio_window.external, target, url, options.mode)
            return {"opened": True, "mode": options.mode, "browser": browser, "editor_check": check}
        sources = await collaboration._sources(target | {"remote_notebook_id": remote})
        baseline = await sdk.list_cloud_artifacts(target["nlm_profile"], remote)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "无法打开所选浏览器，请核对浏览器路径与账号配置") from exc
    except Exception as exc:
        raise HTTPException(502, "无法建立工作区的云端产物基线，请检查网络") from exc
    session_id = uuid.uuid4().hex
    if not hasattr(request.app.state, "native_sessions"):
        request.app.state.native_sessions = {}
    sessions = request.app.state.native_sessions
    sessions[session_id] = {
        "owner": owner, "executor_id": target["id"], "remote_id": remote,
        "profile": target["nlm_profile"], "email": target["email"], "sources": sources,
        "before": await _snapshot(target["id"]), "baseline": {a["id"] for a in baseline},
        "editor_check": check,
    }
    try:
        await asyncio.to_thread(ctrl.open_studio_window, session_id, target, url, lambda: sessions.pop(session_id, None))
    except Exception as exc:
        sessions.pop(session_id, None)
        detail = str(exc) if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__
        raise HTTPException(409, f"内嵌工作区初始化失败，{detail}") from exc
    return {"opened": True, "session_id": session_id, "mode": options.mode,
            "editor_check": check, "account_id": target["id"]}


async def workspace_state(request: Request, session_id: str, operation: str = "") -> dict:
    session = _lookup(request, session_id)
    target = await collaboration._target(session["executor_id"])
    if target["nlm_profile"] != session["profile"] or target["email"] != session["email"]:
        raise HTTPException(409, "目标账号配置已变化，请关闭并重新打开")
    ctrl = getattr(request.app.state, "desktop_controller", None)
    handle = getattr(ctrl, "studio_windows", {}).get(session_id)
    if operation == "reload":
        if not handle or not handle.initialized:
            raise HTTPException(409, "浏览器正在启动")
        await asyncio.to_thread(handle.reload)
    if operation in {"poll", "record"}:
        await collaboration._refresh(target)
    current = await _snapshot(session["executor_id"])
    count = None
    if operation == "record":
        try:
            items = await sdk.list_cloud_artifacts(target["nlm_profile"], session["remote_id"])
        except Exception as exc:
            raise HTTPException(502, "读取云端产物失败，请稍后再核对") from exc
        count = await _record(session, current, items)
        if count:
            await studio_audit.publish()
    return {
        "title": session["owner"]["title"], "notebook_id": session["owner"]["id"], "sources": session["sources"],
        "account": current, "initial_remaining": session["before"]["five_hour_remaining_pct"], "recorded": count,
        "host": getattr(handle, "host", ""), "blocked": getattr(handle, "blocked", False),
        "error": getattr(handle, "last_error", None), "ready": bool(getattr(handle, "initialized", False)),
    }


async def _record(session: dict, current: dict, items: list[dict]) -> int:
    """仅记录实际出现的产物。观察到的浏览器身份不能证明该账号是产物作者。"""
    owner = session["owner"]
    new = [a for a in items if a["id"] not in session["baseline"] and a["status"] == "completed"]
    recorded = 0
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        for item in new:
            rid = item["id"]
            if await db.execute_fetchall("SELECT 1 FROM tasks WHERE remote_task_id=?", (rid,)):
                continue
            fingerprint = hashlib.sha256((session["remote_id"] + "/" + rid).encode()).hexdigest()
            batch = "WV-" + fingerprint[:16]
            await db.execute(
                """INSERT INTO studio_batches(batch_id,request_id,request_hash,notebook_id,owner_id,executor_id,
                        policy,editor_check,source_count) VALUES (?,?,?,?,?,?,'native_observation',?,?)""",
                (batch,batch,fingerprint,owner["id"],owner["account_id"],current["id"],session["editor_check"],
                 item.get("source_ids_count") or 0),
            )
            task = await db.execute(
                """INSERT INTO tasks(batch_id,notebook_id,task_type,preferred_account_id,
                    remote_task_id,status,channel_used,before_remaining_pct,after_remaining_pct,result_text,finished_at)
                    VALUES(?,?,?,?,?,'done','native_observation',?,?,?,datetime('now','localtime'))""",
                (batch,owner["id"],item["kind"],current["id"],rid,session["before"]["five_hour_remaining_pct"],
                 current["five_hour_remaining_pct"],"原生工作区新增产物，未核定生成者与单项消耗"),
            )
            await db.execute(
                """INSERT INTO artifacts(task_id,notebook_id,remote_artifact_id,kind,title) VALUES (?,?,?,?,?)""",
                (task.lastrowid,owner["id"],rid,item["kind"],item["title"]),
            )
            recorded += 1
        await db.commit()
    return recorded
