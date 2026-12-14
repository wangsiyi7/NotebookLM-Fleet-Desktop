"""把已核验的研究结果送入现有协作队列。只允许已有权限，绝不主动分享。"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from fleet_core.contracts import Problem, canonical, digest, request_key, string
from fleet_core.engine import Workspace

from ..db import fetch_all, fetch_one
from . import collaboration, knowledge_studio
from .scheduler import run_scheduler_tick


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: str
    entry: str
    action: str
    instructions: str = Field(min_length=1, max_length=10_000)


class Submission(Draft):
    request_id: str
    approval: str
    confirmed: StrictBool


class Status(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str


class StudioHandoff:
    def __init__(self, workspace: Workspace):
        self.workspace = workspace

    async def command(self, operation: str, args: dict) -> dict:
        if operation == "studio.plan":
            return await self.plan(Draft.model_validate(args))
        if operation == "studio.submit":
            return await self.submit(Submission.model_validate(args))
        return await self.status(Status.model_validate(args).request_id)

    async def plan(self, draft: Draft) -> dict:
        row = await self.workspace.receipt(request_key(draft.run_id))
        if row["state"] not in ("done", "partial") or row.get("restricted"):
            raise Problem("access", "只能使用当前有权查看的已完成研究结果", 409)
        item = next((i for i in row["items"] if i["entry"] == draft.entry and i["state"] == "done"
                     and i["kind"] == "notebook" and i.get("used_sources")), None)
        if not item:
            raise Problem("target", "请选择已完成原生问答的目标笔记本", 409)
        action = next((i for i in knowledge_studio.manifest()["items"] if i["key"] == draft.action), None)
        if not action or action["create"] != "adapter":
            raise Problem("action", "当前适配器无法创建该产物，请查看能力清单", 409)
        provider = self.workspace.provider
        if provider is None:
            raise Problem("provider", "需要桌面宿主", 409)
        catalog, _ = await provider.catalog()
        entry = next((e for e in catalog if e.entry == draft.entry), None)
        if not entry:
            raise Problem("stale", "请重新核对笔记本", 409)
        nb, account = await provider.bind(entry)
        if nb["role"] not in ("owner", "editor"):
            raise Problem("permission", "当前账号没有编辑权限，本操作不会修改共享范围", 403)
        # 先检查台账中的所有者是否唯一。提交时原有协作引擎会再在线核验。
        owner = await collaboration.notebook_owner(nb["id"])
        if owner["remote_notebook_id"] != nb["remote_notebook_id"]:
            raise Problem("identity", "归属信息已变化，请重新同步", 409)
        if draft.action == "cinematic_video" and (account["tier"] != "ultra" or not account["tier_verified_at"]):
            raise Problem("tier", "电影级视频需要已核验的 Ultra 账号", 409)
        info = {
            "run_id": draft.run_id, "entry": entry.entry, "row_id": entry.row_id, "title": entry.title,
            "account_id": account["id"], "executor": account["alias"], "owner_id": owner["account_id"],
            "action": draft.action, "artifact": action["title"], "source_ids": item["used_sources"],
            "instructions": string(draft.instructions, "提交正文", 10_000),
            "grants": False, "change_link": False, "language": "zh_Hans",
        }
        return {**info, "approval": digest(canonical(info))}

    async def submit(self, data: Submission) -> dict:
        key = request_key(data.request_id)
        if not data.confirmed:
            raise Problem("approval", "请确认目标、正文与额度消耗", 409)
        preview = await self.plan(data)
        if data.approval != preview["approval"]:
            raise Problem("approval", "提交内容或身份已变化，请重新预览", 409)
        body = collaboration.BorrowRequest(
            request_id="knowledge-" + key, executor_account_id=preview["account_id"],
            auto_grant_editor=False, ensure_public=False, actions=[preview["action"]],
            language=preview["language"], instructions=preview["instructions"], source_ids=preview["source_ids"],
        )
        try:
            result = await collaboration.borrow(preview["row_id"], body, run_scheduler_tick)
        except HTTPException:
            raise
        except Exception as exc:
            raise Problem("uncertain", "未收到明确回执，请先用原编号查询任务", 502) from exc
        return {"request_id": key, "batch_id": result["batch_id"], "submitted": True,
                "replayed": result.get("replayed", False)}

    async def status(self, key: str) -> dict[str, Any]:
        batch = await fetch_one("SELECT batch_id FROM studio_batches WHERE request_id=?", ("knowledge-"+request_key(key),))
        if not batch:
            raise Problem("not_found", "尚无此提交回执，请核对队列与审计", 404)
        tasks = await fetch_all("SELECT id,status,task_type,est_cost_pct,actual_delta_5h_pct FROM tasks "
                                "WHERE batch_id=? ORDER BY id", (batch["batch_id"],))
        return {"request_id": key, "batch_id": batch["batch_id"], "tasks": tasks}
