"""FastAPI routes for Baidu Netdisk authentication, browsing, and Google Drive bidirectional bridge."""

from __future__ import annotations

import asyncio
import posixpath
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from ..adapters import baidupan_adapter, browser_takeover, openlist_adapter
from ..adapters.baidupan_adapter import (
    BAIDU_CDP_PORT,
    BaiduPanError,
    auth_manager,
    baidu_client,
    normalize_pan_path,
)
from ..adapters.openlist_adapter import normalize_mount_join, openlist_client
from ..config import get_chrome_profile_dir
from ..core.cloud_bridge import (
    cloud_bridge_engine,
    create_gdrive_bridge_dir,
    list_gdrive_bridge_dir,
)
from ..core.colab_bridge import (
    COLAB_JOBS_SUBDIR,
    create_and_save_colab_job,
    resolve_colab_job_file,
)
from ..core.win_runtime import detect_google_drive_mounts
from ..db import get_settings_map, set_settings_map

router = APIRouter(prefix="/api/bridge", tags=["bridge"])


class BaiduOpenBrowserRequest(BaseModel):
    browser: str = Field(default="chrome", pattern="^(chrome|edge|auto)$")


class BaiduCookieImportRequest(BaseModel):
    raw_input: str = Field(..., min_length=5)
    stoken: str = ""


class BaiduOpenApiTokenRequest(BaseModel):
    access_token: str = Field(..., min_length=5)
    refresh_token: str = ""
    expires_in: int = Field(default=2592000, ge=0)


class BaiduMkdirRequest(BaseModel):
    path: str = Field(..., min_length=1)


class GDriveMkdirRequest(BaseModel):
    root: str = Field(default="drive_library", pattern="^(drive_library|drive_hub)$")
    subpath: str = ""
    name: str = Field(..., min_length=1, max_length=120)


class BaiduToGDriveRequest(BaseModel):
    source_paths: list[str] = Field(..., min_length=1)
    gdrive_subdir: str = ""
    preserve_tree: bool = True
    skip_existing: bool = True
    delete_after_sync: bool = False
    auto_ingest_topic_id: int | None = None


class GDriveToBaiduRequest(BaseModel):
    local_paths: list[str] = Field(..., min_length=1)
    baidu_target_dir: str = "/NotebookLM_同步"
    preserve_tree: bool = True
    skip_existing: bool = True


class ColabGenerateRequest(BaseModel):
    direction: str = Field(default="baidu_to_gdrive", pattern="^(baidu_to_gdrive|gdrive_to_baidu)$")
    source_paths: list[str] = Field(..., min_length=1)
    target_dir: str = ""
    preserve_tree: bool = True
    skip_existing: bool = True
    workers: int = Field(default=4, ge=1, le=8)
    parallel_ranges: int = Field(default=4, ge=1, le=8)
    save_to_gdrive: bool = True


class OpenListConfigRequest(BaseModel):
    base_url: str = ""
    token: str = ""
    baidu_mount: str = "/baidu"
    gdrive_mount: str = "/gdrive"


class OpenListCopyRequest(BaseModel):
    direction: str = Field(default="baidu_to_gdrive", pattern="^(baidu_to_gdrive|gdrive_to_baidu)$")
    source_paths: list[str] = Field(..., min_length=1)
    target_subdir: str = ""


class BridgeDirectConnectRequest(BaseModel):
    direct_connect: bool = True


@router.get("/status")
async def get_bridge_status(live_check: bool = Query(default=True)) -> dict[str, Any]:
    settings = await get_settings_map()
    baidu_client.direct_connect = (settings.get("baidupan_direct_connect") or "true") == "true"

    summary = auth_manager.status_summary()
    quota = None
    connectivity: dict[str, Any] | None = None
    if summary["authenticated"] and live_check:
        try:
            user = await baidu_client.get_user_info()
            summary["user_info"] = user
            quota = await baidu_client.get_quota()
        except Exception as exc:  # noqa: BLE001
            summary["warning"] = str(exc)
    if live_check:
        try:
            connectivity = await baidu_client.probe_connectivity()
        except Exception as exc:  # noqa: BLE001
            connectivity = {"control_ok": False, "data_plane_ok": False, "hint": str(exc)}

    mounts = await asyncio.to_thread(detect_google_drive_mounts)
    hub_root = settings.get("drive_hub_root") or "./data/NLM_Hub"
    ol_url = (settings.get("openlist_base_url") or "").strip()
    ol_token = (settings.get("openlist_token") or "").strip()
    return {
        "baidu": {
            **summary,
            "quota": quota,
            "cdp_port": BAIDU_CDP_PORT,
            "direct_connect": baidu_client.direct_connect,
            "connectivity": connectivity,
        },
        "gdrive": {
            "drive_library_root": settings.get("drive_library_root", ""),
            "drive_hub_root": hub_root,
            "default_gdrive_subdir": settings.get("baidupan_default_gdrive_subdir", "百度网盘同步"),
            "default_upload_dir": settings.get("baidupan_default_upload_dir", "/NotebookLM_同步"),
            "mounts": mounts,
        },
        "colab": {
            "jobs_dir": str(Path(hub_root) / COLAB_JOBS_SUBDIR),
            "colab_url": "https://colab.research.google.com/",
        },
        "openlist": {
            "configured": bool(ol_url),
            "base_url": ol_url,
            "baidu_mount": settings.get("openlist_baidu_mount") or "/baidu",
            "gdrive_mount": settings.get("openlist_gdrive_mount") or "/gdrive",
            "has_token": bool(ol_token),
        },
    }


@router.post("/auth/open-browser")
async def open_baidu_browser(
    request: Request,
    body: BaiduOpenBrowserRequest | None = None,
) -> dict[str, Any]:
    req = body or BaiduOpenBrowserRequest()
    try:
        res = await asyncio.to_thread(baidupan_adapter.open_baidu_login_browser, req.browser)
        res["script_download_url"] = f"/api/bridge/auth/login-script.cmd?browser={res['browser']}"
        return res
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auth/launch-cmd-login")
async def launch_baidu_cmd_login(
    request: Request,
    body: BaiduOpenBrowserRequest | None = None,
) -> dict[str, Any]:
    req = body or BaiduOpenBrowserRequest()
    try:
        capture_url = str(request.base_url).rstrip("/") + "/api/bridge/auth/sync-cdp"
        res = await asyncio.to_thread(
            browser_takeover.launch_cmd_login_console,
            alias="baidupan",
            chrome_profile_dir=get_chrome_profile_dir("baidupan_bridge"),
            cdp_port=BAIDU_CDP_PORT,
            url="https://pan.baidu.com/disk/main",
            browser=req.browser,
            api_capture_url=capture_url,
        )
        res["script_download_url"] = f"/api/bridge/auth/login-script.cmd?browser={res['browser']}"
        return res
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/auth/login-script.cmd")
async def download_baidu_login_script(
    request: Request,
    browser: str = Query(default="chrome", pattern="^(chrome|edge|auto)$"),
) -> PlainTextResponse:
    try:
        capture_url = str(request.base_url).rstrip("/") + "/api/bridge/auth/sync-cdp"
        script = await asyncio.to_thread(
            browser_takeover.generate_windows_login_cmd_script,
            alias="baidupan",
            chrome_profile_dir=get_chrome_profile_dir("baidupan_bridge"),
            cdp_port=BAIDU_CDP_PORT,
            url="https://pan.baidu.com/disk/main",
            browser=browser,
            api_capture_url=capture_url,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return PlainTextResponse(
        content=script,
        media_type="application/octet-stream; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="login_baidupan.cmd"'},
    )


@router.post("/auth/sync-cdp")
async def sync_baidu_cdp() -> dict[str, Any]:
    try:
        summary = await baidupan_adapter.sync_baidu_cdp_cookies()
        user = await baidu_client.get_user_info()
        quota = await baidu_client.get_quota()
        return {"ok": True, "summary": {**summary, "user_info": user}, "quota": quota}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auth/cookie")
async def import_baidu_cookie(body: BaiduCookieImportRequest) -> dict[str, Any]:
    try:
        auth_manager.import_cookie_string(body.raw_input, stoken=body.stoken)
        user = await baidu_client.get_user_info()
        quota = await baidu_client.get_quota()
        return {"ok": True, "user_info": user, "quota": quota}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auth/openapi")
async def import_baidu_openapi(body: BaiduOpenApiTokenRequest) -> dict[str, Any]:
    try:
        auth_manager.set_openapi_token(
            body.access_token, refresh_token=body.refresh_token, expires_in=body.expires_in
        )
        user = await baidu_client.get_user_info()
        quota = await baidu_client.get_quota()
        return {"ok": True, "user_info": user, "quota": quota}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auth/logout")
async def logout_baidu() -> dict[str, Any]:
    auth_manager.clear()
    return {"ok": True}


@router.get("/baidu/files")
async def list_baidu_files(
    path: str = Query(default="/"),
    order: str = Query(default="name"),
    desc: bool = Query(default=False),
    start: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        items = await baidu_client.list_files(path, order=order, desc=desc, start=start, limit=limit)
        return {"path": path, "items": [i.to_dict() for i in items]}
    except BaiduPanError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/baidu/search")
async def search_baidu_files(
    keyword: str = Query(..., min_length=1),
    dir_path: str = Query(default="/"),
    recursion: bool = Query(default=True),
    page: int = Query(default=1, ge=1),
    num: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    try:
        items = await baidu_client.search_files(
            keyword, dir_path=dir_path, recursion=recursion, page=page, num=num
        )
        return {"keyword": keyword, "items": [i.to_dict() for i in items]}
    except BaiduPanError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/baidu/mkdir")
async def mkdir_baidu(body: BaiduMkdirRequest) -> dict[str, Any]:
    try:
        return await baidu_client.create_directory(body.path)
    except BaiduPanError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/gdrive/browse")
async def browse_gdrive_for_bridge(
    root: str = Query(default="drive_library", pattern="^(drive_library|drive_hub)$"),
    subpath: str = Query(default=""),
) -> dict[str, Any]:
    try:
        return await list_gdrive_bridge_dir(root_kind=root, subpath=subpath)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/gdrive/mkdir")
async def mkdir_gdrive_for_bridge(body: GDriveMkdirRequest) -> dict[str, Any]:
    try:
        return await create_gdrive_bridge_dir(
            root_kind=body.root,
            subpath=body.subpath,
            name=body.name,
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/baidu-to-gdrive")
async def create_baidu_to_gdrive_job(body: BaiduToGDriveRequest) -> dict[str, Any]:
    try:
        return await cloud_bridge_engine.create_baidu_to_gdrive_job(
            source_paths=body.source_paths,
            gdrive_subdir=body.gdrive_subdir or None,
            preserve_tree=body.preserve_tree,
            skip_existing=body.skip_existing,
            delete_after_sync=body.delete_after_sync,
            auto_ingest_topic_id=body.auto_ingest_topic_id,
            wait=False,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/gdrive-to-baidu")
async def create_gdrive_to_baidu_job(body: GDriveToBaiduRequest) -> dict[str, Any]:
    try:
        return await cloud_bridge_engine.create_gdrive_to_baidu_job(
            local_paths=body.local_paths,
            baidu_target_dir=body.baidu_target_dir or "/NotebookLM_同步",
            preserve_tree=body.preserve_tree,
            skip_existing=body.skip_existing,
            wait=False,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
async def list_bridge_jobs(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    return {"jobs": await cloud_bridge_engine.list_jobs(limit=limit)}


@router.get("/jobs/{job_id}")
async def get_bridge_job(job_id: str) -> dict[str, Any]:
    try:
        return await cloud_bridge_engine.get_job(job_id, include_items=True)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/cancel")
async def cancel_bridge_job(job_id: str) -> dict[str, Any]:
    try:
        return await cloud_bridge_engine.cancel_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/retry")
async def retry_bridge_job(job_id: str) -> dict[str, Any]:
    try:
        return await cloud_bridge_engine.retry_failed(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/settings/direct-connect")
async def set_baidu_direct_connect(body: BridgeDirectConnectRequest) -> dict[str, Any]:
    baidu_client.direct_connect = bool(body.direct_connect)
    await set_settings_map({"baidupan_direct_connect": "true" if body.direct_connect else "false"})
    conn = await baidu_client.probe_connectivity()
    return {"direct_connect": baidu_client.direct_connect, "connectivity": conn}


@router.post("/colab/generate")
async def generate_colab_bridge_job(body: ColabGenerateRequest) -> dict[str, Any]:
    """Generate a Zero-VPN Google Colab (.ipynb) transfer notebook, save to Hub & record in colab_jobs."""
    try:
        res = await create_and_save_colab_job(
            direction=body.direction,
            source_paths=body.source_paths,
            target_dir=body.target_dir,
            preserve_tree=body.preserve_tree,
            skip_existing=body.skip_existing,
            workers=body.workers,
            parallel_ranges=body.parallel_ranges,
            save_to_gdrive=body.save_to_gdrive,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    fname = res.get("filename") or ""
    if fname:
        res["download_url"] = f"/api/bridge/colab/download/{quote(fname)}"
    return res


@router.get("/colab/download/{filename}")
async def download_colab_notebook(filename: str) -> FileResponse:
    settings = await get_settings_map()
    hub_root = settings.get("drive_hub_root") or "./data/NLM_Hub"
    try:
        target = resolve_colab_job_file(hub_root, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path=target,
        media_type="application/x-ipynb+json",
        filename=target.name,
    )


@router.post("/colab/cookie-header")
async def get_local_baidu_cookie_for_colab(request: Request) -> dict[str, Any]:
    """Return local Baidu cookie string ONLY for loopback desktop/browser copy into Colab Secrets."""
    client_host = (request.client.host if request.client else "") or ""
    if client_host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(status_code=403, detail="出于安全限制，仅允许本机回环请求读取 Cookie")
    st = auth_manager.reload()
    if not st.is_authenticated or st.mode != "cookie":
        raise HTTPException(status_code=400, detail="当前未以 Cookie 模式登录百度网盘")
    return {
        "secret_name": "BAIDU_COOKIE",
        "mode": st.mode,
        "cookie_header": st.cookie_header(),
        "has_stoken": bool(st.cookies.get("STOKEN")),
    }


@router.post("/openlist/config")
async def save_openlist_config(body: OpenListConfigRequest) -> dict[str, Any]:
    clean_url = body.base_url.strip().rstrip("/")
    baidu_mount = "/" + (body.baidu_mount or "/baidu").strip().strip("/")
    gdrive_mount = "/" + (body.gdrive_mount or "/gdrive").strip().strip("/")
    updates: dict[str, str] = {
        "openlist_base_url": clean_url,
        "openlist_baidu_mount": baidu_mount or "/baidu",
        "openlist_gdrive_mount": gdrive_mount or "/gdrive",
    }
    if body.token.strip():
        updates["openlist_token"] = body.token.strip()
    elif not clean_url:
        updates["openlist_token"] = ""

    settings = await set_settings_map(updates)
    ping: dict[str, Any] | None = None
    if clean_url:
        try:
            ping = await openlist_client.ping_and_status(clean_url, settings.get("openlist_token") or "")
        except Exception as exc:  # noqa: BLE001
            ping = {"reachable": False, "error": str(exc)}
    return {
        "configured": bool(clean_url),
        "base_url": clean_url,
        "baidu_mount": settings["openlist_baidu_mount"],
        "gdrive_mount": settings["openlist_gdrive_mount"],
        "has_token": bool((settings.get("openlist_token") or "").strip()),
        "ping": ping,
    }


@router.get("/openlist/status")
async def get_openlist_status() -> dict[str, Any]:
    settings = await get_settings_map()
    base_url = (settings.get("openlist_base_url") or "").strip()
    token = (settings.get("openlist_token") or "").strip()
    baidu_mount = settings.get("openlist_baidu_mount") or "/baidu"
    gdrive_mount = settings.get("openlist_gdrive_mount") or "/gdrive"
    if not base_url:
        return {
            "configured": False,
            "reachable": False,
            "base_url": "",
            "baidu_mount": baidu_mount,
            "gdrive_mount": gdrive_mount,
            "tasks": {"undone": [], "done": []},
            "rclone_example": "",
        }
    try:
        ping = await openlist_client.ping_and_status(base_url, token)
        tasks = await openlist_client.list_copy_tasks(base_url, token)
        return {
            "configured": True,
            **ping,
            "baidu_mount": baidu_mount,
            "gdrive_mount": gdrive_mount,
            "tasks": tasks,
            "rclone_example": openlist_client.build_rclone_command(base_url, baidu_mount, gdrive_mount),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "configured": True,
            "reachable": False,
            "base_url": base_url,
            "baidu_mount": baidu_mount,
            "gdrive_mount": gdrive_mount,
            "error": str(exc),
            "tasks": {"undone": [], "done": []},
            "rclone_example": openlist_client.build_rclone_command(base_url, baidu_mount, gdrive_mount),
        }


@router.post("/openlist/copy")
async def trigger_openlist_copy(body: OpenListCopyRequest) -> dict[str, Any]:
    """Dispatch server-to-server copy jobs on a configured remote OpenList instance."""
    settings = await get_settings_map()
    base_url = (settings.get("openlist_base_url") or "").strip()
    token = (settings.get("openlist_token") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="尚未配置 OpenList 服务器地址，请先填写并保存 OpenList URL。")
    baidu_mount = settings.get("openlist_baidu_mount") or "/baidu"
    gdrive_mount = settings.get("openlist_gdrive_mount") or "/gdrive"

    grouped: dict[str, list[str]] = {}
    if body.direction == "baidu_to_gdrive":
        default_sub = settings.get("baidupan_default_gdrive_subdir", "百度网盘同步")
        dst_dir = normalize_mount_join(gdrive_mount, (body.target_subdir or "").strip() or default_sub)
        for raw in body.source_paths:
            norm = normalize_pan_path(raw)
            if norm == "/":
                raise HTTPException(status_code=400, detail="OpenList 云端复制请选择具体文件或子目录，不支持直接复制根目录 /。")
            parent_dir = posixpath.dirname(norm)
            name = posixpath.basename(norm.rstrip("/"))
            ol_src_dir = normalize_mount_join(baidu_mount, parent_dir)
            grouped.setdefault(ol_src_dir, []).append(name)
    else:
        default_sub = settings.get("baidupan_default_upload_dir", "/NotebookLM_同步")
        dst_dir = normalize_mount_join(baidu_mount, (body.target_subdir or "").strip() or default_sub)
        lib_root_str = (settings.get("drive_library_root") or "").strip()
        lib_root = Path(lib_root_str).resolve() if lib_root_str else None
        for raw in body.source_paths:
            p_raw = (raw or "").strip()
            if not p_raw:
                continue
            rel = p_raw.replace("\\", "/").lstrip("/")
            if lib_root and (":" in p_raw or p_raw.startswith("\\\\")):
                p_res = Path(p_raw).resolve()
                rel = p_res.relative_to(lib_root).as_posix() if p_res.is_relative_to(lib_root) else p_res.name
            rel_norm = posixpath.normpath("/" + rel)
            parent_dir = posixpath.dirname(rel_norm)
            name = posixpath.basename(rel_norm.rstrip("/"))
            ol_src_dir = normalize_mount_join(gdrive_mount, parent_dir)
            grouped.setdefault(ol_src_dir, []).append(name)

    dispatched: list[dict[str, Any]] = []
    first_src_dir = ""
    for src_dir, names in grouped.items():
        if not first_src_dir:
            first_src_dir = src_dir
        try:
            res = await openlist_client.copy_paths(
                base_url,
                token,
                src_dir=src_dir,
                dst_dir=dst_dir,
                names=names,
            )
            dispatched.append({"src_dir": src_dir, "dst_dir": dst_dir, "names": names, "ok": True, "resp": res})
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"OpenList 下发复制失败 ({src_dir} -> {dst_dir}): {exc}") from exc

    rclone_cmd = openlist_client.build_rclone_command(base_url, first_src_dir or baidu_mount, dst_dir)
    return {
        "ok": True,
        "direction": body.direction,
        "dst_dir": dst_dir,
        "dispatched": dispatched,
        "rclone_command": rclone_cmd,
    }
