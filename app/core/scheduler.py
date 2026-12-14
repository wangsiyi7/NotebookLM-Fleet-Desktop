"""Quota-aware, tier-aware task scheduler and background execution worker."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
import weakref
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..adapters import browser_takeover, nlm_py_adapter
from ..adapters.router import CapabilityRouter
from ..config import get_db_path
from ..db import (
    TIER_LIMITS,
    execute,
    fetch_all,
    fetch_one,
    get_db,
    get_accounts_with_latest_quota,
    get_settings_map,
)
from .coupling import ensure_topic_notebook_for_account, extract_drive_file_id
from .drive_hub import ensure_topic_folders, sanitize_topic_name, save_text_export
from .quota_poller import poll_one_account
from .studio_rules import SLOT_LIMIT, STUDIO_TASKS, action_cost, action_row as _find_action_quota

logger = logging.getLogger(__name__)

HEAVY_TASKS = frozenset({"cinematic_video", "video", "audio", "slide_deck"})
OFFICIAL_SUPPORTED_TASKS = frozenset({"ingest_url", "ingest_text", "ingest_file"})
LATER_SUPPORTED_TASKS = frozenset(
    {"audio", "video", "slide_deck", "quiz", "flashcards", "infographic", "report", "study_guide"}
)
ALLOWED_TASK_TYPES = frozenset(
    STUDIO_TASKS | OFFICIAL_SUPPORTED_TASKS | {"ingest_drive", "share_notebook", "chat"}
)

DEFAULT_COST_EST: dict[str, float] = {
    "cinematic_video": 15.0,
    "video": 12.0,
    "audio": 10.0,
    "slide_deck": 8.0,
    "infographic": 6.0,
    "report": 4.0,
    "study_guide": 4.0,
    "quiz": 3.0,
    "flashcards": 3.0,
    "mind_map": 2.0,
    "data_table": 3.0,
    "chat": 1.0,
    "ingest_url": 0.0,
    "ingest_file": 0.0,
    "ingest_drive": 0.0,
    "ingest_text": 0.0,
    "share_notebook": 0.0,
}


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _tier_matches(tier: str, req: str) -> bool:
    if req in ("any", "free_ok", "", None):
        return True
    if req == "ultra":
        return tier == "ultra"
    if req == "pro_plus":
        return tier in ("ultra", "pro", "plus")
    return True


def _tier_weight(tier: str, task_type: str, policy: str) -> float:
    if policy == "ultra_first":
        return {"ultra": 100.0, "pro": 50.0, "plus": 30.0, "free": 10.0}.get(tier, 10.0)
    if policy == "balanced":
        return 40.0
    # Default: conserve_ultra (heavy -> ultra, light -> free/pro first)
    if task_type in HEAVY_TASKS:
        return {"ultra": 100.0, "pro": 50.0, "plus": 30.0, "free": 10.0}.get(tier, 10.0)
    return {"free": 70.0, "pro": 50.0, "plus": 35.0, "ultra": 10.0}.get(tier, 10.0)


def select_account_for_task(
    task: dict[str, Any],
    accounts_with_quota: list[dict[str, Any]],
    settings: dict[str, str],
    busy_account_ids: set[int],
    *,
    source_count: int = 0,
    now: datetime | None = None,
) -> tuple[dict[str, Any] | None, str, float, str | None]:
    """Select the best account for a task.

    Returns:
        (account_or_none, decision, est_cost_pct, scheduled_after_iso)
        decision in: 'run' | 'deferred_later' | 'waiting_quota' | 'no_eligible_account'
    """
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    task_type = task["task_type"]
    tier_req = task.get("tier_requirement") or "any"
    policy = settings.get("tier_policy") or "conserve_ultra"
    safety_buffer = float(settings.get("safety_buffer_pct") or 10.0)

    payload: dict[str, Any] = {}
    try:
        payload = json.loads(task.get("payload_json") or "{}")
    except json.JSONDecodeError:
        payload = {}
    strict_account = bool(payload.get("strict_account"))
    collaborative = bool(payload.get("collaborative"))
    if collaborative:
        safety_buffer = float(settings.get("borrow_safety_buffer_pct") or safety_buffer)
        if payload.get("source_ids"):
            source_count = len(payload["source_ids"])
    pref_id = task.get("preferred_account_id")
    official_ready = (
        str(settings.get("official_api_enabled", "false")).lower() == "true"
        and bool((settings.get("official_api_project_id") or "").strip())
    )

    eligible: list[dict[str, Any]] = []
    for acct in accounts_with_quota:
        if not acct.get("enabled"):
            continue
        can_ch2 = acct.get("nlm_auth_status") == "ok"
        can_ch1 = (
            task_type in OFFICIAL_SUPPORTED_TASKS
            and official_ready
            and acct.get("official_oauth_status") == "ok"
        )
        can_use_browser = task_type == "browser_site" and bool(acct.get("cdp_port"))
        if not can_use_browser and (task_type == "browser_site" or (not can_ch2 and not can_ch1)):
            continue
        if acct["id"] in busy_account_ids:
            continue
        if strict_account and acct["id"] != pref_id:
            continue
        tier = acct.get("tier") or "free"
        if (task_type == "cinematic_video" and tier != "ultra") or not _tier_matches(tier, tier_req):
            continue
        src_limit = acct.get("source_limit") or TIER_LIMITS.get(tier, (100, 50))[1]
        if source_count > src_limit:
            continue
        eligible.append(acct)

    if not eligible:
        return None, "no_eligible_account", DEFAULT_COST_EST.get(task_type, 2.0), None

    best_acct: dict[str, Any] | None = None
    best_score = float("-inf")
    best_cost = DEFAULT_COST_EST.get(task_type, 2.0)

    for acct in eligible:
        action_row = _find_action_quota(acct, task_type)
        est_cost = action_cost(acct, task_type)
        if est_cost is None:
            est_cost = DEFAULT_COST_EST.get(task_type, 2.0)
        if collaborative and (action_row or {}).get("remaining_deferred_artifact_generations") == 0:
            continue
        has_snapshot = acct.get("quota_status") not in (None, "error") and (
            acct.get("five_hour_remaining_pct") is not None
        )
        if has_snapshot:
            if acct.get("is_exhausted"):
                continue
            if action_row is not None and action_row.get("has_sufficient_quota") is False:
                continue
            five_rem = float(acct["five_hour_remaining_pct"])
            weekly_rem = (
                float(acct["weekly_remaining_pct"])
                if acct.get("weekly_remaining_pct") is not None
                else 100.0
            )
            if est_cost > 0:
                if (five_rem - est_cost) < safety_buffer:
                    continue
                if weekly_rem < 5.0:
                    continue
        elif collaborative:
            continue
        else:
            five_rem = 100.0
            weekly_rem = 100.0

        tier = acct.get("tier") or "free"
        score = _tier_weight(tier, task_type, policy)

        reset_dt = _parse_iso_utc(acct.get("five_hour_resets_at"))
        if reset_dt is not None and reset_dt > now_utc:
            hours_to_reset = max(0.0, min(5.0, (reset_dt - now_utc).total_seconds() / 3600.0))
            score += (5.0 - hours_to_reset) * 6.0

        score += weekly_rem * 0.2
        score += five_rem * 0.05
        if pref_id and acct["id"] == pref_id:
            score += 500.0

        if score > best_score:
            best_score = score
            best_acct = acct
            best_cost = est_cost

    if best_acct is not None:
        return best_acct, "run", best_cost, None

    # No immediate quota capacity — check Generate Later slot if supported.
    if task_type in LATER_SUPPORTED_TASKS and not collaborative:
        deferred_candidates: list[tuple[int, dict[str, Any], float]] = []
        for acct in eligible:
            action_row = _find_action_quota(acct, task_type)
            slots = int((action_row or {}).get("remaining_deferred_artifact_generations") or 0)
            if slots > 0:
                est_c = (
                    float(action_row["estimated_cost_percent"])
                    if action_row and action_row.get("estimated_cost_percent") is not None
                    else DEFAULT_COST_EST.get(task_type, 4.0)
                )
                deferred_candidates.append((slots, acct, est_c))
        if deferred_candidates:
            deferred_candidates.sort(key=lambda item: item[0], reverse=True)
            _, chosen, chosen_cost = deferred_candidates[0]
            return chosen, "deferred_later", chosen_cost, None

    # Compute earliest 5-hour window reset + 2 minutes buffer.
    resets = [
        dt
        for dt in (_parse_iso_utc(a.get("five_hour_resets_at")) for a in eligible)
        if dt is not None and dt > now_utc
    ]
    if resets:
        wake_dt = min(resets) + timedelta(minutes=2)
    else:
        wake_dt = now_utc + timedelta(minutes=15)
    return None, "waiting_quota", best_cost, wake_dt.isoformat()


_BG_SCHEDULER_TASKS: set[asyncio.Task[Any]] = set()
_ACCOUNT_COOLDOWN_UNTIL: dict[tuple[Path, int], float] = {}


def _cooldown_database(db_path: Path | None) -> Path:
    """Keep account IDs local to the actual ledger, including an active restore."""
    return (db_path if db_path is not None else get_db_path()).resolve()


async def _execute_single_task(
    task: dict[str, Any],
    account: dict[str, Any],
    *,
    later: bool,
    est_cost: float,
    db_path: Path | None = None,
    mark_running: bool = True,
) -> None:
    settings = await get_settings_map(db_path=db_path)
    router = CapabilityRouter(settings)
    task_type = task["task_type"]
    payload: dict[str, Any] = {}
    try:
        payload = json.loads(task.get("payload_json") or "{}")
    except json.JSONDecodeError:
        payload = {}

    pre_five_used = account.get("five_hour_used_pct")
    topic = (
        await fetch_one("SELECT * FROM topics WHERE id = ?", (task["topic_id"],), db_path=db_path)
        if task.get("topic_id")
        else None
    )

    if mark_running:
        await execute(
            """
            UPDATE tasks
               SET status = 'running',
                   assigned_account_id = ?,
                   est_cost_pct = ?,
                   started_at = datetime('now', 'localtime'),
                   error_msg = NULL
             WHERE id = ?
            """,
            (account["id"], est_cost, task["id"]),
            db_path=db_path,
        )

    channel_used = "notebooklm_py"
    remote_task_id = None
    result_artifact_path = None
    result_text = None
    final_status = "done"

    try:
        # Resolve target notebook (always load nb_row when notebook_id is present so artifacts link properly).
        nb_row = (
            await fetch_one(
                "SELECT * FROM notebooks WHERE id = ?", (task["notebook_id"],), db_path=db_path
            )
            if task.get("notebook_id")
            else None
        )
        remote_nb_id = payload.get("remote_notebook_id") or (
            nb_row["remote_notebook_id"] if nb_row else None
        )

        if not remote_nb_id and topic is not None:
            nb_row, remote_nb_id, is_shared = await ensure_topic_notebook_for_account(
                topic, account, router, db_path=db_path
            )
        else:
            is_shared = False

        if not remote_nb_id:
            raise ValueError("任务缺少关联主题或笔记本 ID")

        hub_root = settings.get("drive_hub_root") or ""
        topic_name = topic["name"] if topic else None
        submit_only = payload.get("submit_only") is True
        if submit_only or task_type == "browser_site" or payload.get("archive_result") is False:
            out_dir = ""
        elif topic_name and hub_root:
            out_dir = str(ensure_topic_folders(hub_root, topic_name)["artifacts"])
        elif nb_row and nb_row.get("title") and hub_root:
            out_dir = str(Path(hub_root) / "03_Exports" / sanitize_topic_name(nb_row["title"]))
        else:
            out_dir = str(Path(hub_root) / "03_Exports")

        target_nb_row_id = nb_row["id"] if nb_row else task.get("notebook_id")

        async def _on_started(remote_tid: str, lang_note: str | None) -> None:
            msg = f"云端生成中 (task_id={remote_tid})…"
            if lang_note:
                msg = f"{lang_note} · {msg}"
            await execute(
                "UPDATE tasks SET remote_task_id = ?, result_text = ? WHERE id = ?",
                (remote_tid, msg, task["id"]),
                db_path=db_path,
            )

        if task_type == "ingest_url":
            _, channel_used = await router.ingest_url(
                account, remote_nb_id, payload["url"], title=payload.get("title")
            )
            result_text = f"已导入 URL: {payload['url']}"
        elif task_type == "ingest_text":
            _, channel_used = await router.ingest_text(
                account, remote_nb_id, payload.get("title") or "笔记文本", payload["text"]
            )
            result_text = f"已导入文本: {payload.get('title') or '笔记文本'}"
        elif task_type == "ingest_file":
            _, channel_used = await router.ingest_file(
                account, remote_nb_id, payload["file_path"], title=payload.get("title")
            )
            result_text = f"已导入文件: {payload['file_path']}"
        elif task_type == "ingest_drive":
            fid = extract_drive_file_id(payload["file_id"])
            _, channel_used = await router.ingest_drive(
                account,
                remote_nb_id,
                fid,
                payload.get("title") or fid,
                mime_type=payload.get("mime_type") or "google-doc",
                upload_only=bool(payload.get("upload_only")),
            )
            result_text = f"已导入 Drive 资源: {fid}"
        elif task_type == "share_notebook":
            _, channel_used = await router.share_editor(
                account, remote_nb_id, payload["target_email"], notify=bool(payload.get("notify", False))
            )
            result_text = f"已共享 Editor 给 {payload['target_email']}"
        elif task_type == "browser_site":
            channel_used = "browser"
            remote_task_id = task.get("remote_task_id")
            if remote_task_id:
                raise RuntimeError("该 Site 请求已可能提交，请先在原笔记本 Chat 和 Studio 核对")

            async def mark_browser_submission() -> None:
                await _on_started(f"site-browser-{task['id']}", None)

            await browser_takeover.submit_notebook_site(
                account["cdp_port"], remote_nb_id, account["email"], payload["instructions"],
                mark_browser_submission,
            )
            remote_task_id = f"site-browser-{task['id']}"
            final_status = "deferred_later"
            result_text = "已确认 Site 提示词发到 NotebookLM Chat。请在 Studio 核对生成结果。"
        elif task_type == "chat":
            res, channel_used = await router.ask(
                account,
                remote_nb_id,
                payload["question"],
                save_as_note=bool(payload.get("save_as_note", True)),
                note_title=payload.get("note_title"),
            )
            result_text = res.get("answer", "")
            if hub_root and result_text and payload.get("archive_result") is not False:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                export_md = f"# {payload['question']}\n\n{result_text}\n"
                saved_path = save_text_export(hub_root, topic_name, f"chat_{stamp}.md", export_md)
                result_artifact_path = str(saved_path)
                await execute(
                    """
                    INSERT INTO artifacts (topic_id, task_id, account_id, notebook_id, kind, title, local_drive_path)
                    VALUES (?, ?, ?, ?, 'chat_export', ?, ?)
                    """,
                    (
                        task.get("topic_id"),
                        task["id"],
                        account["id"],
                        target_nb_row_id,
                        payload["question"][:80],
                        result_artifact_path,
                    ),
                    db_path=db_path,
                )
        elif task_type in STUDIO_TASKS:
            raw_lang = payload.get("language") or settings.get("default_language") or "zh_Hans"
            gen_title_prefix = topic_name or (nb_row["title"] if nb_row and nb_row.get("title") else "")
            existing_remote_tid = (task.get("remote_task_id") or "").strip() or None
            try:
                res, channel_used = await router.generate_and_download(
                    account,
                    remote_nb_id,
                    task_type,
                    out_dir,
                    instructions=payload.get("instructions"),
                    language=raw_lang,
                    later=later,
                    title_prefix=gen_title_prefix,
                    on_started=_on_started,
                    resume_task_id=existing_remote_tid,
                    **({"source_ids": payload["source_ids"]} if payload.get("source_ids") else {}),
                    **({"submit_only": True} if submit_only else {}),
                )
            except Exception as shared_exc:
                # Fallback to Drive mirror mode if shared Editor execution failed due to permission/owner limits.
                if is_shared and topic and (topic.get("coupling_mode") or "shared_with_drive_fallback") == "shared_with_drive_fallback":
                    logger.warning("Shared execution failed (%s), retrying via Drive mirror on %s", shared_exc, account["alias"])
                    nb_row, mirror_nb_id, _ = await ensure_topic_notebook_for_account(
                        topic, account, router, db_path=db_path, force_mirror=True
                    )
                    target_nb_row_id = nb_row["id"] if nb_row else task.get("notebook_id")
                    res, channel_used = await router.generate_and_download(
                        account,
                        mirror_nb_id,
                        task_type,
                        out_dir,
                        instructions=payload.get("instructions"),
                        language=raw_lang,
                        later=later,
                        title_prefix=gen_title_prefix,
                        on_started=_on_started,
                        **({"source_ids": payload["source_ids"]} if payload.get("source_ids") else {}),
                        **({"submit_only": True} if submit_only else {}),
                    )
                else:
                    raise

            remote_task_id = res.get("remote_task_id")
            result_artifact_path = res.get("local_drive_path")
            note_prefix = f"{res['note']} · " if res.get("note") else ""
            if res.get("status") == "deferred_later":
                final_status = "deferred_later"
                result_text = f"{note_prefix}已提交 Generate Later 延时队列 (task_id={remote_task_id})"
            elif res.get("status") == "submitted_timeout":
                final_status = "deferred_later"
                result_text = res.get("note") or f"已提交云端生成 (task_id={remote_task_id})，请稍后同步查看"
            else:
                result_text = f"{note_prefix}已生成并归档至 {result_artifact_path}"
                await execute(
                    """
                    INSERT INTO artifacts (
                        topic_id, task_id, account_id, notebook_id, remote_artifact_id,
                        kind, title, local_drive_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task.get("topic_id"),
                        task["id"],
                        account["id"],
                        target_nb_row_id,
                        remote_task_id,
                        task_type,
                        res.get("title") or task_type,
                        result_artifact_path,
                    ),
                    db_path=db_path,
                )
        else:
            raise ValueError(f"不支持的任务类型: {task_type}")

        # Measure actual 5h usage delta after task execution.
        actual_delta = None
        after_remaining = None
        if task_type in STUDIO_TASKS or task_type == "chat":
            try:
                post_usage = await poll_one_account(
                    account["id"], db_path=db_path, **({"auto_refresh": False} if payload.get("collaborative") else {})
                )
                post_five = post_usage.get("five_hour_used_pct")
                after_remaining = post_usage.get("five_hour_remaining_pct")
                window = account.get("five_hour_resets_at")
                if (pre_five_used is not None and post_five is not None and post_five >= pre_five_used
                        and (not window or window == post_usage.get("five_hour_resets_at"))):
                    actual_delta = round(float(post_five) - float(pre_five_used), 4)
            except Exception as poll_exc:  # noqa: BLE001
                logger.warning("Post-task quota poll failed for %s: %s", account["alias"], poll_exc)

        await execute(
            """
            UPDATE tasks
               SET status = ?,
                   channel_used = ?,
                   remote_task_id = ?,
                   result_artifact_path = ?,
                   result_text = ?,
                   actual_delta_5h_pct = ?,
                   after_remaining_pct = ?,
                   finished_at = datetime('now', 'localtime')
             WHERE id = ?
            """,
            (
                final_status,
                channel_used,
                remote_task_id,
                result_artifact_path,
                result_text,
                actual_delta,
                after_remaining,
                task["id"],
            ),
            db_path=db_path,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Task %s failed on %s: %s", task["id"], account["alias"], exc)
        await execute(
            """
            UPDATE tasks
               SET status = 'failed',
                   channel_used = ?,
                   error_msg = ?,
                   finished_at = datetime('now', 'localtime')
             WHERE id = ?
            """,
            (channel_used, str(exc)[:1000], task["id"]),
            db_path=db_path,
        )
    finally:
        delay_min = float(settings.get("task_delay_min_sec") or 8)
        delay_max = float(settings.get("task_delay_max_sec") or 18)
        _ACCOUNT_COOLDOWN_UNTIL[(_cooldown_database(db_path), int(account["id"]))] = (
            time.monotonic() + random.uniform(delay_min, max(delay_min, delay_max))
        )


_SCHEDULER_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


def _get_scheduler_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _SCHEDULER_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _SCHEDULER_LOCKS[loop] = lock
    return lock


async def cancel_background_tasks() -> None:
    """Cancel all in-flight asynchronous task runners on application shutdown."""
    tasks = list(_BG_SCHEDULER_TASKS)
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _BG_SCHEDULER_TASKS.clear()


async def run_scheduler_tick(*, db_path: Path | None = None, wait: bool = False) -> int:
    """Inspect pending/waiting tasks and dispatch eligible work across idle accounts."""
    coros: list[Any] = []
    async with _get_scheduler_lock():
        dispatched, coros = await _run_scheduler_tick_locked(db_path=db_path, wait=wait)
    if wait and coros:
        await asyncio.gather(*coros)
    return dispatched


async def _run_scheduler_tick_locked(
    *, db_path: Path | None = None, wait: bool = False
) -> tuple[int, list[Any]]:
    now_utc = datetime.now(timezone.utc)
    now_mono = time.monotonic()
    db_key = _cooldown_database(db_path)
    tasks = await fetch_all(
        """
        SELECT t.*, nb.source_count AS nb_source_count
          FROM tasks t
          LEFT JOIN notebooks nb ON nb.id = t.notebook_id
         WHERE t.status IN ('pending', 'waiting_quota')
         ORDER BY t.priority ASC, t.id ASC
         LIMIT 20
        """,
        db_path=db_path,
    )
    if not tasks:
        return 0, []

    running_rows = await fetch_all(
        "SELECT assigned_account_id FROM tasks WHERE status = 'running' AND assigned_account_id IS NOT NULL",
        db_path=db_path,
    )
    busy_ids: set[int] = {int(r["assigned_account_id"]) for r in running_rows}
    for (k_db, aid), until in list(_ACCOUNT_COOLDOWN_UNTIL.items()):
        if k_db == db_key and until > now_mono:
            busy_ids.add(aid)
        elif until <= now_mono:
            _ACCOUNT_COOLDOWN_UNTIL.pop((k_db, aid), None)

    accounts = await get_accounts_with_latest_quota(db_path=db_path)
    settings = await get_settings_map(db_path=db_path)

    slot_limit = max(1, min(SLOT_LIMIT, int(settings.get("max_studio_slots") or SLOT_LIMIT)))
    # 只有提交后仍在云端处理的 Studio 生成占用本地配额，聊天和普通导入不占位。
    studio_types = tuple(sorted(STUDIO_TASKS))
    slots_sql = ",".join("?" for _ in studio_types)
    at_limit = {
        int(row["aid"]) for row in await fetch_all(
            f"""SELECT assigned_account_id AS aid FROM tasks WHERE status='deferred_later'
                AND assigned_account_id IS NOT NULL AND task_type IN ({slots_sql})
                GROUP BY aid HAVING count(*)>=?""",
            (*studio_types, slot_limit), db_path=db_path,
        )
    }

    # Preload max source counts per topic in one batched query (eliminates N+1 lookups).
    missing_topic_ids = sorted(
        {
            int(t["topic_id"])
            for t in tasks
            if int(t.get("nb_source_count") or 0) == 0 and t.get("topic_id")
        }
    )
    topic_max_sources: dict[int, int] = {}
    if missing_topic_ids:
        placeholders = ",".join("?" for _ in missing_topic_ids)
        topic_rows = await fetch_all(
            f"SELECT topic_id, COALESCE(MAX(source_count), 0) AS max_src FROM notebooks WHERE topic_id IN ({placeholders}) GROUP BY topic_id",
            tuple(missing_topic_ids),
            db_path=db_path,
        )
        topic_max_sources = {int(r["topic_id"]): int(r["max_src"] or 0) for r in topic_rows}

    dispatched = 0
    sync_coros: list[Any] = []
    for task in tasks:
        sched_after = _parse_iso_utc(task.get("scheduled_after"))
        if sched_after is not None and sched_after > now_utc:
            continue

        source_count = int(task.get("nb_source_count") or 0)
        if source_count == 0 and task.get("topic_id"):
            source_count = topic_max_sources.get(int(task["topic_id"]), 0)

        studio = task["task_type"] in STUDIO_TASKS
        unavailable = busy_ids | at_limit if studio else busy_ids
        acct, decision, est_cost, wake_iso = select_account_for_task(
            task, accounts, settings, unavailable, source_count=source_count, now=now_utc
        )

        if decision in ("run", "deferred_later") and acct is not None:
            # 多实例共用台账时，只有仍在队列中的这一行能被领取一次。
            async with get_db(db_path) as conn:
                result = await conn.execute(
                    f"""
                    UPDATE tasks SET status='running', assigned_account_id=?, est_cost_pct=?,
                           before_remaining_pct=?, started_at=datetime('now','localtime'), error_msg=NULL
                     WHERE id=? AND status IN ('pending','waiting_quota')
                       AND NOT EXISTS (SELECT 1 FROM tasks WHERE status='running' AND assigned_account_id=?)
                       AND (?=0 OR (SELECT count(*) FROM tasks WHERE assigned_account_id=?
                                     AND status='deferred_later' AND task_type IN ({slots_sql})) < ?)
                    """,
                    (acct["id"], est_cost, acct.get("five_hour_remaining_pct"), task["id"], acct["id"],
                     int(studio), acct["id"], *studio_types, slot_limit),
                )
                await conn.commit()
                if result.rowcount != 1:
                    continue
            busy_ids.add(acct["id"])
            later_flag = decision == "deferred_later"
            coro = _execute_single_task(
                task,
                acct,
                later=later_flag,
                est_cost=est_cost,
                db_path=db_path,
                mark_running=False,
            )
            if wait:
                sync_coros.append(coro)
            else:
                bg = asyncio.create_task(coro)
                _BG_SCHEDULER_TASKS.add(bg)
                bg.add_done_callback(_BG_SCHEDULER_TASKS.discard)
            dispatched += 1
        elif decision == "waiting_quota":
            wait_hint = f"等待 5h 额度恢复 (预计 {wake_iso[11:16]} UTC 后自动重试)" if wake_iso else "等待 5h 额度恢复"
            await execute(
                """
                UPDATE tasks
                   SET status = 'waiting_quota',
                       scheduled_after = ?,
                       est_cost_pct = ?,
                       result_text = ?
                 WHERE id = ? AND status IN ('pending','waiting_quota')
                """,
                (wake_iso, est_cost, wait_hint, task["id"]),
                db_path=db_path,
            )
        elif decision == "no_eligible_account":
            # Diagnose why no account matched so the user never sees a silent blank row.
            pref_id = task.get("preferred_account_id")
            pref_acct = next((a for a in accounts if a.get("id") == pref_id), None) if pref_id else None
            if pref_acct is not None and pref_acct.get("nlm_auth_status") != "ok":
                block_msg = f"阻塞：所属账号 {pref_acct.get('alias')} Ch2 会话已过期，请在账号与同步中重新授权"
            elif studio and pref_id in at_limit:
                block_msg = f"排队中：已达到单号 {slot_limit} 项上限，云端任务完成后继续"
            elif pref_acct is not None and pref_acct.get("id") in busy_ids:
                block_msg = f"排队中：所属账号 {pref_acct.get('alias')} 正在执行其他任务或冷却中"
            else:
                block_msg = "阻塞：暂无在线且满足条件的 Ch2 账号（请先续期登录）"
            await execute(
                "UPDATE tasks SET est_cost_pct = ?, result_text = ? WHERE id = ? AND status IN ('pending','waiting_quota')",
                (est_cost, block_msg, task["id"]),
                db_path=db_path,
            )
    return dispatched, sync_coros


async def scheduler_loop(stop_event: asyncio.Event, *, db_path: Path | None = None) -> None:
    """Continuous scheduler background loop."""
    while not stop_event.is_set():
        try:
            await run_scheduler_tick(db_path=db_path)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Scheduler tick failed: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            continue
