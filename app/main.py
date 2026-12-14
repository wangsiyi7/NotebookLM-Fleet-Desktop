"""FastAPI entrypoint for NotebookLM-Fleet control panel and background workers."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .adapters import nlm_py_adapter, official_api
from .adapters.baidupan_adapter import auth_manager as baidu_auth_manager
from .api.accounts import router as accounts_router
from .api.browser_usage import router as browser_usage_router
from .api.cloud_bridge import router as cloud_bridge_router
from .api.colab import router as colab_router
from .api.drive import router as drive_router
from .api.inventory import router as inventory_router
from .api.knowledge import router as knowledge_router
from .api.official import router as official_router
from .api.system import router as system_router
from .api.tasks import router as tasks_router
from .api.workspace import router as workspace_router

try:
    from colab_cloud_relay import create_colab_relay_router as _create_colab_relay_router
except ImportError:  # pragma: no cover - optional external plugin package
    _create_colab_relay_router = None
from . import __version__
from .config import get_settings
from .core.cloud_bridge import cloud_bridge_engine
from .core.drive_hub import ensure_hub_structure
from .core.net_env import configure_network
from .core import maintenance
from .core.desktop_settings import validate_changes
from .core.local_access import require_local
from .core.discovery import finish_discovery, import_authorized_profiles
from .core.quota_poller import quota_poller_loop
from .core.scheduler import cancel_background_tasks, scheduler_loop
from .core.win_runtime import get_resource_path
from .db import (
    STUDIO_ROLLUP_SQL,
    execute,
    fetch_all,
    get_accounts_with_latest_quota,
    get_settings_map,
    init_db,
    set_settings_map,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


class SettingsUpdate(BaseModel):
    updates: dict[str, Any]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_network()
    cfg = get_settings()
    app.state.restore_message = await maintenance.activate_pending()
    await init_db(settings=cfg)
    # 中断的协作请求只能核对原任务，永不自动重提或改派。
    await execute(
        """
        UPDATE tasks
           SET status = CASE WHEN remote_task_id IS NULL THEN 'failed' ELSE 'deferred_later' END,
               error_msg = CASE WHEN remote_task_id IS NULL THEN '中断时未收到任务编号，请先核对云端，避免重复扣额' END,
               result_text = CASE WHEN remote_task_id IS NOT NULL THEN '已恢复云端编号，等待同步结果' END
         WHERE status = 'running' AND batch_id IN (SELECT batch_id FROM studio_batches)
        """
    )
    # Recover ordinary jobs using the existing restart policy.
    await execute(
        """
        UPDATE tasks
           SET status = 'pending',
               assigned_account_id = NULL,
               started_at = NULL,
               error_msg = '上次服务重启中断，已自动恢复待调度'
         WHERE status = 'running'
        """
    )
    await cloud_bridge_engine.recover_interrupted_jobs()
    settings_map = await get_settings_map()
    configure_network(settings_map)
    if len((settings_map.get("cookie_heartbeat_token") or "").strip()) < 24:
        await set_settings_map({"cookie_heartbeat_token": secrets.token_hex(24)})
    with contextlib.suppress(OSError):
        ensure_hub_structure(settings_map["drive_hub_root"])

    stop_event = asyncio.Event()
    app.state.poll_reconfigure = asyncio.Event()
    bg_tasks: list[asyncio.Task[None]] = []
    if not cfg.fleet_disable_workers:
        if settings_map["browser_auto_register"] == "true" and not await fetch_all("SELECT 1 FROM accounts LIMIT 1"):
            bg_tasks.append(asyncio.create_task(import_authorized_profiles()))
        bg_tasks.append(asyncio.create_task(quota_poller_loop(stop_event, reconfigure=app.state.poll_reconfigure)))
        from .core.studio_audit import monitor
        bg_tasks.append(asyncio.create_task(scheduler_loop(stop_event)))
        bg_tasks.append(asyncio.create_task(monitor(stop_event)))
    app.state.stop_event = stop_event
    app.state.bg_tasks = bg_tasks
    try:
        yield
    finally:
        stop_event.set()
        for t in bg_tasks:
            t.cancel()
        if bg_tasks:
            await asyncio.gather(*bg_tasks, return_exceptions=True)
        await finish_discovery()
        await cancel_background_tasks()


app = FastAPI(title="NotebookLM-Fleet 桌面工作区", version=__version__, lifespan=lifespan)

# Allow local Chrome/Edge MV3 companion extension & localhost origins cleanly for zero-touch keepalive.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(chrome-extension://[a-z]{32}|moz-extension://[a-f0-9-]+|http://127\.0\.0\.1(:\d+)?|http://localhost(:\d+)?)$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Fleet-Heartbeat-Token"],
)

app.include_router(accounts_router)
app.include_router(browser_usage_router)
app.include_router(inventory_router)
app.include_router(knowledge_router)
app.include_router(tasks_router)
app.include_router(drive_router)
app.include_router(workspace_router)
app.include_router(official_router)
app.include_router(cloud_bridge_router)
app.include_router(colab_router)
app.include_router(system_router)
if _create_colab_relay_router is not None:
    app.include_router(_create_colab_relay_router(prefix="/api/colab-relay"))

_STATIC_DIR = get_resource_path("web/static")
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


@app.middleware("http")
async def _no_cache_static_middleware(request: Request, call_next: Any) -> Any:
    import time
    start = time.perf_counter()
    try:
        resp = await call_next(request)
    finally:
        if request.url.path.startswith("/api/") and request.url.path != "/api/system/logs":
            route = getattr(request.scope.get("route"), "path", "")
            if route:
                maintenance.log_event(f"{request.method} {route}", getattr(locals().get("resp"), "status_code", 500),
                                      round((time.perf_counter() - start) * 1000))
    if request.url.path.startswith(("/static/", "/api/")):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        resp.headers["Pragma"] = "no-cache"
    return resp


@app.get("/")
async def serve_dashboard() -> FileResponse:
    return FileResponse(
        get_resource_path("web/index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


@app.get("/knowledge", include_in_schema=False)
async def research_home(request: Request) -> FileResponse:
    require_local(request)
    return FileResponse(
        get_resource_path("fleet_core/web/index.html"),
        headers={
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        },
    )


@app.get("/knowledge-ui/{asset}", include_in_schema=False)
async def research_asset(asset: str, request: Request) -> FileResponse:
    require_local(request)
    if asset not in {"workspace.js", "model.js", "workspace.css", "shell.css"}:
        raise HTTPException(404, "工作区资源不存在")
    return FileResponse(
        get_resource_path("fleet_core/web/" + asset),
        media_type="text/javascript" if asset.endswith(".js") else "text/css",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                 "Cross-Origin-Resource-Policy": "same-origin"},
    )


@app.get("/notebooks/{notebook_id}")
async def serve_notebook_subpage(notebook_id: int) -> FileResponse:
    return FileResponse(
        get_resource_path("web/notebook.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


@app.get("/learn")
async def serve_learn_lab() -> FileResponse:
    learn_doc = get_resource_path("docs/learn/index.html")
    if not learn_doc.exists():
        raise HTTPException(status_code=404, detail="Interactive learning lab static asset not found")
    return FileResponse(
        learn_doc,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> JSONResponse:
    from fastapi.responses import Response

    return Response(status_code=204)


@app.get("/api/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "notebooklm-fleet"}


@app.get("/api/dashboard")
async def get_dashboard() -> dict[str, Any]:
    accounts = await get_accounts_with_latest_quota()
    settings = await get_settings_map()
    tasks = await fetch_all("SELECT status, COUNT(*) AS cnt FROM tasks GROUP BY status")
    status_counts = {r["status"]: int(r["cnt"]) for r in tasks}

    topics_cnt_row = await fetch_all("SELECT COUNT(*) AS cnt FROM topics")
    artifacts_cnt_row = await fetch_all("SELECT COUNT(*) AS cnt FROM artifacts")
    nb_stats_rows = await fetch_all(
        f"""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN studio_synced_at IS NOT NULL THEN 1 ELSE 0 END) AS scanned,
               COALESCE(SUM(artifact_count), 0) AS remote_arts
          FROM ({STUDIO_ROLLUP_SQL})
        """
    )
    topics_count = int(topics_cnt_row[0]["cnt"]) if topics_cnt_row else 0
    artifacts_count = int(artifacts_cnt_row[0]["cnt"]) if artifacts_cnt_row else 0
    notebooks_count = int(nb_stats_rows[0]["total"] or 0) if nb_stats_rows else 0
    notebooks_scanned = int(nb_stats_rows[0]["scanned"] or 0) if nb_stats_rows else 0
    remote_artifacts_total = int(nb_stats_rows[0]["remote_arts"] or 0) if nb_stats_rows else 0

    healthy = [a for a in accounts if a.get("enabled") and a.get("nlm_auth_status") == "ok"]
    five_vals = [float(a["five_hour_remaining_pct"]) for a in healthy if a.get("five_hour_remaining_pct") is not None]
    week_vals = [float(a["weekly_remaining_pct"]) for a in healthy if a.get("weekly_remaining_pct") is not None]

    active_bridge_rows = await fetch_all(
        "SELECT COUNT(*) AS cnt FROM cloud_bridge_jobs WHERE status IN ('queued', 'scanning', 'running')"
    )
    bridge_active = int(active_bridge_rows[0]["cnt"] or 0) if active_bridge_rows else 0
    colab_rows = await fetch_all("SELECT COUNT(*) AS cnt FROM colab_jobs")
    colab_jobs_count = int(colab_rows[0]["cnt"] or 0) if colab_rows else 0
    baidu_state = baidu_auth_manager.status_summary()

    safe_settings = _redact_settings_for_export(settings)
    return {
        "kpis": {
            "accounts_total": len(accounts),
            "accounts_healthy": len(healthy),
            "avg_five_hour_remaining_pct": round(sum(five_vals) / len(five_vals), 1) if five_vals else None,
            "avg_weekly_remaining_pct": round(sum(week_vals) / len(week_vals), 1) if week_vals else None,
            "pending_tasks": status_counts.get("pending", 0) + status_counts.get("waiting_quota", 0),
            "running_tasks": status_counts.get("running", 0),
            "deferred_tasks": status_counts.get("deferred_later", 0),
            "done_tasks": status_counts.get("done", 0),
            "failed_tasks": status_counts.get("failed", 0),
            "topics_count": topics_count,
            "artifacts_count": artifacts_count,
            "notebooks_count": notebooks_count,
            "notebooks_scanned": notebooks_scanned,
            "remote_artifacts_total": remote_artifacts_total,
            "bridge_active_jobs": bridge_active,
            "colab_jobs_count": colab_jobs_count,
        },
        "bridge": {
            "baidu_authenticated": bool(baidu_state.get("authenticated")),
            "baidu_mode": baidu_state.get("mode"),
            "active_jobs": bridge_active,
        },
        "official_api": {
            "client_secret_present": official_api.has_client_secret(),
            "enabled": settings.get("official_api_enabled", "false") == "true",
            "project_id": settings.get("official_api_project_id", ""),
        },
        "settings": safe_settings,
    }


@app.get("/api/settings")
async def read_settings() -> dict[str, Any]:
    raw_settings = await get_settings_map()
    return {
        "settings": _redact_settings_for_export(raw_settings),
        "client_secret_present": official_api.has_client_secret(),
    }


_SETTINGS_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "font_scale": (85, 130),
    "borrow_safety_buffer_pct": (0, 80),
    "max_studio_slots": (1, 6),
    "browser_sync_minutes": (1, 1440),
    "browser_max_slots": (1, 16),
    "poll_interval_min": (2, 1440),
    "proactive_refresh_hours": (1, 24),
    "colab_daily_limit_gb": (50, 740),
    "safety_buffer_pct": (0, 80),
    "task_delay_min_sec": (0, 300),
    "task_delay_max_sec": (0, 300),
    "colab_default_workers": (1, 8),
    "colab_default_parallel_ranges": (1, 8),
}


def _sanitize_settings_updates(updates: dict[str, Any]) -> dict[str, str]:
    clean: dict[str, str] = {}
    for raw_k, raw_v in updates.items():
        k = str(raw_k).strip()
        if not k or k == "cookie_heartbeat_token":
            continue
        if k == "default_language":
            try:
                clean[k] = nlm_py_adapter.normalize_studio_language(
                    str(raw_v) if raw_v is not None else None
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            continue
        if k in _SETTINGS_INT_BOUNDS:
            lo, hi = _SETTINGS_INT_BOUNDS[k]
            try:
                num = int(str(raw_v).strip())
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"设置项 {k} 需要整数参数") from exc
            clean[k] = str(max(lo, min(hi, num)))
            continue
        clean[k] = "" if raw_v is None else str(raw_v)

    if "task_delay_min_sec" in clean and "task_delay_max_sec" in clean:
        if int(clean["task_delay_max_sec"]) < int(clean["task_delay_min_sec"]):
            clean["task_delay_max_sec"] = clean["task_delay_min_sec"]
    return clean


def _strip_proxy_credentials(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        parts = urlsplit(raw)
        if parts.username is None and parts.password is None:
            return raw
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except ValueError:
        return "<REDACTED>"


def _redact_settings_for_export(settings: dict[str, str]) -> dict[str, str]:
    redacted: dict[str, str] = {}
    for k, v in settings.items():
        kl = k.lower()
        val = str(v or "")
        if any(s in kl for s in ("token", "secret", "cookie", "password")) and val:
            redacted[k] = "<REDACTED>"
        elif "proxy_url" in kl and val:
            redacted[k] = _strip_proxy_credentials(val)
        else:
            redacted[k] = val
    return redacted


@app.put("/api/settings")
async def update_settings(request: Request, body: SettingsUpdate) -> dict[str, Any]:
    require_local(request)
    sanitized = validate_changes(_sanitize_settings_updates(body.updates), await get_settings_map())
    updated = await set_settings_map(sanitized)
    if "poll_interval_min" in sanitized:
        request.app.state.poll_reconfigure.set()
    if {"network_mode", "network_proxy_url"} & sanitized.keys():
        configure_network(updated)
    controller = getattr(request.app.state, "desktop_controller", None)
    if controller and hasattr(controller, "apply_settings"):
        controller.apply_settings(updated)
    return {
        "settings": _redact_settings_for_export(updated),
        "client_secret_present": official_api.has_client_secret(),
    }


@app.get("/api/export/json")
async def export_backup_json() -> JSONResponse:
    accounts = await fetch_all(
        "SELECT id, alias, email, tier, nlm_profile, is_hub_master, drive_shared_ready, expire_date, enabled, note FROM accounts ORDER BY id"
    )
    topics = await fetch_all("SELECT * FROM topics ORDER BY id")
    tasks = await fetch_all("SELECT * FROM tasks ORDER BY id DESC LIMIT 500")
    artifacts = await fetch_all("SELECT * FROM artifacts ORDER BY id DESC LIMIT 500")
    settings = _redact_settings_for_export(await get_settings_map())
    return JSONResponse(
        content={
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "accounts": accounts,
            "topics": topics,
            "tasks": tasks,
            "artifacts": artifacts,
            "settings": settings,
        }
    )
