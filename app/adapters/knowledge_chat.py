"""Fleet Core 的原生问答适配器。仅使用宿主已授权的独立 CH2 配置。"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
import logging
import os
from pathlib import Path
import re

from fleet_core.contracts import Problem
from notebooklm.options import RetryOptions
from notebooklm.types import AskResult, DriveSourceStatus

from . import nlm_py_adapter as sdk

# 关闭 SDK 中可配置的 429、5xx 与网络重试。流式问答的读取超时由 SDK 禁止重放。
_CONFIG = replace(sdk._CLIENT_CONFIG, retry=RetryOptions(rate_limit_max_retries=0,
                                                        server_error_max_retries=0))
_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_URL = re.compile(r"(?:https?|file)://[^\s]+", re.I)
_PRIVATE = ContextVar("fleet_private_chat", default=False)


@contextmanager
def _private_logs():
    # SDK 在会话读回失败时可能记录回答预览，httpx 的请求行包含网址。
    # 每次调用的过滤器只屏蔽本上下文，不全局改日志级别或影响并行任务。
    def allowed(_record):
        return not _PRIVATE.get()

    loggers = [logging.getLogger(name) for name in (
        "notebooklm._chat.api", "notebooklm._chat", "notebooklm._rpc_executor",
        "notebooklm._core", "notebooklm.auth", "notebooklm.middleware.tracing", "httpx",
    )]
    token = _PRIVATE.set(True)
    for logger in loggers:
        logger.addFilter(allowed)
    try:
        yield
    finally:
        for logger in loggers:
            logger.removeFilter(allowed)
        _PRIVATE.reset(token)


def _check_context(profile: str, remote: str, email: str) -> None:
    if (not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", profile)
            or not isinstance(remote, str) or not _ID.fullmatch(remote)
            or not isinstance(email, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+", email.strip())
            or email.strip().casefold().endswith("@pending.local")):
        raise Problem("identity", "请先确认账号配置和笔记本身份", 409)
    # 禁止意外回落到另一个服务的全局配置或环境注入的身份。
    home = Path(os.environ.get("NOTEBOOKLM_HOME") or "")
    path = home / "profiles" / profile
    if (not home.is_absolute() or os.environ.get("NOTEBOOKLM_AUTH_JSON")
            or (os.name == "nt" and home.drive.casefold() != "d:") or path != path.resolve()):
        raise Problem("profile", "请在独立的桌面授权目录中完成 CH2 登录", 409)


async def _check_email(client, email: str) -> None:
    # SDK 优先返回此配置绑定的邮箱，缺失时才在线查询。另用同一客户端实时核验目标来源。
    actual = await client.get_account_email(live_fallback=True)
    if not isinstance(actual, str) or actual.strip().casefold() != email.strip().casefold():
        raise Problem("identity", "CH2 登录身份与登记账号不一致，请重新核验", 403)


def _text(value: str | None) -> str | None:
    return _URL.sub("〔链接已隐藏〕", value) if value else None


def _answer(result: AskResult, titles: dict[str, str], chosen: tuple[str, ...],
            conversation_id: str | None) -> dict:
    if (not result.answer.strip() or not _ID.fullmatch(result.conversation_id)
            or (conversation_id is not None and conversation_id != result.conversation_id)
            or type(result.turn_number) is not int or result.turn_number < 1):
        raise ValueError("无法确认会话")
    references = []
    for index, ref in enumerate(result.references or [], 1):
        if ref.source_id not in chosen:
            raise ValueError("引用超出已选范围")
        start, end = ref.start_char, ref.end_char
        if (type(start) is not int or type(end) is not int or not 0 <= start <= end):
            start = end = None
        number = ref.citation_number
        references.append({
            "source_id": ref.source_id, "title": titles[ref.source_id],
            "number": number if type(number) is int and number > 0 else index,
            "quote": _text(ref.cited_text), "start": start, "end": end, "unit": "utf16",
        })
    return {"answer": _text(result.answer), "conversation_id": result.conversation_id,
            "turn": result.turn_number, "used_sources": list(chosen), "references": references}


async def _call(profile: str, remote: str, email: str, prompt: str | None,
                source_ids: tuple[str, ...] | None, conversation_id: str | None):
    sent = False
    try:
        _check_context(profile, remote, email)
        with _private_logs():
            async with asyncio.timeout(85), sdk._get_lock(profile), sdk.NotebookLMClient.from_storage(
                profile=profile, config=_CONFIG
            ) as client:
                await _check_email(client, email)
                rows = await client.sources.list(remote, strict=True)
                titles = {}
                for row in rows:
                    if row.is_ready and row.drive_status in (None, DriveSourceStatus.ACTIVE):
                        if not _ID.fullmatch(row.id) or row.id in titles:
                            raise Problem("source", "无法准确识别来源，请刷新后再试", 409)
                        titles[row.id] = _text(row.title) or "未命名来源"
                if prompt is None:
                    return [{"id": key, "title": title} for key, title in titles.items()]

                chosen = tuple(titles) if source_ids is None else source_ids
                if not chosen or (source_ids is None and len(titles) != len(rows)):
                    raise Problem("source", "部分来源尚未就绪或已失效，请明确选择可用来源", 409)
                if not set(chosen) <= titles.keys():
                    raise Problem("source", "所选来源已变更或无法访问，请重新选择", 409)
                if conversation_id is not None:
                    current = await client.chat.get_conversation_id(remote)
                    if current != conversation_id:
                        raise Problem("follow", "原生会话已变更，已停止续聊", 409)
                await _check_email(client, email)
                # 未指定会话时遵循原生最近对话语义。绝不删除历史来模拟新会话。
                sent = True
                result = await client.chat.ask(
                    remote, prompt, source_ids=list(chosen), conversation_id=conversation_id
                )
                return _answer(result, titles, chosen, conversation_id)
    except Problem:
        if not sent:
            raise
    except Exception:
        if not sent:
            raise Problem("unavailable", "无法核验 CH2 身份或来源，请检查授权与网络", 502) from None
    # 读回失败、收尾超时、范围不符均可能已经消耗额度。不得自动重发。
    raise Problem("uncertain", "问答已发起但结果无法核实，请先核对原生会话，勿重复提交", 502)


async def sources(profile: str, remote: str, email: str) -> list[dict]:
    """列出当前可选的来源，仅包含 ID 和标题。"""
    return await _call(profile, remote, email, None, None, None)


async def ask(profile: str, remote: str, email: str, prompt: str,
              source_ids: tuple[str, ...] | None, conversation_id: str | None) -> dict:
    """明确选择全部时传 None。续聊必须由核心传入上次实际使用的来源。"""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4096:
        raise Problem("invalid", "问题不能为空，最多 4096 个字符")
    if source_ids is not None and (
        not isinstance(source_ids, tuple) or not source_ids or len(source_ids) > 1000
        or any(not isinstance(key, str) or not _ID.fullmatch(key) for key in source_ids)
        or len(set(source_ids)) != len(source_ids)
    ):
        raise Problem("source", "请明确选择不重复的来源", 409)
    if conversation_id is not None and (
        source_ids is None or not isinstance(conversation_id, str) or not _ID.fullmatch(conversation_id)
    ):
        raise Problem("follow", "续聊需要原会话和原来源范围", 409)
    return await _call(profile, remote, email, prompt, source_ids, conversation_id)
