"""Async SQLite data access layer for NotebookLM-Fleet."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite

from .config import Settings, get_chrome_profile_dir, get_db_path, get_settings
from .core.win_runtime import get_resource_path

SCHEMA_PATH = get_resource_path("app/schema.sql")

# 共享笔记本会有多个账号入口。跨账号统计只取同一远端编号最近一次完整快照。
STUDIO_ROLLUP_SQL = """
    SELECT studio_stats_json, artifact_count, studio_synced_at FROM (
        SELECT studio_stats_json, artifact_count, studio_synced_at,
               ROW_NUMBER() OVER (
                   PARTITION BY COALESCE(NULLIF(remote_notebook_id, ''), 'local:' || id)
                   ORDER BY (studio_synced_at IS NOT NULL) DESC, datetime(studio_synced_at) DESC,
                            datetime(synced_at) DESC, is_master DESC, id DESC
               ) AS position
        FROM notebooks
    ) WHERE position=1
"""

TIER_LIMITS: dict[str, tuple[int, int]] = {
    "free": (100, 50),
    "plus": (200, 100),
    "pro": (500, 300),
    "ultra": (500, 600),
}


def default_settings_map(settings: Settings | None = None) -> dict[str, str]:
    """Default configuration keys stored in app_settings."""
    cfg = settings or get_settings()
    return {
        "workspace_root": cfg.workspace_root,
        "drive_hub_root": cfg.drive_hub_root,
        "drive_library_root": cfg.drive_library_root,
        "tier_policy": "conserve_ultra",
        "safety_buffer_pct": str(int(cfg.safety_buffer_pct)),
        "poll_interval_min": str(cfg.poll_interval_min),
        "task_delay_min_sec": "8",
        "task_delay_max_sec": "18",
        "coupling_mode": "shared_with_drive_fallback",
        "official_api_project_id": cfg.official_api_project_id,
        "official_oauth_client_id": cfg.official_oauth_client_id,
        "official_api_enabled": "false",
        "official_proxy_url": "",
        "official_mcp_last_probe_json": "",
        "default_language": "zh_Hans",
        "baidupan_default_gdrive_subdir": "百度网盘同步",
        "baidupan_default_upload_dir": "/NotebookLM_同步",
        "baidupan_direct_connect": "true",
        "colab_default_workers": "4",
        "colab_default_parallel_ranges": "4",
        "colab_daily_limit_gb": "700",
        "colab_secret_configured": "false",
        "openlist_base_url": "",
        "openlist_token": "",
        "openlist_baidu_mount": "/baidu",
        "openlist_gdrive_mount": "/gdrive",
        "supabase_enabled": "false",
        "supabase_url": "",
        "last_backup_at": "",
        "proactive_refresh_hours": "4",
        "cookie_heartbeat_token": "",
        "window_close_action": "tray",
        "theme_mode": "system",
        "font_scale": "100",
        "max_studio_slots": "6",
        "tray_notifications": "true",
        "borrow_strategy": "imminent_reset",
        "borrow_safety_buffer_pct": str(int(cfg.safety_buffer_pct)),
        "borrow_auto_grant": "true",
        "cinematic_chinese": "true",
        "browser_auto_register": "true",
        "browser_sync_minutes": "15",
        "browser_max_slots": "16",
        "network_mode": "system",
        "network_proxy_url": "",
    }


@asynccontextmanager
async def get_db(db_path: Path | None = None) -> AsyncIterator[aiosqlite.Connection]:
    """Open an async SQLite connection with row dicts and foreign keys enabled."""
    target = db_path or get_db_path()
    conn = await aiosqlite.connect(str(target), timeout=30.0)
    conn.row_factory = aiosqlite.Row
    try:
        await conn.execute("PRAGMA foreign_keys = ON;")
        await conn.execute("PRAGMA busy_timeout = 30000;")
        await conn.execute("PRAGMA synchronous = NORMAL;")
        await conn.execute("PRAGMA temp_store = MEMORY;")
        yield conn
    finally:
        await conn.close()


async def init_db(db_path: Path | None = None, settings: Settings | None = None) -> Path:
    """Create tables if missing, seed default settings and the primary Drive Hub Ultra account."""
    cfg = settings or get_settings()
    target = db_path or get_db_path(cfg)
    target.parent.mkdir(parents=True, exist_ok=True)
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")

    async with get_db(target) as conn:
        await conn.executescript(schema_sql)

        # Serialize column introspection with ALTER, including concurrent starts.
        await conn.execute("BEGIN IMMEDIATE")
        async with conn.execute("PRAGMA table_info(accounts)") as cursor:
            account_columns = {row["name"] for row in await cursor.fetchall()}
        for name, declaration in (
            ("source_browser", "TEXT NOT NULL DEFAULT 'manual'"),
            ("preferred_browser", "TEXT"),
            ("authuser_slot", "INTEGER"),
            ("last_cookie_sync_at", "TEXT"),
            ("last_discovered_at", "TEXT"),
            ("tier_verified_at", "TEXT"),
        ):
            if name not in account_columns:
                await conn.execute(f"ALTER TABLE accounts ADD COLUMN {name} {declaration}")

        async with conn.execute("PRAGMA table_info(tasks)") as cursor:
            task_columns = {row["name"] for row in await cursor.fetchall()}
        for name, declaration in (
            ("borrowed_from_owner_id", "INTEGER REFERENCES accounts(id) ON DELETE SET NULL"),
            ("before_remaining_pct", "REAL"),
            ("after_remaining_pct", "REAL"),
        ):
            if name not in task_columns:
                await conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {declaration}")

        # Idempotent schema migration for existing SQLite databases created prior to v0.2.0.
        col_cur = await conn.execute("PRAGMA table_info(notebooks)")
        existing_cols = {row["name"] for row in await col_cur.fetchall()}
        migrations = {
            "role": "ALTER TABLE notebooks ADD COLUMN role TEXT NOT NULL DEFAULT 'owner'",
            "studio_stats_json": "ALTER TABLE notebooks ADD COLUMN studio_stats_json TEXT NOT NULL DEFAULT '{}'",
            "remote_artifacts_json": "ALTER TABLE notebooks ADD COLUMN remote_artifacts_json TEXT NOT NULL DEFAULT '[]'",
            "remote_sources_json": "ALTER TABLE notebooks ADD COLUMN remote_sources_json TEXT NOT NULL DEFAULT '[]'",
            "is_public": "ALTER TABLE notebooks ADD COLUMN is_public INTEGER",
            "sharing_synced_at": "ALTER TABLE notebooks ADD COLUMN sharing_synced_at TEXT",
            "studio_synced_at": "ALTER TABLE notebooks ADD COLUMN studio_synced_at TEXT",
        }
        for col_name, ddl in migrations.items():
            if col_name not in existing_cols:
                await conn.execute(ddl)

        for key, val in default_settings_map(cfg).items():
            await conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
                (key, val),
            )
        # Upgrade legacy hyphenated BCP-47 language code to Google's wire format (zh_Hans).
        await conn.execute(
            "UPDATE app_settings SET value = 'zh_Hans' WHERE key = 'default_language' AND value = 'zh-Hans'"
        )

        # Seed a starter Ultra hub account only on an empty ledger (never hardcode personal emails).
        cur = await conn.execute("SELECT COUNT(*) AS cnt FROM accounts")
        cnt_row = await cur.fetchone()
        if cfg.default_master_email.strip() and int((cnt_row or {"cnt": 0})["cnt"]) == 0:
            chrome_dir = str(get_chrome_profile_dir("ultra-1"))
            await conn.execute(
                """
                INSERT INTO accounts (
                    alias, email, tier, nlm_profile, chrome_profile_dir, cdp_port,
                    is_hub_master, drive_shared_ready, notebook_limit, source_limit,
                    enabled, note
                ) VALUES (?, ?, 'ultra', ?, ?, ?, 1, 1, 500, 600, 1, ?)
                """,
                (
                    "ultra-1",
                    cfg.default_master_email,
                    "ultra-1",
                    chrome_dir,
                    9222,
                    "由 DEFAULT_MASTER_EMAIL 指定的主盘账号",
                ),
            )
        await conn.commit()
    return target


def _row_to_dict(row: aiosqlite.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


async def fetch_all(
    sql: str, params: tuple[Any, ...] = (), *, db_path: Path | None = None
) -> list[dict[str, Any]]:
    async with get_db(db_path) as conn:
        cur = await conn.execute(sql, params)
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def fetch_one(
    sql: str, params: tuple[Any, ...] = (), *, db_path: Path | None = None
) -> dict[str, Any] | None:
    async with get_db(db_path) as conn:
        cur = await conn.execute(sql, params)
        row = await cur.fetchone()
        return _row_to_dict(row)


async def execute(
    sql: str, params: tuple[Any, ...] = (), *, db_path: Path | None = None
) -> int:
    async with get_db(db_path) as conn:
        cur = await conn.execute(sql, params)
        await conn.commit()
        return int(cur.lastrowid or 0)


_LARGE_SETTING_KEYS: tuple[str, ...] = ("official_mcp_last_probe_json",)


async def get_settings_map(
    *,
    db_path: Path | None = None,
    include_large_blobs: bool = False,
) -> dict[str, str]:
    if include_large_blobs:
        rows = await fetch_all("SELECT key, value FROM app_settings", db_path=db_path)
    else:
        placeholders = ",".join("?" for _ in _LARGE_SETTING_KEYS)
        rows = await fetch_all(
            f"SELECT key, value FROM app_settings WHERE key NOT IN ({placeholders})",
            _LARGE_SETTING_KEYS,
            db_path=db_path,
        )
    merged = default_settings_map()
    for row in rows:
        merged[row["key"]] = row["value"]
    return merged


async def set_settings_map(updates: dict[str, Any], *, db_path: Path | None = None) -> dict[str, str]:
    async with get_db(db_path) as conn:
        for k, v in updates.items():
            await conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, datetime('now', 'localtime'))
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = datetime('now', 'localtime')
                """,
                (str(k), str(v)),
            )
        await conn.commit()
    return await get_settings_map(db_path=db_path)


async def get_accounts_with_latest_quota(*, db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return every account joined with its most recent quota snapshot."""
    sql = """
    SELECT
        a.*,
        q.id AS quota_id,
        q.status AS quota_status,
        q.five_hour_used_pct,
        q.five_hour_remaining_pct,
        q.five_hour_resets_at,
        q.weekly_used_pct,
        q.weekly_remaining_pct,
        q.weekly_resets_at,
        q.is_exhausted,
        q.active_window,
        q.actions_json,
        q.error_msg AS quota_error_msg,
        q.captured_at AS quota_captured_at
    FROM accounts a
    LEFT JOIN quota_snapshots q
        ON q.id = (
            SELECT q2.id
            FROM quota_snapshots q2
            WHERE q2.account_id = a.id
            ORDER BY q2.id DESC
            LIMIT 1
        )
    ORDER BY a.is_hub_master DESC, a.id ASC
    """
    rows = await fetch_all(sql, db_path=db_path)
    for row in rows:
        raw_actions = row.get("actions_json") or "[]"
        try:
            row["actions"] = json.loads(raw_actions)
        except json.JSONDecodeError:
            row["actions"] = []
    return rows


async def get_account_by_id_or_alias(
    identifier: int | str, *, db_path: Path | None = None
) -> dict[str, Any] | None:
    if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
        return await fetch_one("SELECT * FROM accounts WHERE id = ?", (int(identifier),), db_path=db_path)
    return await fetch_one(
        "SELECT * FROM accounts WHERE alias = ? OR email = ? OR nlm_profile = ?",
        (str(identifier), str(identifier), str(identifier)),
        db_path=db_path,
    )


async def next_cdp_port(*, db_path: Path | None = None) -> int:
    row = await fetch_one("SELECT COALESCE(MAX(cdp_port), 9221) AS max_port FROM accounts", db_path=db_path)
    return max(9222, int((row or {}).get("max_port") or 9221) + 1)


async def prune_old_quota_snapshots(
    keep_per_account: int = 200, *, db_path: Path | None = None
) -> int:
    """Retain only the newest `keep_per_account` quota snapshots per account."""
    keep_n = max(1, int(keep_per_account))
    async with get_db(db_path) as conn:
        cur = await conn.execute(
            """
            DELETE FROM quota_snapshots
             WHERE id IN (
                SELECT id FROM (
                    SELECT id,
                           ROW_NUMBER() OVER (
                               PARTITION BY account_id
                               ORDER BY id DESC
                           ) AS rn
                      FROM quota_snapshots
                )
                 WHERE rn > ?
             )
            """,
            (keep_n,),
        )
        await conn.commit()
        return max(0, int(cur.rowcount or 0))
