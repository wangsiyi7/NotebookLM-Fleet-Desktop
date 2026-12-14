"""桌面知识工作区的本机协议。与独立网页共用版本和动作名。"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from fleet_core import PROTOCOL
from fleet_core.contracts import Problem

from ..core.knowledge import current_workspace
from ..core.knowledge_handoff import StudioHandoff
from ..core.local_access import require_local

router = APIRouter(prefix=f"/api/knowledge/v{PROTOCOL}", tags=["knowledge"])
MAX_BYTES = 9_000_000


def _error(problem: Problem) -> JSONResponse:
    return JSONResponse({"error": problem.code, "detail": str(problem)}, status_code=problem.status)


async def _args(request: Request) -> dict[str, Any]:
    require_local(request)
    if request.headers.get("sec-fetch-site", "none") not in {"same-origin", "none"}:
        raise HTTPException(403, "只接受当前工作区发起的操作")
    if request.headers.get("x-fleet-workspace") != str(PROTOCOL):
        raise HTTPException(403, "请使用当前版本的工作区")
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "需要 JSON 格式")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "工作区请求过大")
        body.extend(chunk)
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise HTTPException(400, "无法解析 JSON 参数") from exc
    if not isinstance(data, dict):
        raise HTTPException(400, "操作参数需要 JSON 对象")
    return data


@router.post("/{operation}", response_model=None)
async def command(operation: str, request: Request):
    args = await _args(request)
    try:
        ws = current_workspace()
        if operation == "catalog.sources":
            if set(args) != {"entry"}:
                raise Problem("arguments", "请指定一条访问关系")
            return await ws.provider.metadata(args["entry"])
        if operation in {"studio.plan", "studio.submit", "studio.status"}:
            return await StudioHandoff(ws).command(operation, args)
        if operation == "terminal.event":
            return await ws.key(args)
        result = await ws.command(operation, args)
        if operation in ("capabilities.list", "workspace.state"):
            caps = result if operation == "capabilities.list" else result["capabilities"]
            caps["operations"] = [*caps["operations"], "catalog.sources", "studio.plan", "studio.submit", "studio.status"]
        return result
    except Problem as exc:
        return _error(exc)
    except (ValidationError, TypeError, ValueError, RecursionError):
        return _error(Problem("invalid", "操作参数无效，请检查输入与当前选择"))
    except (OSError, sqlite3.Error):
        return _error(Problem("storage", "暂时无法读取工作区，请检查数据目录", 503))
