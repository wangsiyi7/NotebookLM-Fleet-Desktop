"""Unified NotebookLM-Fleet MCP Server (Stdio transport for Antigravity / Gemini CLI)."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import uuid
from pathlib import Path
from typing import Any

# CRITICAL: Stdio MCP servers must NEVER write logs to stdout.
logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

from fastmcp import FastMCP  # noqa: E402

from .adapters import baidupan_adapter, browser_takeover, nlm_py_adapter, official_api  # noqa: E402
from .config import get_chrome_profile_dir, get_settings  # noqa: E402
from .core.cloud_bridge import cloud_bridge_engine  # noqa: E402
from .core.drive_hub import ensure_hub_structure, ensure_topic_folders  # noqa: E402
from .core.quota_poller import poll_all_accounts, poll_one_account  # noqa: E402
from .db import (  # noqa: E402
    TIER_LIMITS,
    execute,
    fetch_all,
    fetch_one,
    get_account_by_id_or_alias,
    get_accounts_with_latest_quota,
    get_settings_map,
    init_db,
    next_cdp_port,
    set_settings_map,
)

mcp = FastMCP("notebooklm-fleet")

_db_initialized = False


async def _ensure_ready() -> None:
    global _db_initialized
    if not _db_initialized:
        await init_db()
        settings = await get_settings_map()
        try:
            ensure_hub_structure(settings["drive_hub_root"])
        except OSError:
            pass
        _db_initialized = True


@mcp.tool()
async def fleet_quota_overview() -> dict[str, Any]:
    """Return 5-hour & weekly remaining percentages, reset times, and auth health for all accounts."""
    await _ensure_ready()
    accounts = await get_accounts_with_latest_quota()
    summary = []
    for a in accounts:
        summary.append(
            {
                "alias": a["alias"],
                "email": a["email"],
                "tier": a["tier"],
                "enabled": bool(a["enabled"]),
                "is_hub_master": bool(a["is_hub_master"]),
                "nlm_auth_status": a["nlm_auth_status"],
                "official_oauth_status": a["official_oauth_status"],
                "five_hour_remaining_pct": a.get("five_hour_remaining_pct"),
                "five_hour_used_pct": a.get("five_hour_used_pct"),
                "five_hour_resets_at": a.get("five_hour_resets_at"),
                "weekly_remaining_pct": a.get("weekly_remaining_pct"),
                "weekly_used_pct": a.get("weekly_used_pct"),
                "weekly_resets_at": a.get("weekly_resets_at"),
                "is_exhausted": bool(a.get("is_exhausted")),
                "captured_at": a.get("quota_captured_at"),
                "actions": a.get("actions") or [],
            }
        )
    return {"accounts": summary, "count": len(summary)}


@mcp.tool()
async def fleet_poll_quotas(alias: str | None = None) -> dict[str, Any]:
    """Force refresh live 5-hour & weekly compute usage for one account (by alias/email) or all enabled accounts."""
    await _ensure_ready()
    if alias:
        acct = await get_account_by_id_or_alias(alias)
        if acct is None:
            raise ValueError(f"找不到账号: {alias}")
        res = await poll_one_account(acct["id"])
        return {"results": [res]}
    results = await poll_all_accounts()
    return {"results": results, "count": len(results)}


@mcp.tool()
async def fleet_list_accounts() -> dict[str, Any]:
    """List all registered Ultra/Pro/Plus/Free accounts with auth & subscription metadata."""
    await _ensure_ready()
    rows = await fetch_all(
        """
        SELECT id, alias, email, tier, nlm_profile, cdp_port, is_hub_master,
               drive_shared_ready, nlm_auth_status, official_oauth_status,
               notebook_limit, source_limit, expire_date, enabled, note
          FROM accounts
         ORDER BY is_hub_master DESC, id ASC
        """
    )
    return {"accounts": rows, "count": len(rows)}


@mcp.tool()
async def fleet_add_account(
    alias: str,
    email: str,
    tier: str = "ultra",
    expire_date: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Register a new Google account (ultra/pro/plus/free) with isolated Chrome & notebooklm-py profiles."""
    await _ensure_ready()
    tier_norm = tier.lower().strip()
    if tier_norm not in TIER_LIMITS:
        raise ValueError("tier 必须是 ultra, pro, plus, free 之一")
    nb_lim, src_lim = TIER_LIMITS[tier_norm]
    chrome_dir = str(get_chrome_profile_dir(alias))
    cdp_port = await next_cdp_port()
    local_status = nlm_py_adapter.check_local_auth(alias)["status"]
    oauth_status = official_api.check_oauth_status(alias)
    new_id = await execute(
        """
        INSERT INTO accounts (
            alias, email, tier, nlm_profile, chrome_profile_dir, cdp_port,
            nlm_auth_status, official_oauth_status, notebook_limit, source_limit,
            expire_date, enabled, note
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        """,
        (
            alias.strip(),
            email.strip(),
            tier_norm,
            alias.strip(),
            chrome_dir,
            cdp_port,
            local_status,
            oauth_status,
            nb_lim,
            src_lim,
            expire_date,
            note,
        ),
    )
    row = await fetch_one("SELECT * FROM accounts WHERE id = ?", (new_id,))
    return {"account": row}


@mcp.tool()
async def fleet_list_topics() -> dict[str, Any]:
    """List unified learning topics across accounts along with Google Drive Hub paths and counts."""
    await _ensure_ready()
    topics = await fetch_all(
        """
        SELECT t.*, a.alias AS master_alias,
               (SELECT COALESCE(MAX(nb.source_count), 0) FROM notebooks nb WHERE nb.topic_id = t.id) AS source_count,
               (SELECT COUNT(*) FROM artifacts ar WHERE ar.topic_id = t.id) AS artifact_count
          FROM topics t
          LEFT JOIN accounts a ON a.id = t.master_account_id
         ORDER BY t.id DESC
        """
    )
    return {"topics": topics, "count": len(topics)}


@mcp.tool()
async def fleet_create_topic_and_ingest(
    topic_name: str,
    sources: list[str],
    master_alias: str | None = None,
) -> dict[str, Any]:
    """Create (or reuse) a learning topic + Drive folder and queue URL / local file / text sources for ingest."""
    await _ensure_ready()
    settings = await get_settings_map()
    folders = ensure_topic_folders(settings["drive_hub_root"], topic_name.strip())

    master = (
        await get_account_by_id_or_alias(master_alias)
        if master_alias
        else await fetch_one("SELECT * FROM accounts ORDER BY is_hub_master DESC, id ASC LIMIT 1")
    )
    master_id = master["id"] if master else None

    topic = await fetch_one("SELECT * FROM topics WHERE name = ?", (topic_name.strip(),))
    if topic is None:
        tid = await execute(
            "INSERT INTO topics (name, drive_folder_path, master_account_id) VALUES (?, ?, ?)",
            (topic_name.strip(), str(folders["topic"]), master_id),
        )
        topic = await fetch_one("SELECT * FROM topics WHERE id = ?", (tid,))
    assert topic is not None

    batch_id = f"ING-{uuid.uuid4().hex[:8]}"
    task_ids: list[int] = []
    for item in sources:
        s = (item or "").strip()
        if not s:
            continue
        if s.startswith(("http://", "https://")):
            ttype = "ingest_url"
            payload = {"url": s}
        elif Path(s).exists():
            ttype = "ingest_file"
            payload = {"file_path": s}
        else:
            ttype = "ingest_text"
            payload = {"title": s[:40], "text": s}

        task_id = await execute(
            """
            INSERT INTO tasks (
                batch_id, topic_id, task_type, payload_json,
                preferred_account_id, tier_requirement, priority, status
            ) VALUES (?, ?, ?, ?, ?, 'any', 20, 'pending')
            """,
            (batch_id, topic["id"], ttype, json.dumps(payload, ensure_ascii=False), master_id),
        )
        task_ids.append(task_id)

    return {
        "topic": topic,
        "drive_sources_dir": str(folders["sources"]),
        "drive_artifacts_dir": str(folders["artifacts"]),
        "batch_id": batch_id,
        "queued_task_ids": task_ids,
    }


@mcp.tool()
async def fleet_enqueue_batch(
    topic_name: str,
    actions: list[str],
    instructions: str | None = None,
    language: str = "zh_Hans",
    policy: str | None = None,
    preferred_alias: str | None = None,
) -> dict[str, Any]:
    """Queue batch Studio generation or Chat Q&A tasks for a topic across the quota-aware account pool."""
    from .core.knowledge_studio import creation_error
    reason = creation_error([action.strip() for action in actions])
    if reason:
        raise ValueError(reason)
    await _ensure_ready()
    resolved_lang = nlm_py_adapter.normalize_studio_language(language)
    topic = await fetch_one("SELECT * FROM topics WHERE name = ?", (topic_name.strip(),))
    if topic is None:
        settings = await get_settings_map()
        folders = ensure_topic_folders(settings["drive_hub_root"], topic_name.strip())
        master = await fetch_one("SELECT id FROM accounts ORDER BY is_hub_master DESC, id ASC LIMIT 1")
        tid = await execute(
            "INSERT INTO topics (name, drive_folder_path, master_account_id) VALUES (?, ?, ?)",
            (topic_name.strip(), str(folders["topic"]), master["id"] if master else None),
        )
        topic = await fetch_one("SELECT * FROM topics WHERE id = ?", (tid,))
    assert topic is not None

    if policy and policy in ("conserve_ultra", "ultra_first", "balanced"):
        await set_settings_map({"tier_policy": policy})

    pref_id = None
    if preferred_alias:
        acct = await get_account_by_id_or_alias(preferred_alias)
        if acct is None:
            raise ValueError(f"找不到偏好账号: {preferred_alias}")
        pref_id = acct["id"]

    batch_id = f"B-{uuid.uuid4().hex[:8]}"
    task_ids: list[int] = []
    for action in actions:
        payload: dict[str, Any] = {"language": resolved_lang}
        if instructions:
            payload["instructions"] = instructions
        if action == "chat":
            payload["question"] = instructions or "请总结核心观点、关键概念与可执行建议。"
            payload["save_as_note"] = True

        tid = await execute(
            """
            INSERT INTO tasks (
                batch_id, topic_id, task_type, payload_json,
                preferred_account_id, tier_requirement, priority, status
            ) VALUES (?, ?, ?, ?, ?, 'any', 50, 'pending')
            """,
            (batch_id, topic["id"], action.strip(), json.dumps(payload, ensure_ascii=False), pref_id),
        )
        task_ids.append(tid)

    return {"batch_id": batch_id, "topic": topic["name"], "queued_count": len(task_ids), "task_ids": task_ids}


@mcp.tool()
async def fleet_task_status(
    batch_id: str | None = None,
    status: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """Inspect queued, running, waiting_quota, deferred_later, done, or failed tasks and their Drive paths."""
    await _ensure_ready()
    clauses: list[str] = []
    params: list[Any] = []
    if batch_id:
        clauses.append("t.batch_id = ?")
        params.append(batch_id)
    if status:
        clauses.append("t.status = ?")
        params.append(status)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = await fetch_all(
        f"""
        SELECT t.id, t.batch_id, tp.name AS topic_name, t.task_type, t.status,
               aa.alias AS assigned_alias, t.channel_used, t.est_cost_pct,
               t.actual_delta_5h_pct, t.scheduled_after, t.result_artifact_path,
               t.result_text, t.error_msg, t.created_at, t.finished_at
          FROM tasks t
          LEFT JOIN topics tp ON tp.id = t.topic_id
          LEFT JOIN accounts aa ON aa.id = t.assigned_account_id
         {where_sql}
         ORDER BY t.id DESC
         LIMIT ?
        """,
        (*params, limit),
    )
    return {"tasks": rows, "count": len(rows)}


@mcp.tool()
async def fleet_control_task(task_id: int, action: str = "retry") -> dict[str, Any]:
    """Cancel a pending/waiting task or retry a failed/canceled task."""
    await _ensure_ready()
    task = await fetch_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if task is None:
        raise ValueError(f"任务不存在: {task_id}")
    act = action.lower().strip()
    if act == "cancel":
        await execute(
            "UPDATE tasks SET status = 'canceled', finished_at = datetime('now', 'localtime') WHERE id = ?",
            (task_id,),
        )
    elif act == "retry":
        await execute(
            "UPDATE tasks SET status = 'pending', scheduled_after = NULL, error_msg = NULL, finished_at = NULL WHERE id = ?",
            (task_id,),
        )
    else:
        raise ValueError("action 必须是 cancel 或 retry")
    return {"task": await fetch_one("SELECT * FROM tasks WHERE id = ?", (task_id,))}


@mcp.tool()
async def fleet_open_account_browser(
    alias: str,
    mode: str = "nlm_login",
    url: str = "https://notebook.google.com/",
) -> dict[str, Any]:
    """Open an isolated Chrome window for one account (mode: 'nlm_login', 'chrome', or 'official_oauth')."""
    await _ensure_ready()
    acct = await get_account_by_id_or_alias(alias)
    if acct is None:
        raise ValueError(f"找不到账号: {alias}")
    m = mode.lower().strip()
    if m == "nlm_login":
        return nlm_py_adapter.launch_nlm_login(acct["nlm_profile"], browser="chrome")
    if m == "chrome":
        cdp_port = int(acct.get("cdp_port") or await next_cdp_port())
        return browser_takeover.open_account_browser(
            acct["alias"], acct["chrome_profile_dir"], cdp_port, url=url
        )
    if m == "official_oauth":
        settings = await get_settings_map()
        proxy = (settings.get("official_proxy_url") or "").strip() or None
        auth_url, port, finish_fn = official_api.start_oauth_flow_for_account(acct["alias"], proxy=proxy)

        async def _wait_and_save() -> None:
            try:
                await asyncio.to_thread(finish_fn)
                await execute(
                    "UPDATE accounts SET official_oauth_status = 'ok', updated_at = datetime('now', 'localtime') WHERE id = ?",
                    (acct["id"],),
                )
            except Exception:  # noqa: BLE001
                await execute(
                    "UPDATE accounts SET official_oauth_status = 'error', updated_at = datetime('now', 'localtime') WHERE id = ?",
                    (acct["id"],),
                )

        asyncio.create_task(_wait_and_save())
        cfg = get_settings()
        return {
            "started": True,
            "alias": acct["alias"],
            "callback_port": port,
            "auth_url": auth_url,
            "web_redirect_url": f"http://{cfg.host}:{cfg.port}/api/accounts/{acct['id']}/oauth-redirect",
        }
    raise ValueError("mode 必须是 nlm_login, chrome 或 official_oauth")


@mcp.tool()
async def fleet_bridge_status() -> dict[str, Any]:
    """Return Baidu Netdisk session/quota status and detected Windows Google Drive mount paths."""
    await _ensure_ready()
    summary = baidupan_adapter.auth_manager.status_summary()
    quota = None
    if summary.get("authenticated"):
        try:
            summary["user_info"] = await baidupan_adapter.baidu_client.get_user_info()
            quota = await baidupan_adapter.baidu_client.get_quota()
        except Exception as exc:  # noqa: BLE001
            summary["warning"] = str(exc)
    settings = await get_settings_map()
    return {
        "baidu": {**summary, "quota": quota},
        "drive_library_root": settings.get("drive_library_root", ""),
        "drive_hub_root": settings.get("drive_hub_root", ""),
    }


@mcp.tool()
async def fleet_bridge_list_baidu(path: str = "/", limit: int = 100) -> dict[str, Any]:
    """Browse files and folders inside Baidu Netdisk at the given path."""
    await _ensure_ready()
    items = await baidupan_adapter.baidu_client.list_files(path, limit=limit)
    return {"path": path, "items": [it.to_dict() for it in items]}


@mcp.tool()
async def fleet_bridge_sync_to_gdrive(
    source_paths: list[str],
    gdrive_subdir: str = "",
    preserve_tree: bool = True,
    skip_existing: bool = True,
    auto_ingest_topic_id: int | None = None,
) -> dict[str, Any]:
    """Create a Baidu Netdisk -> Google Drive migration job (optionally enqueueing ingest into a NotebookLM topic)."""
    await _ensure_ready()
    return await cloud_bridge_engine.create_baidu_to_gdrive_job(
        source_paths=source_paths,
        gdrive_subdir=gdrive_subdir or None,
        preserve_tree=preserve_tree,
        skip_existing=skip_existing,
        auto_ingest_topic_id=auto_ingest_topic_id,
        wait=False,
    )


@mcp.tool()
async def fleet_bridge_sync_to_baidu(
    local_paths: list[str],
    baidu_target_dir: str = "/NotebookLM_同步",
    preserve_tree: bool = True,
    skip_existing: bool = True,
) -> dict[str, Any]:
    """Create a Google Drive / Workspace -> Baidu Netdisk upload sync job."""
    await _ensure_ready()
    return await cloud_bridge_engine.create_gdrive_to_baidu_job(
        local_paths=local_paths,
        baidu_target_dir=baidu_target_dir,
        preserve_tree=preserve_tree,
        skip_existing=skip_existing,
        wait=False,
    )


@mcp.tool()
async def fleet_bridge_job_status(job_id: str | None = None, limit: int = 20) -> dict[str, Any]:
    """Check status of a specific cloud bridge job (with items) or list recent bridge jobs."""
    await _ensure_ready()
    if job_id:
        return await cloud_bridge_engine.get_job(job_id, include_items=True)
    return {"jobs": await cloud_bridge_engine.list_jobs(limit=limit)}


@mcp.tool()
async def fleet_bridge_generate_colab(
    source_paths: list[str],
    direction: str = "baidu_to_gdrive",
    target_dir: str = "",
    preserve_tree: bool = True,
    skip_existing: bool = True,
    title: str = "",
    daily_limit_gb: int = 700,
) -> dict[str, Any]:
    """Generate a zero-VPN Google Colab (.ipynb) cloud transfer notebook, save to Drive Hub 04_Colab_Jobs, and record it in colab_jobs."""
    await _ensure_ready()
    from .core.colab_bridge import create_and_save_colab_job

    res = await create_and_save_colab_job(
        direction=direction,
        source_paths=source_paths,
        target_dir=target_dir,
        title=title,
        preserve_tree=preserve_tree,
        skip_existing=skip_existing,
        daily_limit_gb=daily_limit_gb,
        save_to_gdrive=True,
    )
    return {
        "ok": True,
        "job_id": res["job_id"],
        "direction": res["direction"],
        "target_dir": res["target_dir"],
        "filename": res["filename"],
        "saved_path": res["saved_path"],
        "drive_relative_path": res["drive_relative_path"],
        "cell_count": res["cell_count"],
        "colab_url": res["colab_url"],
    }


@mcp.tool()
async def fleet_colab_jobs(job_id: str | None = None, limit: int = 20) -> dict[str, Any]:
    """List or inspect persisted Google Colab cloud transfer jobs with automatic Google Drive receipt reconciliation."""
    await _ensure_ready()
    from .core.colab_bridge import get_colab_job_detail, list_colab_jobs_with_reconcile

    if job_id:
        return await get_colab_job_detail(job_id)
    return await list_colab_jobs_with_reconcile(limit=limit, reconcile=True)


@mcp.tool()
async def fleet_bridge_openlist_copy(
    source_paths: list[str],
    direction: str = "baidu_to_gdrive",
    target_subdir: str = "",
) -> dict[str, Any]:
    """Dispatch a server-to-server copy job to a configured remote OpenList instance."""
    await _ensure_ready()
    import posixpath
    from .adapters.baidupan_adapter import normalize_pan_path
    from .adapters.openlist_adapter import normalize_mount_join, openlist_client

    settings = await get_settings_map()
    base_url = (settings.get("openlist_base_url") or "").strip()
    token = (settings.get("openlist_token") or "").strip()
    if not base_url:
        raise ValueError("尚未配置 openlist_base_url")
    baidu_mount = settings.get("openlist_baidu_mount") or "/baidu"
    gdrive_mount = settings.get("openlist_gdrive_mount") or "/gdrive"

    dst_mount = gdrive_mount if direction == "baidu_to_gdrive" else baidu_mount
    src_mount = baidu_mount if direction == "baidu_to_gdrive" else gdrive_mount
    default_sub = (
        settings.get("baidupan_default_gdrive_subdir", "百度网盘同步")
        if direction == "baidu_to_gdrive"
        else settings.get("baidupan_default_upload_dir", "/NotebookLM_同步")
    )
    dst_dir = normalize_mount_join(dst_mount, (target_subdir or "").strip() or default_sub)
    grouped: dict[str, list[str]] = {}
    for raw in source_paths:
        norm = normalize_pan_path(raw)
        if norm == "/":
            raise ValueError("请选择具体文件或子目录")
        src_dir = normalize_mount_join(src_mount, posixpath.dirname(norm))
        grouped.setdefault(src_dir, []).append(posixpath.basename(norm.rstrip("/")))
    results = []
    for sdir, names in grouped.items():
        resp = await openlist_client.copy_paths(base_url, token, src_dir=sdir, dst_dir=dst_dir, names=names)
        results.append({"src_dir": sdir, "dst_dir": dst_dir, "names": names, "resp": resp})
    return {"ok": True, "dispatched": results}


if __name__ == "__main__":
    mcp.run()
