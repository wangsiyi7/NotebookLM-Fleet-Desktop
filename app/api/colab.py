"""Standalone FastAPI router for Google Colab Ultra (1000 Credits) Zero-VPN Cloud Relay."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..adapters.baidupan_adapter import auth_manager, baidu_client
from ..core.colab_bridge import (
    COLAB_JOBS_SUBDIR,
    compute_drive_relative_path,
    create_and_save_colab_job,
    delete_colab_job_record,
    ensure_colab_dirs,
    get_colab_job_detail,
    list_colab_jobs_with_reconcile,
    list_colab_notebook_files,
    reconcile_colab_job_receipt,
    resolve_colab_job_file,
)
from ..core.win_runtime import detect_google_drive_mounts
from ..db import fetch_one, get_settings_map, set_settings_map

router = APIRouter(prefix="/api/colab", tags=["colab-legacy"], deprecated=True)


class ColabDefaultsUpdateRequest(BaseModel):
    workers: int | None = Field(default=None, ge=1, le=8)
    parallel_ranges: int | None = Field(default=None, ge=1, le=8)
    daily_limit_gb: int | None = Field(default=None, ge=0, le=5000)
    secret_configured: bool | None = None
    default_gdrive_subdir: str | None = None
    default_baidu_dir: str | None = None


class ColabStandaloneGenerateRequest(BaseModel):
    direction: str = Field(default="baidu_to_gdrive", pattern="^(baidu_to_gdrive|gdrive_to_baidu)$")
    source_paths: list[str] = Field(..., min_length=1)
    target_dir: str = ""
    title: str = ""
    preserve_tree: bool = True
    skip_existing: bool = True
    workers: int | None = Field(default=None, ge=1, le=8)
    parallel_ranges: int | None = Field(default=None, ge=1, le=8)
    daily_limit_gb: int | None = Field(default=None, ge=0, le=5000)
    exclude_patterns: list[str] = Field(default_factory=list)
    save_to_gdrive: bool = True
    auto_disconnect: bool = True


@router.get("/overview")
async def get_colab_overview(live_check: bool = Query(default=False)) -> dict[str, Any]:
    """Return Baidu credential readiness, Google Drive 04_Colab_Jobs path, defaults, and stats."""
    settings = await get_settings_map()
    summary = auth_manager.status_summary()
    st_obj = auth_manager.reload()
    has_stoken = bool(st_obj.cookies.get("STOKEN")) if st_obj.is_authenticated else False

    if summary["authenticated"] and live_check:
        try:
            summary["user_info"] = await baidu_client.get_user_info()
        except Exception as exc:  # noqa: BLE001
            summary["warning"] = str(exc)

    hub_root = settings.get("drive_hub_root") or "./data/NLM_Hub"
    lib_root = (settings.get("drive_library_root") or "").strip()
    dirs = await asyncio.to_thread(ensure_colab_dirs, hub_root)
    jobs_dir = dirs["jobs_dir"]
    drive_rel_jobs = compute_drive_relative_path(jobs_dir, lib_root)
    mounts = await asyncio.to_thread(detect_google_drive_mounts)
    hub_files = await asyncio.to_thread(list_colab_notebook_files, hub_root)

    agg = await fetch_one(
        """
        SELECT COUNT(*) AS total_jobs,
               SUM(CASE WHEN status IN ('completed', 'paused_daily_limit') THEN 1 ELSE 0 END) AS finished_jobs,
               COALESCE(SUM(completed_files), 0) AS total_completed_files,
               COALESCE(SUM(transferred_bytes), 0) AS total_transferred_bytes
          FROM colab_jobs
        """
    )

    return {
        "baidu": {
            "authenticated": bool(summary.get("authenticated")),
            "mode": summary.get("mode"),
            "has_stoken": has_stoken,
            "user_info": summary.get("user_info"),
            "warning": summary.get("warning"),
        },
        "gdrive": {
            "drive_library_root": lib_root,
            "drive_hub_root": hub_root,
            "jobs_dir": str(jobs_dir),
            "drive_relative_jobs_dir": drive_rel_jobs or f"{Path(hub_root).name}/{COLAB_JOBS_SUBDIR}",
            "mounted": bool(mounts) or (bool(lib_root) and Path(lib_root).exists()),
            "mounts": mounts,
        },
        "defaults": {
            "default_gdrive_subdir": settings.get("baidupan_default_gdrive_subdir", "百度网盘同步"),
            "default_baidu_dir": settings.get("baidupan_default_upload_dir", "/NotebookLM_同步"),
            "workers": int(settings.get("colab_default_workers") or 4),
            "parallel_ranges": int(settings.get("colab_default_parallel_ranges") or 4),
            "daily_limit_gb": int(settings.get("colab_daily_limit_gb") or 700),
            "secret_configured": (settings.get("colab_secret_configured") or "false") == "true",
        },
        "stats": {
            "total_jobs": int((agg or {}).get("total_jobs") or 0),
            "completed_jobs": int((agg or {}).get("finished_jobs") or 0),
            "total_completed_files": int((agg or {}).get("total_completed_files") or 0),
            "total_transferred_bytes": int((agg or {}).get("total_transferred_bytes") or 0),
            "notebook_file_count": len(hub_files),
        },
        "colab_url": "https://colab.research.google.com/",
        "notebooklm_url": "https://notebooklm.google.com/",
    }


@router.put("/defaults")
async def update_colab_defaults(body: ColabDefaultsUpdateRequest) -> dict[str, Any]:
    """Persist standalone Colab execution defaults and secret-readiness flag."""
    updates: dict[str, str] = {}
    if body.workers is not None:
        updates["colab_default_workers"] = str(body.workers)
    if body.parallel_ranges is not None:
        updates["colab_default_parallel_ranges"] = str(body.parallel_ranges)
    if body.daily_limit_gb is not None:
        updates["colab_daily_limit_gb"] = str(body.daily_limit_gb)
    if body.secret_configured is not None:
        updates["colab_secret_configured"] = "true" if body.secret_configured else "false"
    if body.default_gdrive_subdir is not None:
        val = body.default_gdrive_subdir.strip()
        if val:
            updates["baidupan_default_gdrive_subdir"] = val
    if body.default_baidu_dir is not None:
        val = body.default_baidu_dir.strip()
        if val:
            updates["baidupan_default_upload_dir"] = val

    settings = await set_settings_map(updates) if updates else await get_settings_map()
    return {
        "ok": True,
        "defaults": {
            "default_gdrive_subdir": settings.get("baidupan_default_gdrive_subdir", "百度网盘同步"),
            "default_baidu_dir": settings.get("baidupan_default_upload_dir", "/NotebookLM_同步"),
            "workers": int(settings.get("colab_default_workers") or 4),
            "parallel_ranges": int(settings.get("colab_default_parallel_ranges") or 4),
            "daily_limit_gb": int(settings.get("colab_daily_limit_gb") or 700),
            "secret_configured": (settings.get("colab_secret_configured") or "false") == "true",
        },
    }


@router.post("/jobs/generate")
async def generate_colab_standalone_job(body: ColabStandaloneGenerateRequest) -> dict[str, Any]:
    """Generate a Zero-VPN Google Colab `.ipynb` job, save to Hub, and persist ledger record."""
    try:
        return await create_and_save_colab_job(
            direction=body.direction,
            source_paths=body.source_paths,
            target_dir=body.target_dir,
            title=body.title,
            preserve_tree=body.preserve_tree,
            skip_existing=body.skip_existing,
            workers=body.workers,
            parallel_ranges=body.parallel_ranges,
            daily_limit_gb=body.daily_limit_gb,
            exclude_patterns=body.exclude_patterns,
            save_to_gdrive=body.save_to_gdrive,
            auto_disconnect=body.auto_disconnect,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
async def list_colab_jobs(
    limit: int = Query(default=40, ge=1, le=200),
    reconcile: bool = Query(default=True),
) -> dict[str, Any]:
    """List persisted Colab jobs and auto-reconcile any Google Drive completion receipts."""
    return await list_colab_jobs_with_reconcile(limit=limit, reconcile=reconcile)


@router.get("/jobs/{job_id}")
async def get_colab_job(job_id: str) -> dict[str, Any]:
    try:
        return await get_colab_job_detail(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/refresh")
async def refresh_colab_job(job_id: str) -> dict[str, Any]:
    """Re-scan Google Drive manifests for completion receipts of the given Colab job."""
    try:
        job = await reconcile_colab_job_receipt(job_id)
        return {"ok": True, "job": job}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/jobs/{job_id}")
async def delete_colab_job(job_id: str, delete_file: bool = Query(default=False)) -> dict[str, Any]:
    try:
        return await delete_colab_job_record(job_id, delete_file=delete_file)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/files/{filename}/download")
async def download_colab_job_file(filename: str) -> FileResponse:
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


@router.post("/cookie-header")
async def copy_baidu_cookie_for_colab(request: Request) -> dict[str, Any]:
    """Return local Baidu cookie string strictly for loopback copy into Colab Secrets."""
    client_host = (request.client.host if request.client else "") or ""
    if client_host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(status_code=403, detail="出于安全限制，仅允许本机回环请求读取 Cookie")
    st = auth_manager.reload()
    if not st.is_authenticated or st.mode != "cookie":
        raise HTTPException(status_code=400, detail="当前未以 Cookie 模式登录百度网盘")
    return {
        "ok": True,
        "secret_name": "BAIDU_COOKIE",
        "mode": st.mode,
        "cookie_header": st.cookie_header(),
        "has_stoken": bool(st.cookies.get("STOKEN")),
    }
