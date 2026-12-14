"""Windows desktop, Google Drive auto-detection, native folder picker, and Explorer integration API."""

from __future__ import annotations

import asyncio
import os
import platform
import sqlite3
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, StrictBool

from ..core import maintenance, vault
from ..core.desktop_settings import startup_status

from ..adapters import browser_takeover
from ..config import get_data_dir, get_db_path
from ..core.drive_hub import ensure_hub_structure
from ..core.local_access import require_local
from ..core.browser_profiles import scan_profiles, connection_status
from ..core.net_env import network_test
from ..core.storage_backend import SUPPORTED_STORAGE_BACKENDS, get_default_storage_backend
from ..core.win_runtime import (
    NonInteractiveDesktopError,
    detect_google_drive_mounts,
    get_current_desktop_name,
    get_resource_path,
    is_frozen,
    is_interactive_desktop,
    pick_folder_native,
    reveal_in_explorer,
)
from ..db import fetch_all, fetch_one, get_settings_map, set_settings_map
from .workspace import get_allowed_roots, is_sensitive_path

router = APIRouter(prefix="/api/system", tags=["system"])


class AutoDetectGDriveRequest(BaseModel):
    apply: bool = False


class PickFolderRequest(BaseModel):
    initial_dir: str | None = None
    title: str = "选择文件夹"


class RevealPathRequest(BaseModel):
    path: str = Field(..., min_length=1)


class OpenWindowRequest(BaseModel):
    path: str = Field(default="/", min_length=1)
    title: str = "NotebookLM-Fleet"
    width: int = Field(default=1280, ge=640, le=3840)
    height: int = Field(default=840, ge=480, le=2160)


@router.get("/network-test")
@router.post("/network-test")
async def probe_network(request: Request) -> dict[str, Any]:
    require_local(request)
    return await network_test(await get_settings_map())


@router.get("/browser-discovery")
async def browser_discovery(request: Request) -> dict[str, Any]:
    require_local(request)
    browsers = await asyncio.to_thread(scan_profiles)
    links = await fetch_all("SELECT * FROM browser_bridges ORDER BY last_seen DESC")
    settings = await get_settings_map()
    connection_status(browsers, links, int(settings["browser_sync_minutes"]))
    return {"browsers": browsers, "extension_dir": str(get_resource_path("browser_extension")),
            "interval_minutes": int(settings["browser_sync_minutes"]),
            "auto_register": settings["browser_auto_register"] == "true",
            "max_slots": int(settings["browser_max_slots"])}


class BrowserKind(BaseModel):
    browser_kind: Literal["edge", "chrome"]


@router.post("/open-extensions")
async def open_extensions(request: Request, body: BrowserKind) -> dict[str, bool]:
    require_local(request)
    try:
        kind, exe = browser_takeover.find_browser_executable(body.browser_kind)
        subprocess.Popen([str(exe), f"{kind}://extensions/"])
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "无法打开浏览器，请手动打开扩展管理页") from exc
    return {"started": True}


@router.get("/info")
async def get_system_info(request: Request) -> dict[str, Any]:
    settings = await get_settings_map()
    mounts = await asyncio.to_thread(detect_google_drive_mounts)
    chrome_exe = await asyncio.to_thread(browser_takeover.find_chrome_executable)
    edge_exe = await asyncio.to_thread(browser_takeover.find_edge_executable)
    ctrl = getattr(request.app.state, "desktop_controller", None)
    return {
        "os": sys.platform,
        "arch": platform.machine(),
        "python": platform.python_version(),
        "is_frozen": is_frozen(),
        "app_version": request.app.version,
        "desktop_mode": getattr(ctrl, "main_window", None) is not None,
        "tray_active": bool(getattr(ctrl, "tray_active", False)),
        "studio_window_count": len(getattr(ctrl, "studio_windows", {})),
        "desktop_name": get_current_desktop_name(),
        "interactive_desktop": is_interactive_desktop(),
        "port": getattr(request.app.state, "bound_port", None),
        "data_dir": str(get_data_dir()),
        "browsers": {
            "chrome": str(chrome_exe) if chrome_exe else None,
            "edge": str(edge_exe) if edge_exe else None,
        },
        "gdrive_mounts": mounts,
        "configured_drive_library": settings.get("drive_library_root", ""),
        "configured_drive_hub": settings.get("drive_hub_root", ""),
    }


@router.post("/auto-detect-gdrive")
async def auto_detect_gdrive(body: AutoDetectGDriveRequest | None = None) -> dict[str, Any]:
    req = body or AutoDetectGDriveRequest()
    mounts = await asyncio.to_thread(detect_google_drive_mounts)
    settings = await get_settings_map()
    lib_root = settings.get("drive_library_root", "")
    hub_root = settings.get("drive_hub_root", "")
    applied = False

    if req.apply and mounts:
        lib_root = mounts[0]["path"]
        hub_root = str(Path(lib_root) / "NLM_Hub")
        try:
            await asyncio.to_thread(ensure_hub_structure, hub_root)
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"初始化 NLM_Hub 失败: {exc}") from exc
        await set_settings_map({"drive_library_root": lib_root, "drive_hub_root": hub_root})
        applied = True

    return {
        "detected": bool(mounts),
        "mounts": mounts,
        "applied": applied,
        "drive_library_root": lib_root,
        "drive_hub_root": hub_root,
    }


def _isolated_pick_folder_response() -> dict[str, Any]:
    desktop_name = get_current_desktop_name()
    return {
        "path": None,
        "canceled": True,
        "desktop_isolated": True,
        "desktop_name": desktop_name,
        "fallback_web_picker": True,
        "message": f"当前服务运行在隔离桌面 ({desktop_name})，已自动切换至网页端文件夹选择器。",
    }


@router.post("/pick-folder")
async def pick_folder(request: Request, body: PickFolderRequest | None = None) -> dict[str, Any]:
    req = body or PickFolderRequest()
    ctrl = getattr(request.app.state, "desktop_controller", None)
    if ctrl is None and sys.platform == "win32" and not is_interactive_desktop():
        return _isolated_pick_folder_response()
    try:
        selected = await asyncio.to_thread(pick_folder_native, req.initial_dir, req.title, ctrl)
    except NonInteractiveDesktopError:
        return _isolated_pick_folder_response()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"打开目录选择器失败: {exc}") from exc
    return {
        "path": selected,
        "canceled": selected is None,
        "desktop_isolated": False,
        "fallback_web_picker": False,
    }


async def _is_allowed_reveal_path(target: Path) -> bool:
    resolved = target.resolve()
    if is_sensitive_path(resolved):
        return False
    allowed_bases: list[Path] = [
        get_data_dir().resolve(),
        get_resource_path("browser_extension").resolve(),
    ]
    roots = await get_allowed_roots()
    for info in roots.values():
        if info.get("path"):
            allowed_bases.append(Path(info["path"]).resolve())
    for mount in await asyncio.to_thread(detect_google_drive_mounts):
        if mount.get("path"):
            allowed_bases.append(Path(mount["path"]).resolve())

    for base in allowed_bases:
        if resolved == base or resolved.is_relative_to(base):
            return True
    return False


@router.post("/reveal-path")
async def reveal_path(body: RevealPathRequest) -> dict[str, Any]:
    raw = body.path.strip()
    target = Path(raw)
    try:
        resolved = target.resolve()
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"路径格式无效: {exc}") from exc

    if is_sensitive_path(resolved):
        raise HTTPException(status_code=403, detail="出于安全策略禁止打开凭据文件")
    if not await _is_allowed_reveal_path(resolved):
        raise HTTPException(status_code=403, detail="仅允许打开工作区、数据目录或 Google 云盘路径")
    if not await asyncio.to_thread(resolved.exists):
        raise HTTPException(status_code=404, detail=f"路径不存在: {resolved}")

    try:
        return await asyncio.to_thread(reveal_in_explorer, resolved)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"打开资源管理器失败: {exc}") from exc


class ActivateDesktop(BaseModel):
    pid: int = Field(gt=0, strict=True)
    setup_browser: StrictBool = False
    knowledge: StrictBool = False


@router.post("/activate")
async def activate_desktop(request: Request, body: ActivateDesktop) -> dict[str, bool]:
    require_local(request)
    ctrl = getattr(request.app.state, "desktop_controller", None)
    if (body.pid != os.getpid() or not getattr(ctrl, "main_window", None)
            or getattr(ctrl, "shutdown_requested", False)):
        raise HTTPException(409, "桌面实例不可用")
    path = ("/?tab=panelLedger&connect=1" if body.setup_browser else
            "/?tab=panelKnowledge" if body.knowledge else None)
    await asyncio.to_thread(ctrl.show_main_window, path)
    return {"activated": True}


@router.post("/open-window")
async def open_native_window(request: Request, body: OpenWindowRequest) -> dict[str, Any]:
    require_local(request)
    safe_path = body.path.strip()
    if (not safe_path.startswith("/") or safe_path.startswith("//") or "\\" in safe_path
            or any(ord(c) < 32 for c in safe_path)):
        raise HTTPException(status_code=400, detail="仅允许打开本地站内相对路径")

    ctrl = getattr(request.app.state, "desktop_controller", None)
    if ctrl is not None and hasattr(ctrl, "open_child_window"):
        try:
            opened = await asyncio.to_thread(
                ctrl.open_child_window,
                safe_path,
                body.title[:120],
                body.width,
                body.height,
            )
            return {"opened_native": bool(opened), "path": safe_path}
        except Exception:  # noqa: BLE001
            pass

    return {"opened_native": False, "path": safe_path}


_DIAGNOSTIC_TABLES = (
    "accounts",
    "quota_snapshots",
    "topics",
    "notebooks",
    "tasks",
    "artifacts",
    "app_settings",
    "cloud_bridge_jobs",
    "cloud_bridge_items",
    "colab_jobs",
)


def _collect_route_paths(routes: Any) -> set[str]:
    paths: set[str] = set()
    for r in routes or ():
        p = getattr(r, "path", None)
        if isinstance(p, str):
            paths.add(p)
        orig = getattr(r, "original_router", None)
        if orig is not None:
            paths.update(_collect_route_paths(getattr(orig, "routes", None)))
        sub_routes = getattr(r, "routes", None)
        if sub_routes is not None and sub_routes is not routes:
            paths.update(_collect_route_paths(sub_routes))
    return paths


@router.get("/diagnostics")
async def get_system_diagnostics(request: Request) -> dict[str, Any]:
    """Return read-only SQLite size, per-table row counts, backup freshness, and plugin status."""
    db_path = get_db_path()
    wal_path = Path(f"{db_path}-wal")
    db_size = db_path.stat().st_size if db_path.exists() else 0
    wal_size = wal_path.stat().st_size if wal_path.exists() else 0

    table_counts: dict[str, int] = {}
    for tbl in _DIAGNOSTIC_TABLES:
        try:
            row = await fetch_one(f"SELECT COUNT(*) AS cnt FROM {tbl}")  # noqa: S608
            table_counts[tbl] = int((row or {}).get("cnt") or 0)
        except Exception:  # noqa: BLE001
            table_counts[tbl] = -1

    settings = await get_settings_map()
    hub_root = (settings.get("drive_hub_root") or "").strip()
    lib_root = (settings.get("drive_library_root") or "").strip()
    hub_backend_status = (
        get_default_storage_backend(hub_root).status_dict()
        if hub_root
        else {"kind": "local_drivefs", "root": "", "available": False}
    )
    lib_backend_status = (
        get_default_storage_backend(lib_root).status_dict()
        if lib_root
        else {"kind": "local_drivefs", "root": "", "available": False}
    )
    backups_count = 0
    latest_backup: str | None = None
    if hub_root:
        try:
            bdir = Path(hub_root) / "00_System" / "backups"
            if bdir.is_dir():
                files = sorted(bdir.glob("fleet_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
                backups_count = len(files)
                latest_backup = str(files[0]) if files else None
        except OSError:
            pass

    all_paths = _collect_route_paths(request.app.routes)
    colab_relay_mounted = "/api/colab-relay/status" in all_paths

    acct_rows = await fetch_all(
        "SELECT id, alias, tier, enabled, nlm_auth_status, official_oauth_status, expire_date FROM accounts ORDER BY id ASC"
    )
    today = date.today()
    expiring_soon: list[dict[str, Any]] = []
    ch2_ok = 0
    ch2_expired = 0
    ch1_ok = 0
    for a in acct_rows:
        if not a.get("enabled"):
            continue
        if a.get("nlm_auth_status") == "ok":
            ch2_ok += 1
        elif a.get("nlm_auth_status") == "expired":
            ch2_expired += 1
        if a.get("official_oauth_status") == "ok":
            ch1_ok += 1
        raw_exp = (a.get("expire_date") or "").strip()
        if raw_exp:
            try:
                exp_dt = date.fromisoformat(raw_exp[:10])
                days_left = (exp_dt - today).days
                if days_left <= 30:
                    expiring_soon.append(
                        {
                            "id": a["id"],
                            "alias": a["alias"],
                            "tier": a["tier"],
                            "expire_date": raw_exp[:10],
                            "days_left": days_left,
                        }
                    )
            except ValueError:
                pass

    return {
        "db_path": str(db_path),
        "db_size_bytes": db_size,
        "wal_size_bytes": wal_size,
        "table_counts": table_counts,
        "backups_count": backups_count,
        "latest_backup": latest_backup,
        "interactive_desktop": is_interactive_desktop(),
        "desktop_name": get_current_desktop_name(),
        "colab_relay_mounted": colab_relay_mounted,
        "legacy_colab_routes_deprecated": True,
        "storage_backend": {
            "mode": (settings.get("storage_backend_mode") or "local_drivefs").strip() or "local_drivefs",
            "kind": hub_backend_status["kind"],
            "available": hub_backend_status["available"],
            "supported_backends": list(SUPPORTED_STORAGE_BACKENDS),
            "hub": hub_backend_status,
            "library": lib_backend_status,
        },
        "session_keepalive": {
            "proactive_refresh_hours": int(settings.get("proactive_refresh_hours") or 4),
            "heartbeat_token_configured": bool((settings.get("cookie_heartbeat_token") or "").strip()),
            "last_cookie_heartbeat_at": (settings.get("last_cookie_heartbeat_at") or "").strip() or None,
            "last_cookie_heartbeat_alias": (settings.get("last_cookie_heartbeat_alias") or "").strip() or None,
            "ch1_ok_count": ch1_ok,
            "ch2_ok_count": ch2_ok,
            "ch2_expired_count": ch2_expired,
        },
        "expiring_soon_accounts": expiring_soon,
    }


class StartupSwitch(BaseModel):
    enabled: StrictBool


class RestoreChoice(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    checksum: str = Field(default="", max_length=64, pattern="^([a-f0-9]{64})?$")


async def _maintenance(operation, *args):
    try:
        return await asyncio.to_thread(operation, *args)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(409, "本地文件操作失败，请检查可用空间、目录和数据库状态") from exc


@router.get("/autostart")
async def read_autostart(request: Request) -> dict:
    require_local(request)
    return await startup_status()


@router.post("/autostart")
async def change_autostart(request: Request, body: StartupSwitch) -> dict:
    require_local(request)
    return await startup_status(body.enabled)


@router.get("/storage")
async def storage_health(request: Request) -> dict:
    require_local(request)
    return {**await _maintenance(maintenance.health),
            "restore_message": getattr(request.app.state, "restore_message", None)}


@router.post("/backup")
async def create_backup(request: Request) -> dict:
    require_local(request)
    return await _maintenance(maintenance.backup)


@router.post("/restore")
async def restore(request: Request, body: RestoreChoice) -> dict:
    require_local(request)
    return await _maintenance(maintenance.stage_restore, body.name, body.checksum)


@router.delete("/restore")
async def undo_restore(request: Request) -> dict:
    require_local(request)
    await _maintenance(maintenance.cancel_restore)
    return {"pending": False}


@router.get("/logs")
async def tail_logs(request: Request) -> dict:
    require_local(request)
    return {"events": maintenance.events()}


@router.post("/diagnostics/export")
async def export_diagnostics(request: Request) -> dict:
    require_local(request)
    return await _maintenance(maintenance.diagnostics, request.app.version)


@router.post("/vault/export")
async def export_vault(request: Request, body: vault.Export) -> dict:
    require_local(request)
    try:
        return await vault.export_file(body.passphrase.get_secret_value())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(409, "迁移包写入失败，请核对数据目录") from exc


@router.post("/vault/import")
async def import_vault(request: Request, file: UploadFile = File(...), passphrase: str = Form(...),
                       preview_id: str = Form(""), apply_prefs: bool = Form(False)) -> dict:
    require_local(request)
    try:
        if preview_id and not re.fullmatch(r"[a-f0-9]{64}", preview_id):
            raise HTTPException(422, "请先预览")
        raw = await file.read(vault.LIMIT + 1)
        result = await vault.import_file(raw, passphrase, preview_id=preview_id, apply_prefs=apply_prefs)
        if result.get("preferences_applied"):
            request.app.state.poll_reconfigure.set()
            controller = getattr(request.app.state, "desktop_controller", None)
            if controller and hasattr(controller, "apply_settings"):
                controller.apply_settings(await get_settings_map())
        return result
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(409, "无法导入迁移包，请核对文件与可用空间") from exc
    finally:
        await file.close()


@router.get("/webview-test")
async def webview_status(request: Request) -> dict:
    """只提供独立浏览器诊断窗口的状态，不读取账号或网页正文。"""
    require_local(request)
    ctrl = getattr(request.app.state, "desktop_controller", None)
    check = getattr(ctrl, "studio_windows", {}).get("edge-check")
    return {"available": bool(getattr(ctrl, "open_studio_window", None)),
            "opened": check is not None,
            "ready": bool(check and check.initialized),
            "loaded": bool(check and check.loaded),
            "host": getattr(check, "host", ""),
            "error": getattr(check, "last_error", None),
            "blocked": bool(check and check.blocked)}


@router.post("/webview-test")
async def check_webview(request: Request) -> dict:
    require_local(request)
    ctrl = getattr(request.app.state, "desktop_controller", None)
    if not getattr(ctrl, "open_studio_window", None):
        raise HTTPException(409, "请从桌面客户端运行内嵌浏览器检查")
    if not hasattr(request.app.state, "edge_check_lock"):
        request.app.state.edge_check_lock = asyncio.Lock()
    async with request.app.state.edge_check_lock:
        if "edge-check" not in ctrl.studio_windows:
            try:
                await asyncio.to_thread(ctrl.open_studio_window, "edge-check", None,
                                        "https://notebook.google.com/", lambda: None)
            except Exception as exc:
                raise HTTPException(409, "无法打开内嵌 Edge，请核对 WebView2 运行时和数据目录") from exc
        else:
            check = ctrl.studio_windows["edge-check"]
            if check.window:
                await asyncio.to_thread(check.window.show)
    return await webview_status(request)
