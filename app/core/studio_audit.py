"""协作审计只导出必要业务字段。同步过程不创建、重试或改派云端任务。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import weakref
from pathlib import Path

from ..adapters import nlm_py_adapter as sdk
from ..db import fetch_all, get_db
from .studio_rules import STUDIO_TASKS

logger = logging.getLogger(__name__)
_locks: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


async def entries(notebook_id: int | None = None, limit: int | None = 100) -> list[dict]:
    params = []
    query = """
        SELECT t.id,t.batch_id,t.notebook_id,t.task_type,t.status,t.created_at,t.started_at,t.finished_at,
               t.preferred_account_id,t.assigned_account_id,t.borrowed_from_owner_id,t.remote_task_id,
               t.est_cost_pct,t.before_remaining_pct,t.after_remaining_pct,t.actual_delta_5h_pct,
               t.result_text, t.error_msg, b.policy,b.editor_check,b.source_count,b.owner_id,b.executor_id,
               owner.alias AS owner_alias,runner.alias AS executor_alias,nb.title AS notebook_title,
               ar.title AS artifact_title
          FROM studio_batches b JOIN tasks t ON t.batch_id=b.batch_id
          LEFT JOIN accounts owner ON owner.id=b.owner_id
          LEFT JOIN accounts runner ON runner.id=b.executor_id
          LEFT JOIN notebooks nb ON nb.id=b.notebook_id
          LEFT JOIN artifacts ar ON ar.task_id=t.id"""
    if notebook_id is not None:
        query += " WHERE b.notebook_id=?"
        params.append(notebook_id)
    query += " ORDER BY t.id DESC"
    if limit is not None:
        query += " LIMIT ?"
        params.append(limit)
    return await fetch_all(query, tuple(params))


async def _save_result(task: dict, artifact: dict, db_path: Path | None) -> None:
    successful = artifact["status"] == "completed"
    async with get_db(db_path) as conn:
        cursor = await conn.execute(
            """UPDATE tasks SET status=?,finished_at=datetime('now','localtime'),
                   result_text=?,error_msg=? WHERE id=? AND status='deferred_later' AND remote_task_id=?""",
            ("done" if successful else "failed", "已在原笔记本确认云端产物" if successful else None,
             None if successful else "云端生成失败，请核对原笔记本", task["id"], artifact["id"]),
        )
        if successful and cursor.rowcount == 1:
            await conn.execute(
                """INSERT INTO artifacts(topic_id,task_id,account_id,notebook_id,remote_artifact_id,kind,title)
                   VALUES(?,?,?,?,?,?,?)""",
                (task["topic_id"], task["id"], task["assigned_account_id"], task["notebook_id"],
                 artifact["id"], task["task_type"], artifact["title"]),
            )
        await conn.commit()


async def reconcile(*, db_path: Path | None = None) -> dict:
    lock = _locks.setdefault(asyncio.get_running_loop(), asyncio.Lock())
    if lock.locked():
        return {"busy": True, "updated": 0, "errors": 0}
    async with lock:
        types = tuple(sorted(STUDIO_TASKS))
        placeholders = ",".join("?" for _ in types)
        rows = await fetch_all(
            f"""SELECT t.*,a.nlm_profile,n.remote_notebook_id FROM tasks t
               JOIN accounts a ON a.id=t.assigned_account_id
               JOIN notebooks n ON n.id=t.notebook_id
               WHERE t.status='deferred_later' AND t.remote_task_id IS NOT NULL
                 AND t.task_type IN ({placeholders})
                 AND a.enabled=1 AND a.nlm_auth_status='ok' ORDER BY t.id""", types, db_path=db_path,
        )
        groups: dict[tuple, list[dict]] = {}
        for row in rows:
            groups.setdefault((row["nlm_profile"], row["remote_notebook_id"]), []).append(row)
        updated = errors = 0
        for (profile, remote), tasks in groups.items():
            try:
                items = await sdk.list_cloud_artifacts(profile, remote)
                by_id = {item["id"]: item for item in items}
                for task in tasks:
                    artifact = by_id.get(task["remote_task_id"])
                    if artifact and artifact.get("status") in ("failed", "completed"):
                        await _save_result(task, artifact, db_path)
                        updated += 1
                # 多个账号指向同一本，更新关联行但保留各自行的来源、笔记与历史。
                async with get_db(db_path) as conn:
                    await conn.execute(
                        """UPDATE notebooks SET remote_artifacts_json=?, artifact_count=?,studio_stats_json=?,
                               studio_synced_at=datetime('now','localtime')
                           WHERE remote_notebook_id=?""",
                        (json.dumps(items, ensure_ascii=False, default=str), len(items),
                         json.dumps(sdk.compute_studio_breakdown(items), ensure_ascii=False), remote),
                    )
                    await conn.commit()
            except Exception as exc:
                errors += 1
                logger.warning("协作产物同步暂时失败 (%s)，保留云端编号", type(exc).__name__)
        if db_path is None:
            await publish()
        return {"busy": False, "updated": updated, "errors": errors}


async def monitor(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await reconcile()
        except Exception as exc:
            logger.warning("下轮继续同步协作产物 (%s)", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=45)
        except TimeoutError:
            continue


def _markdown(rows: list[dict]) -> str:
    def label(value) -> str:
        text = " ".join(str(value or "—").split())
        return re.sub(r"([\\|\[\]<>*_~\x60])", r"\\\1", text)

    def pct(n):
        return f"{n:.2f}%" if isinstance(n, (int, float)) else "—"

    status = {"pending": "排队", "waiting_quota": "等待余量", "running": "提交中",
              "deferred_later": "云端生成", "done": "已完成", "failed": "未完成", "canceled": "已取消"}
    lines = [
        "<!-- NotebookLM-Fleet Studio v1 -->",
        "# Studio 协作记录", "",
        "由本机 SQLite 台账生成。每行对应一项任务，请将个人备注另存。", "",
        "余量差值可能受其他任务和配额回补影响。原生观察只记新增产物，不推断作者或单项消耗。", "",
        "| 时间 | 批次 | 笔记本 | 持有人 | 协作账号 | 类型 | 状态 | 生成前 | 生成后 | 减少（百分点） |",
        "| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | ---: |",
    ]
    for row in rows:
        observed = row["policy"] == "native_observation"
        delta = row["actual_delta_5h_pct"]
        lines.append("| " + " | ".join([
            label(row["created_at"]), label(row["batch_id"]), label(row["notebook_title"]),
            label(row["owner_alias"]), label(row["executor_alias"]) + ("（观察）" if observed else ""),
            label(row["task_type"]), status.get(row["status"], "待核对"),
            pct(row["before_remaining_pct"]), pct(row["after_remaining_pct"]),
            "—" if observed or delta is None else f"{delta:.2f}",
        ]) + " |")
    return "\n".join(lines) + "\n"


def _write_audit(rows: list[dict]) -> None:
    from .maintenance import allocate, directory

    target = directory("audit") / "nlm_studio_automation_log.md"
    if target.is_symlink() or target.resolve() != target:
        raise ValueError("审计目录不可用")
    data = _markdown(rows)
    if target.exists():
        previous = target.read_text(encoding="utf-8")
        if previous == data:
            return
        if not previous.startswith("<!-- NotebookLM-Fleet Studio v1 -->"):
            raise ValueError("保留已有非 Fleet 审计文件")
    temp = allocate("audit", "studio", ".part")
    try:
        with temp.open("x", encoding="utf-8", newline="\n") as writer:
            writer.write(data)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


async def publish() -> None:
    """独立本机 Markdown 镜像。文件不可用时 SQLite 审计记录仍然有效。"""
    try:
        rows = await entries(limit=None)
        if rows:
            await asyncio.to_thread(_write_audit, rows)
    except (OSError, ValueError, sqlite3.Error) as exc:
        logger.warning("稍后再生成本机审计文件 (%s)", type(exc).__name__)
