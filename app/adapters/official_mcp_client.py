"""Official Nov 2026 Gemini Notebook Remote MCP client (delegated to notebooklm-unified-api).

All Streamable HTTP JSON-RPC 2.0 transport, SSE/JSON parsing, retry, and tool
wrappers live canonically in `notebooklm_unified_api.channels.official_mcp`.
This module bridges NotebookLM-Fleet's per-account OAuth token store to it.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from notebooklm_unified_api.channels import official_mcp as _upstream_mcp
from notebooklm_unified_api.channels.official_mcp import (
    MCP_PROTOCOL_VERSION,
    OFFICIAL_MCP_URL,
    _base_headers,
    _extract_error_text,
    _extract_tool_payload,
    _normalize_notebook_name,
    _parse_mcp_http_response,
)
from notebooklm_unified_api.config import GatewayConfig

from . import official_api

__all__ = [
    "MCP_PROTOCOL_VERSION",
    "OFFICIAL_MCP_URL",
    "_base_headers",
    "_extract_error_text",
    "_extract_tool_payload",
    "_normalize_notebook_name",
    "_parse_mcp_http_response",
    "probe_official_mcp",
    "call_official_mcp_tool",
    "mcp_list_notebooks",
    "mcp_create_notebook",
    "mcp_create_source_url",
    "mcp_create_source_text",
    "mcp_list_sources",
    "mcp_get_source",
]


def _cfg(project_id: str = "", proxy: str | None = None) -> GatewayConfig:
    return GatewayConfig(
        project_id=(project_id or "").strip(),
        proxy_url=(proxy or "").strip(),
    )


async def _resolve_token(alias: str, access_token: str | None, proxy: str | None) -> str:
    if access_token:
        return access_token
    return await asyncio.to_thread(official_api._load_and_refresh_token, alias, proxy=proxy)


async def probe_official_mcp(
    mcp_url: str = OFFICIAL_MCP_URL,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    """Run live Streamable HTTP initialize + tools/list against Google's official remote MCP."""
    return await _upstream_mcp.probe_official_mcp(
        mcp_url,
        transport=transport,
        proxy=proxy,
    )


async def call_official_mcp_tool(
    alias: str,
    project_id: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    mcp_url: str = OFFICIAL_MCP_URL,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    """Execute an authenticated tools/call request against Google's official remote MCP."""
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = await _resolve_token(alias, access_token, proxy)
    return await _upstream_mcp.call_official_mcp_tool(
        _cfg(project_id=project_id, proxy=proxy),
        tool_name,
        arguments,
        mcp_url=mcp_url,
        transport=transport,
        access_token=token,
    )


async def mcp_list_notebooks(
    alias: str,
    project_id: str,
    *,
    filter_expr: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = await _resolve_token(alias, access_token, proxy)
    return await _upstream_mcp.list_notebooks(
        _cfg(project_id=project_id, proxy=proxy),
        filter_expr=filter_expr,
        transport=transport,
        access_token=token,
    )


async def mcp_create_notebook(
    alias: str,
    project_id: str,
    display_name: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = await _resolve_token(alias, access_token, proxy)
    return await _upstream_mcp.create_notebook(
        _cfg(project_id=project_id, proxy=proxy),
        display_name,
        transport=transport,
        access_token=token,
    )


async def mcp_create_source_url(
    alias: str,
    project_id: str,
    notebook_name: str,
    url: str,
    display_name: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = await _resolve_token(alias, access_token, proxy)
    return await _upstream_mcp.create_source_url(
        _cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        url,
        display_name=display_name,
        transport=transport,
        access_token=token,
    )


async def mcp_create_source_text(
    alias: str,
    project_id: str,
    notebook_name: str,
    display_name: str,
    content: str,
    *,
    mime_type: str = "text/markdown",
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = await _resolve_token(alias, access_token, proxy)
    return await _upstream_mcp.create_source_text(
        _cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        display_name,
        content,
        mime_type=mime_type,
        transport=transport,
        access_token=token,
    )


async def mcp_list_sources(
    alias: str,
    project_id: str,
    notebook_name: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = await _resolve_token(alias, access_token, proxy)
    return await _upstream_mcp.list_sources(
        _cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        transport=transport,
        access_token=token,
    )


async def mcp_get_source(
    alias: str,
    project_id: str,
    source_name: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = await _resolve_token(alias, access_token, proxy)
    return await _upstream_mcp.get_source(
        _cfg(project_id=project_id, proxy=proxy),
        source_name,
        transport=transport,
        access_token=token,
    )
