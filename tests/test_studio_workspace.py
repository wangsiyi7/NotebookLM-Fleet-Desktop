"""桌面工作区、账号隔离、跨账号统计和调度约束的回归核对。"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.api import inventory
from app.core import quota_poller, scheduler, studio_audit, studio_window
from app.db import execute, fetch_one, set_settings_map
from app.main import app


@pytest.fixture()
def desktop(tmp_path, monkeypatch):
    for key, value in {
        "FLEET_DATA_DIR": tmp_path,
        "FLEET_DB_PATH": tmp_path / "fleet.db",
        "FLEET_DISABLE_WORKERS": "1",
        "DRIVE_HUB_ROOT": tmp_path / "hub",
        "DRIVE_LIBRARY_ROOT": tmp_path / "lib",
        "WORKSPACE_ROOT": tmp_path,
        "DEFAULT_MASTER_EMAIL": "",
        "NOTEBOOKLM_HOME": tmp_path / "profiles",
    }.items():
        monkeypatch.setenv(key, str(value))
    with TestClient(app) as client:
        yield client


async def _book(label: str, role: str = "owner", tier: str = "ultra"):
    aid = await execute(
        """INSERT INTO accounts(alias,email,tier,nlm_profile,chrome_profile_dir,nlm_auth_status)
           VALUES(?,?,?,?,?,'ok')""",
        (label, label + "@example.org", tier, label, label),
    )
    stats = json.dumps({"total": 1, "by_kind": [{"kind": "slide_deck", "count": 1}]})
    nid = await execute(
        """INSERT INTO notebooks(account_id,remote_notebook_id,title,role,is_master,
                 artifact_count,studio_stats_json,studio_synced_at) VALUES (?,'one','水循环',?,?,1,?,datetime('now'))""",
        (aid, role, int(role == "owner"), stats),
    )
    return aid, nid


def test_workspace_permissions_and_isolated_profiles(desktop, tmp_path):
    site = studio_window.studio_url("base-1", "a+test@example.org")
    assert studio_window.allowed_url(site)
    assert "authuser=a%2Btest%40example.org" in site
    assert studio_window.allowed_url("https://accounts.google.com/ServiceLogin")
    assert studio_window.allowed_url("https://notebooklm.google.com:443/")
    for value in ("http://notebook.google.com", "https://accounts.google.com.fake.example/",
                  "https://notebook.google.com@fake.test/", "https://x@accounts.google.com/",
                  "https://accounts.google.com:8888/", "https://[", "javascript:alert(1)",
                  "https://notebook.google.com\\@fake.test/", "file:///D:/", "//notebook.google.com/"):
        assert not studio_window.allowed_url(value)
    for name in ("..", "../x", "dir/test", "dir\\test", ".", ""):
        with pytest.raises(ValueError):
            studio_window.profile_dir(name)
        if "/" in name or not name:
            with pytest.raises(ValueError):
                studio_window.studio_url(name, "a@example.org")
    one = studio_window.profile_dir("primary")
    two = studio_window.profile_dir("secondary")
    assert one != two and one.is_dir() and two.is_dir()
    assert one == tmp_path.resolve() / "webview_profiles" / "primary"
    assert studio_window.profile_dir("primary") == one
    assert studio_window.profile_dir("Primary") != one
    assert studio_window.profile_dir("primary", embedded=False) != one
    # 缺少桌面宿主时应在任何云端读写之前拒绝。
    assert desktop.post("/api/notebooks/1/open-studio-session", json={"account_id": 1}).status_code == 409
    assert desktop.get("/api/studio-sessions/closed").status_code == 404
    assert desktop.post("/api/notebooks/1/open-studio-session",
                        json={"account_id": 1, "url": "https://untrusted.example/"}).status_code == 422


def test_shared_book_rollup_keeps_both_account_entries(desktop):
    asyncio.run(_book("primary"))
    asyncio.run(_book("secondary", "editor"))
    data = desktop.get("/api/notebooks", params={"q": "水循环"}).json()
    assert data["total"] == 2
    assert {row["role"] for row in data["notebooks"]} == {"owner", "editor"}
    stats = data["global_studio_summary"]
    assert stats["total_notebooks"] == stats["scanned_notebooks"] == stats["total_artifacts"] == 1
    kpis = desktop.get("/api/dashboard").json()["kpis"]
    assert kpis["notebooks_count"] == kpis["remote_artifacts_total"] == 1


def test_ultra_gate_direct_and_batch_and_language_preference(desktop, monkeypatch):
    async def queued_only():
        return 0

    monkeypatch.setattr(inventory, "run_scheduler_tick", queued_only)
    aid, nid = asyncio.run(_book("primary", tier="free"))
    direct = f"/api/notebooks/{nid}/generate"
    batch = "/api/notebooks/generate-batch"
    payload = {"actions": ["cinematic_video"], "instructions": "只讲蒸发"}
    assert desktop.post(direct, json=payload).status_code == 422
    assert desktop.post(batch, json={**payload, "notebook_ids": [nid]}).status_code == 422
    assert not desktop.get("/api/tasks").json()["tasks"]
    asyncio.run(execute("UPDATE accounts SET tier='ultra' WHERE id=?", (aid,)))
    assert desktop.put("/api/settings", json={"updates": {
        "cinematic_chinese": False, "default_language": "zh_Hans", "poll_interval_min": 3,
    }}).is_success
    assert app.state.poll_reconfigure.is_set()
    assert desktop.post(direct, json=payload).is_success
    task = desktop.get("/api/tasks").json()["tasks"][0]
    data = json.loads(task["payload_json"])
    assert data["instructions"] == "只讲蒸发" and data["language"] == "en"
    assert desktop.put("/api/settings", json={"updates": {"cinematic_chinese": True}}).is_success
    assert desktop.post(batch, json={**payload, "notebook_ids": [nid]}).is_success
    tasks = desktop.get("/api/tasks").json()["tasks"]
    assert len(tasks) == 2
    data = json.loads(max(tasks, key=lambda t: t["id"])["payload_json"])
    assert data["instructions"].splitlines() == ["请全程使用简体中文旁白与字幕。", "只讲蒸发"]
    assert data["language"] == "en"



def test_inflight_limit_and_normal_queue_cloud_reconciliation(desktop, monkeypatch):
    async def only_completed(profile, remote):
        assert profile == "primary" and remote == "one"
        return [{"id": "remote-1", "status": "completed", "kind": "slide_deck", "title": "水循环"}]

    async def check():
        aid, nid = await _book("primary")
        await set_settings_map({"max_studio_slots": "1"})
        done_id = await execute(
            """INSERT INTO tasks(batch_id,task_type,assigned_account_id,notebook_id,status,remote_task_id)
               VALUES('NB-previous','slide_deck',?,?,'deferred_later','remote-1')""", (aid, nid),
        )
        pending = await execute(
            """INSERT INTO tasks(batch_id,task_type,preferred_account_id,notebook_id,status,payload_json)
               VALUES('NB-waiting','slide_deck',?,?,'pending','{"strict_account":true}')""", (aid, nid),
        )
        count, jobs = await scheduler._run_scheduler_tick_locked(wait=True)
        assert (count, jobs) == (0, [])
        row = await fetch_one("SELECT * FROM tasks WHERE id=?", (pending,))
        assert row["status"] == "pending" and "上限" in row["result_text"]
        result = await studio_audit.reconcile()
        assert result["updated"] == 1 and not result["errors"]
        assert (await fetch_one("SELECT status FROM tasks WHERE id=?", (done_id,)))["status"] == "done"
        assert (await studio_audit.reconcile())["updated"] == 0
        count, jobs = await scheduler._run_scheduler_tick_locked(wait=True)
        for job in jobs:
            job.close()
        assert count == 1

    monkeypatch.setattr(studio_audit.sdk, "list_cloud_artifacts", only_completed)
    asyncio.run(check())


def test_poll_change_recalculates_without_extra_poll(monkeypatch):
    async def check():
        stop = asyncio.Event()
        changed = asyncio.Event()
        read = asyncio.Event()
        counts = {"reads": 0, "polls": 0}

        async def interval(**kwargs):
            counts["reads"] += 1
            read.set()
            return {"poll_interval_min": "6"}

        async def poll(**kwargs):
            counts["polls"] += 1

        monkeypatch.setattr(quota_poller, "get_settings_map", interval)
        monkeypatch.setattr(quota_poller, "poll_all_accounts", poll)
        task = asyncio.create_task(quota_poller.quota_poller_loop(stop, reconfigure=changed))
        await asyncio.wait_for(read.wait(), 2)
        read.clear()
        changed.set()
        await asyncio.wait_for(read.wait(), 2)
        stop.set()
        await asyncio.wait_for(task, 2)
        assert counts == {"reads": 2, "polls": 1}

    asyncio.run(check())


def test_audit_derived_markdown_keeps_personal_notes_and_paths(desktop, tmp_path):
    aid, nid = asyncio.run(_book("holder"))
    asyncio.run(execute(
        """INSERT INTO studio_batches(batch_id,request_id,request_hash,notebook_id,owner_id,
            executor_id,policy,editor_check,source_count) VALUES('ST-1','unique','hash',?,?,?,'balanced','owner',1)""",
        (nid, aid, aid),
    ))
    asyncio.run(execute(
        """INSERT INTO tasks(batch_id,task_type,preferred_account_id,notebook_id,status,actual_delta_5h_pct,
                     payload_json,error_msg) VALUES('ST-1','slide_deck',?,?,'done',2.33,?,?)""",
        (aid, nid, '{"instructions":"仅用于测试的赠言"}', '敏感原文'),
    ))
    result = desktop.post("/api/studio-audit/export")
    assert result.is_success and result.json()["count"] == 1
    path = tmp_path / "audit" / "nlm_studio_automation_log.md"
    content = path.read_text(encoding="utf-8")
    assert "2.33" in content and "水循环" in content
    for value in ("仅用于测试的赠言", "敏感原文", "holder@example.org"):
        assert value not in content
    path.write_text("手写日志", encoding="utf-8")
    assert desktop.post("/api/studio-audit/refresh").is_success
    assert path.read_text(encoding="utf-8") == "手写日志"
    assert desktop.get("/api/studio-audit").json()["items"][0]["batch_id"] == "ST-1"


def test_cloud_submission_cannot_be_canceled_locally(desktop):
    aid, nid = asyncio.run(_book("primary"))
    ident = asyncio.run(execute(
        """INSERT INTO tasks(batch_id,task_type,preferred_account_id,assigned_account_id,notebook_id,
                      remote_task_id,status) VALUES('NB-1','slide_deck',?,?,?,'rid','deferred_later')""",
        (aid, aid, nid),
    ))
    assert desktop.post(f"/api/tasks/{ident}/cancel").status_code == 409
    assert (asyncio.run(fetch_one("SELECT status FROM tasks WHERE id=?", (ident,))))["status"] == "deferred_later"


def test_scheduler_cooldown_resolves_default_database_and_isolates_account_ids(desktop, tmp_path, monkeypatch):
    import time

    async def check():
        aid, nid = await _book("primary")
        await execute(
            """INSERT INTO tasks(batch_id,task_type,preferred_account_id,notebook_id,status,payload_json)
               VALUES('NB-cooldown','slide_deck',?,?,'pending','{"strict_account":true}')""", (aid, nid),
        )
        ledger = tmp_path / "fleet.db"
        other = tmp_path / "separate.db"
        until = time.monotonic() + 300
        cooldowns = {(scheduler._cooldown_database(None), aid): until}
        monkeypatch.setattr(scheduler, "_ACCOUNT_COOLDOWN_UNTIL", cooldowns)
        # The default and explicit paths address the same database.
        assert await scheduler._run_scheduler_tick_locked(db_path=ledger, wait=True) == (0, [])
        assert "冷却中" in (await fetch_one("SELECT result_text FROM tasks WHERE batch_id='NB-cooldown'"))["result_text"]
        cooldowns.clear()
        with monkeypatch.context() as monkey:
            monkey.setenv("FLEET_DB_PATH", str(other))
            cooldowns[(scheduler._cooldown_database(None), aid)] = until
        # The same numeric account ID on a different ledger cannot block this task.
        count, jobs = await scheduler._run_scheduler_tick_locked(wait=True)
        for job in jobs:
            job.close()
        assert count == 1

    asyncio.run(check())
