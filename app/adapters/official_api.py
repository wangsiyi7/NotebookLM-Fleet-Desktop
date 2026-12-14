"""Channel 1 adapter: Official Nov 2026 Gemini Notebook Personal Beta REST API."""

from __future__ import annotations

import asyncio
import html
import json
import mimetypes
import random
import threading
import time
import wsgiref.simple_server
import wsgiref.util
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import requests
from google.auth.exceptions import TransportError as GoogleAuthTransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import (
    InstalledAppFlow,
    _ExclusiveWSGIServer,
    _WSGIRequestHandler,
)

from ..config import (
    DEFAULT_OAUTH_CLIENT_ID,
    DEFAULT_OAUTH_PROJECT_ID,
    get_client_secret_path,
    get_oauth_token_path,
    get_settings,
)

BASE_URL = "https://notebook.googleapis.com/v1"
UPLOAD_BASE_URL = "https://notebook.googleapis.com/upload/v1"
SCOPES = ["https://www.googleapis.com/auth/notebook"]


def has_client_secret() -> bool:
    """Return True when Google Cloud Desktop OAuth client_secret.json is installed."""
    path = get_client_secret_path()
    return path.exists() and path.is_file()


def get_client_secret_summary() -> dict[str, Any]:
    """Return non-sensitive metadata about the installed client_secret.json (never exposes secret)."""
    path = get_client_secret_path()
    if not path.exists() or not path.is_file():
        return {"present": False, "type": "", "project_id": "", "client_id": "", "client_id_preview": ""}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"present": True, "type": "invalid", "project_id": "", "client_id": "", "client_id_preview": ""}
    if not isinstance(parsed, dict):
        return {"present": True, "type": "invalid", "project_id": "", "client_id": "", "client_id_preview": ""}
    kind = "installed" if "installed" in parsed else ("web" if "web" in parsed else "")
    section = parsed.get(kind) if kind and isinstance(parsed.get(kind), dict) else {}
    cid = str(section.get("client_id") or "").strip()
    pid = str(section.get("project_id") or "").strip()
    preview = f"{cid[:16]}...{cid[-12:]}" if len(cid) > 32 else cid
    return {
        "present": True,
        "type": kind or "unknown",
        "project_id": pid,
        "client_id": cid,
        "client_id_preview": preview,
        "has_secret": bool(str(section.get("client_secret") or "").strip()),
    }


def save_client_secret_fields(
    client_secret: str,
    *,
    client_id: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Assemble and persist Desktop OAuth client_secret.json from prefilled IDs + manual secret."""
    cfg = get_settings()
    clean_secret = (client_secret or "").strip()
    if not clean_secret or clean_secret == "<MANUAL_CLIENT_SECRET_HERE>":
        raise ValueError("请人工填入真实的 Google OAuth client_secret 密钥")
    resolved_client_id = (client_id or "").strip() or cfg.official_oauth_client_id or DEFAULT_OAUTH_CLIENT_ID
    resolved_project_id = (project_id or "").strip() or cfg.official_api_project_id or DEFAULT_OAUTH_PROJECT_ID
    if not resolved_client_id or not resolved_project_id:
        raise ValueError("请填写自己项目的 OAuth 客户端 ID 和项目 ID，或直接上传客户端 JSON")
    payload = {
        "installed": {
            "client_id": resolved_client_id,
            "project_id": resolved_project_id,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
            "client_secret": clean_secret,
            "redirect_uris": ["http://localhost"],
        }
    }
    return save_client_secret_content(json.dumps(payload, ensure_ascii=False, indent=2))


def save_client_secret_content(raw_json: str) -> dict[str, Any]:
    """Validate and save Google Cloud OAuth client_secret.json content."""
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 格式无效: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError("client_secret.json 必须是 JSON 对象")

    kind = "installed" if "installed" in parsed else ("web" if "web" in parsed else None)
    if kind is None or not isinstance(parsed[kind], dict):
        raise ValueError("缺少 'installed'（推荐 Desktop app）或 'web' OAuth 客户端配置字段")

    section = parsed[kind]
    client_id = str(section.get("client_id") or "").strip()
    client_secret = str(section.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise ValueError("OAuth 配置中缺少 client_id 或 client_secret")

    dest = get_client_secret_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    preview = f"{client_id[:16]}...{client_id[-12:]}" if len(client_id) > 32 else client_id
    return {
        "saved": True,
        "type": kind,
        "project_id": str(section.get("project_id") or "").strip(),
        "client_id_preview": preview,
        "path": str(dest),
    }


def check_oauth_status(alias: str) -> str:
    """Check whether per-account OAuth token exists and is usable/refreshable."""
    if not has_client_secret():
        return "not_configured"
    token_path = get_oauth_token_path(alias)
    if not token_path.exists():
        return "not_configured"
    try:
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    except (OSError, ValueError):
        return "error"
    if creds.valid or creds.refresh_token:
        return "ok"
    return "expired"


_PENDING_OAUTH_LOCK = threading.Lock()
_PENDING_OAUTH_SERVERS: dict[str, Any] = {}
_LAST_OAUTH_ERRORS: dict[str, str] = {}


def get_last_oauth_error(alias: str) -> str:
    """Return the most recent OAuth callback/token-exchange error for this alias, if any."""
    with _PENDING_OAUTH_LOCK:
        return _LAST_OAUTH_ERRORS.get(alias, "")


def set_last_oauth_error(alias: str, err: str) -> None:
    with _PENDING_OAUTH_LOCK:
        _LAST_OAUTH_ERRORS[alias] = err


def clear_last_oauth_error(alias: str) -> None:
    with _PENDING_OAUTH_LOCK:
        _LAST_OAUTH_ERRORS.pop(alias, None)


def close_pending_oauth_server(alias: str) -> None:
    """Close any previously listening OAuth loopback server for this account alias."""
    with _PENDING_OAUTH_LOCK:
        srv = _PENDING_OAUTH_SERVERS.pop(alias, None)
    if srv is not None:
        try:
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass


class _OAuthCallbackWSGIApp:
    """Minimal loopback WSGI handler returning a friendly UTF-8 HTML page."""

    def __init__(self, alias: str, *, return_port: int = 8765) -> None:
        self.alias = alias
        port = return_port if type(return_port) is int and 1 <= return_port <= 65535 else 8765
        self.dashboard = f"http://127.0.0.1:{port}/?tab=panelLedger"
        self.last_request_uri: str | None = None

    def __call__(self, environ: dict[str, Any], start_response: Any) -> list[bytes]:
        req_uri = wsgiref.util.request_uri(environ)
        path_info = str(environ.get("PATH_INFO") or "")
        if path_info == "/favicon.ico":
            start_response("204 No Content", [])
            return [b""]

        self.last_request_uri = req_uri
        safe_alias = html.escape(self.alias)
        has_err = "error=" in req_uri
        if has_err:
            body_html = (
                "<!DOCTYPE html><meta charset='utf-8'>"
                "<body style='font-family:sans-serif;padding:40px;line-height:1.7;background:#f5f3ee;color:#20241f'>"
                "<h2>❌ 官方 API 授权未完成</h2>"
                f"<p>账号 <b>{safe_alias}</b> 授权被取消或拒绝，请返回控制面板重试。</p>"
                f"<p><a rel='noreferrer' href='{self.dashboard}' style='display:inline-block;padding:10px 16px;background:#136f63;color:#fff;border-radius:8px;text-decoration:none'>返回 NotebookLM-Fleet 控制面板</a></p>"
                "</body>"
            )
        else:
            body_html = (
                "<!DOCTYPE html><meta charset='utf-8'>"
                "<body style='font-family:sans-serif;padding:40px;line-height:1.7;background:#f5f3ee;color:#20241f'>"
                "<h2>已收到 Gemini Notebook API 授权回调</h2>"
                f"<p>账号 <b>{safe_alias}</b> 的授权正在核验。请回到本机客户端，点「只读检测全部」确认实际访问结果。</p>"
                f"<p><a rel='noreferrer' href='{self.dashboard}' style='display:inline-block;padding:10px 16px;background:#136f63;color:#fff;border-radius:8px;text-decoration:none'>返回 NotebookLM-Fleet 控制面板</a></p>"
                "</body>"
            )
        start_response("200 OK", [("Content-Type", "text/html; charset=utf-8")])
        return [body_html.encode("utf-8")]


def start_oauth_flow_for_account(
    alias: str,
    *,
    timeout_seconds: int = 1800,
    proxy: str | None = None,
    return_port: int = 8765,
    login_hint: str | None = None,
) -> tuple[str, int, Callable[[], dict[str, Any]]]:
    """Bind a loopback OAuth callback server immediately and return (auth_url, port, finish_fn)."""
    secret_path = get_client_secret_path()
    if not secret_path.exists():
        raise FileNotFoundError(
            f"缺少 {secret_path}。请先在 Google Cloud Console 创建桌面端 OAuth 客户端并下载 JSON 保存到此路径。"
        )

    close_pending_oauth_server(alias)
    clear_last_oauth_error(alias)
    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
    clean_proxy = (proxy or "").strip()
    if clean_proxy:
        flow.oauth2session.proxies = {"http": clean_proxy, "https": clean_proxy}

    wsgi_app = _OAuthCallbackWSGIApp(alias, return_port=return_port)
    local_server = wsgiref.simple_server.make_server(
        "localhost",
        0,
        wsgi_app,
        server_class=_ExclusiveWSGIServer,
        handler_class=_WSGIRequestHandler,
    )
    port = int(local_server.server_port)
    with _PENDING_OAUTH_LOCK:
        _PENDING_OAUTH_SERVERS[alias] = local_server

    flow.redirect_uri = f"http://localhost:{port}/"
    extra = {"login_hint": login_hint} if login_hint and "@" in login_hint else {}
    auth_url, _ = flow.authorization_url(prompt="select_account consent", access_type="offline", **extra)

    def finish_flow() -> dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds
        try:
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                local_server.timeout = min(remaining, 30.0)
                local_server.handle_request()
                if wsgi_app.last_request_uri and (
                    "code=" in wsgi_app.last_request_uri or "error=" in wsgi_app.last_request_uri
                ):
                    break

            if not wsgi_app.last_request_uri:
                raise TimeoutError("等待 Google OAuth 浏览器回调超时（30 分钟），请重新点击授权链接。")

            authorization_response = wsgi_app.last_request_uri
            if authorization_response.startswith("http://"):
                authorization_response = "https://" + authorization_response[len("http://") :]

            flow.fetch_token(authorization_response=authorization_response)
            creds = flow.credentials
            token_path = get_oauth_token_path(alias)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(creds.to_json(), encoding="utf-8")
            clear_last_oauth_error(alias)
            return {"status": "ok", "alias": alias, "token_path": str(token_path)}
        except Exception as exc:
            set_last_oauth_error(alias, format_exception(exc))
            raise
        finally:
            with _PENDING_OAUTH_LOCK:
                if _PENDING_OAUTH_SERVERS.get(alias) is local_server:
                    _PENDING_OAUTH_SERVERS.pop(alias, None)
            try:
                local_server.server_close()
            except Exception:  # noqa: BLE001
                pass

    return auth_url, port, finish_flow


def run_oauth_flow_for_account(alias: str) -> dict[str, Any]:
    """Run local browser OAuth 2.0 consent flow for one personal Google account."""
    secret_path = get_client_secret_path()
    if not secret_path.exists():
        raise FileNotFoundError(
            f"缺少 {secret_path}。请先在 Google Cloud Console 创建桌面端 OAuth 客户端并下载 JSON 保存到此路径。"
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
    creds = flow.run_local_server(port=0, prompt="select_account consent")
    token_path = get_oauth_token_path(alias)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    return {"status": "ok", "alias": alias, "token_path": str(token_path)}


def _load_and_refresh_token(alias: str, *, proxy: str | None = None) -> str:
    token_path = get_oauth_token_path(alias)
    if not token_path.exists():
        raise RuntimeError(f"账号 {alias} 尚未完成官方 API OAuth 授权 ({token_path})")
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            clean_proxy = (proxy or "").strip()
            last_exc: Exception | None = None
            for attempt in range(3):
                session = requests.Session()
                try:
                    if clean_proxy:
                        session.proxies = {"http": clean_proxy, "https": clean_proxy}
                    creds.refresh(Request(session=session))
                    last_exc = None
                    break
                except (GoogleAuthTransportError, requests.RequestException, TimeoutError, OSError) as exc:
                    last_exc = exc
                    if attempt < 2:
                        time.sleep(0.5 * (attempt + 1))
                finally:
                    session.close()
            if last_exc is not None:
                raise RuntimeError(f"刷新 OAuth 令牌失败: {format_exception(last_exc)}") from last_exc
            token_path.write_text(creds.to_json(), encoding="utf-8")
        else:
            raise RuntimeError(f"账号 {alias} 的 OAuth token 已失效且无法刷新，请重新授权")
    if not creds.token:
        raise RuntimeError(f"账号 {alias} 未获取到有效 access_token")
    return creds.token


from notebooklm_unified_api.channels import official_rest as _upstream_rest
from notebooklm_unified_api.channels.official_rest import (
    _format_http_error,
    _normalize_notebook_path,
    format_exception,
    make_async_client,
)
from notebooklm_unified_api.config import GatewayConfig


def _gateway_cfg(project_id: str = "", proxy: str | None = None) -> GatewayConfig:
    return GatewayConfig(
        project_id=(project_id or "").strip(),
        proxy_url=(proxy or "").strip(),
    )


async def probe_rest_reachability(
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    """Probe network/TLS reachability of https://notebook.googleapis.com/v1/notebooks."""
    return await _upstream_rest.probe_rest_reachability(
        transport=transport,
        proxy=proxy,
    )


async def _request(
    alias: str,
    project_id: str,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    max_retries: int = 3,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest._request(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        method,
        path,
        json_body=json_body,
        params=params,
        max_retries=max_retries,
        transport=transport,
        access_token=token,
    )


async def list_notebooks(
    alias: str,
    project_id: str,
    *,
    filter_expr: str | None = None,
    page_size: int = 50,
    page_token: str | None = None,
    fetch_all: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    items = await _upstream_rest.list_notebooks(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        filter_expr=filter_expr,
        page_size=page_size,
        page_token=page_token,
        fetch_all=fetch_all,
        transport=transport,
        access_token=token,
    )
    # 个人版 notebooks.list 只证明可见。不能由此推断持有人或编辑权限。
    for nb in items:
        nb.setdefault("is_owner", False)
        nb.setdefault("role", "unknown")
    return items


async def get_notebook(
    alias: str,
    project_id: str,
    notebook_name: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.get_notebook(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        transport=transport,
        access_token=token,
    )


async def create_notebook(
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
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.create_notebook(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        display_name,
        transport=transport,
        access_token=token,
    )


async def update_notebook(
    alias: str,
    project_id: str,
    notebook_name: str,
    display_name: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.update_notebook(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        display_name,
        transport=transport,
        access_token=token,
    )


async def list_sources(
    alias: str,
    project_id: str,
    notebook_name: str,
    *,
    page_size: int = 50,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.list_sources(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        page_size=page_size,
        transport=transport,
        access_token=token,
    )


async def source_directory(alias: str, project_id: str, notebook_name: str, *,
                           proxy: str | None = None) -> list[dict[str, Any]]:
    """完整读取官方目录。页令牌只在本轮调用中使用，失败不返回截断清单。"""
    import re
    remote = notebook_name.removeprefix("notebooks/")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", remote):
        raise ValueError("笔记本标识无效")
    params: dict[str, Any] = {"pageSize": 100}
    rows: list[dict[str, Any]] = []
    pages: set[str] = set()
    while True:
        page = await _request(alias, project_id, "GET", f"notebooks/{remote}/sources",
                              params=dict(params), proxy=proxy, max_retries=1)
        items = page.get("sources", [])
        if not isinstance(items, list) or not all(isinstance(s, dict) for s in items):
            raise ValueError("来源目录格式无法识别")
        rows.extend(items)
        cursor = page.get("nextPageToken")
        if not cursor:
            return rows
        if not isinstance(cursor, str) or cursor in pages or len(pages) >= 1000:
            raise ValueError("来源目录分页未能完整核对")
        pages.add(cursor)
        params["pageToken"] = cursor


async def get_source(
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
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.get_source(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        source_name,
        transport=transport,
        access_token=token,
    )


async def create_source_url(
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
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.create_source_url(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        url,
        display_name=display_name,
        transport=transport,
        access_token=token,
    )


async def create_source_text(
    alias: str,
    project_id: str,
    notebook_name: str,
    title: str,
    text: str,
    *,
    mime_type: str = "text/markdown",
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.create_source_text(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        title,
        text,
        mime_type=mime_type,
        transport=transport,
        access_token=token,
    )


async def upload_source_file(
    alias: str,
    project_id: str,
    notebook_name: str,
    file_path: str | Path,
    *,
    display_name: str | None = None,
    mime_type: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    """Upload a local binary/text file (<= 200 MiB) via the official /upload/v1 endpoint."""
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.upload_source_file(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        notebook_name,
        file_path,
        display_name=display_name,
        mime_type=mime_type,
        transport=transport,
        access_token=token,
    )


async def wait_source_active(
    alias: str,
    project_id: str,
    source_name: str,
    *,
    timeout_sec: float = 60.0,
    poll_interval: float = 2.0,
    transport: httpx.AsyncBaseTransport | None = None,
    access_token: str | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    """Poll get_source until state reaches ACTIVE or FAILED."""
    if not project_id.strip():
        raise ValueError("尚未配置 official_api_project_id")
    token = access_token or await asyncio.to_thread(_load_and_refresh_token, alias, proxy=proxy)
    return await _upstream_rest.wait_source_active(
        _gateway_cfg(project_id=project_id, proxy=proxy),
        source_name,
        timeout_sec=timeout_sec,
        poll_interval=poll_interval,
        transport=transport,
        access_token=token,
    )
