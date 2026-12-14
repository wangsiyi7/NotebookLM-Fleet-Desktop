"""协作权限、执行账号、跨号任务防重与云端审计回归。仅替换隔离测试中的上游调用。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.adapters import nlm_py_adapter as sdk
from app.api import inventory
from app.core import scheduler
from app.core.studio_rules import candidate, generation_options
from app.db import execute, fetch_all, fetch_one, init_db
from app.main import app


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    db = tmp_path / "fleet.db"
    for k, v in {"FLEET_DATA_DIR": tmp_path, "FLEET_DB_PATH": db, "DEFAULT_MASTER_EMAIL": "",
                 "FLEET_DISABLE_WORKERS": "1", "DRIVE_HUB_ROOT": tmp_path / "hub",
                 "DRIVE_LIBRARY_ROOT": tmp_path / "lib", "WORKSPACE_ROOT": tmp_path}.items():
        monkeypatch.setenv(k, str(v))
    asyncio.run(init_db())
    with sqlite3.connect(db) as conn:
        conn.executemany(
            """INSERT INTO accounts(id,alias,email,tier,nlm_profile,chrome_profile_dir,nlm_auth_status)
               VALUES(?,?,?,?,?,'','ok')""",
            [(i, f"a{i}", f"a{i}@example.org", "free" if i == 3 else "ultra", f"p{i}") for i in range(1, 5)],
        )
        conn.execute("INSERT INTO notebooks(account_id,remote_notebook_id,title,is_master) VALUES(1,'n','资料',1)")
    calls = []
    state = {"members": [{"email": "a1@example.org", "role": "owner"}],
             "is_public": False, "share_url": None, "can_publish": True}
    counters = {2: 64.0, 3: 80.0, 4: 99.0, 1: 100.0}
    resets = {i: (datetime.now(timezone.utc) + timedelta(minutes=m)).isoformat()
              for i, m in enumerate([8, 12, 120, 190], 1)}

    async def status(profile, notebook):
        assert profile == "p1" and notebook == "n"
        return {**state, "members": list(state["members"])}

    async def sources(profile, notebook):
        calls.append(("sources", profile))
        return [{"id": "s1", "title": "来源一", "status": "2"}, {"id": "s2", "title": "来源二"}]

    async def quota(profile):
        i = int(profile[1:])
        return {"auth_status": "ok", "status": "ready", "email": f"a{i}@example.org",
                "five_hour_remaining_pct": counters[i], "five_hour_used_pct": 100 - counters[i],
                "weekly_remaining_pct": 80, "five_hour_resets_at": resets[i],
                "actions": [{"kind": "slides", "estimated_cost_percent": 2.33,
                             "has_sufficient_quota": True, "remaining_deferred_artifact_generations": 6}]}

    async def grant(profile, notebook, email, notify=True):
        calls.append(("grant", profile, email, notify))
        state["members"].append({"email": email, "role": "editor"})

    async def publish(profile, notebook):
        calls.append(("publish", profile))
        state.update(is_public=True, share_url="https://notebook.google.com/notebook/n")
        return state["share_url"]

    async def submit(profile, notebook, kind, folder, **kwargs):
        calls.append(("submit", profile, notebook, kind, kwargs.get("source_ids")))
        assert kwargs["submit_only"]
        counters[int(profile[1:])] -= 2.33
        await kwargs["on_started"]("artifact1", None)
        return {"remote_task_id": "artifact1", "status": "submitted_timeout"}

    async def result(profile, notebook):
        assert profile == "p2" and notebook == "n"
        return [{"id": "artifact1", "title": "成品", "kind": "slide_deck", "status": "completed"}]

    async def tick():
        return 0

    for key, func in [("sharing_status", status), ("list_sources", sources), ("poll_account_usage", quota),
                      ("share_editor", grant), ("publish_notebook", publish), ("generate_and_download", submit),
                      ("list_cloud_artifacts", result)]:
        monkeypatch.setattr(sdk, key, func)
    monkeypatch.setattr(sdk, "check_local_auth", lambda profile: {"exists": True, "status": "ok"})
    monkeypatch.setattr(inventory, "run_scheduler_tick", tick)
    monkeypatch.setattr(scheduler, "_ACCOUNT_COOLDOWN_UNTIL", {})
    yield calls, state, db


PATH = "/api/notebooks/1/"
BASE = {"actions": ["slide_deck"], "executor_account_id": 2, "request_id": "notebatch123"}


def test_owner_studio_full_chain_and_duplicate(ledger, monkeypatch):
    calls, state, db = ledger

    async def dispatch():
        return await scheduler.run_scheduler_tick(wait=True)

    monkeypatch.setattr(inventory, "run_scheduler_tick", dispatch)
    with TestClient(app) as c:
        first = c.post(PATH + "borrow-generate", json=BASE)
        assert first.status_code == 200, first.text
        assert first.json()["estimated_cost_pct"] == pytest.approx(2.33)
        duplicate = c.post(PATH + "borrow-generate", json=BASE).json()
        assert duplicate["replayed"] and duplicate["task_ids"] == first.json()["task_ids"]
        assert c.post(PATH + "borrow-generate", json={**BASE, "instructions": "不同"}).status_code == 409
        assert [r for r in calls if r[0] == "submit"] == [("submit", "p2", "n", "slide_deck", ["s1", "s2"])]
        assert [r for r in calls if r[0] == "grant"] == [("grant", "p1", "a2@example.org", False)]
        assert not state["is_public"]
        task = c.get("/api/studio-audit").json()["items"][0]
        assert task["notebook_id"] == task["borrowed_from_owner_id"] == 1
        assert task["assigned_account_id"] == task["preferred_account_id"] == 2
        assert task["actual_delta_5h_pct"] == pytest.approx(2.33)
        assert task["after_remaining_pct"] == pytest.approx(61.67)
        assert c.post("/api/tasks/1/cancel").status_code == 409
        assert c.post("/api/studio-audit/refresh").json()["updated"] == 1
        assert c.post("/api/studio-audit/refresh").json()["updated"] == 0
        export = c.get("/api/studio-audit/export").json()["items"]
        assert len(export) == 1 and export[0]["status"] == "done" and export[0]["artifact_title"] == "成品"
        assert "payload_json" not in export[0] and "error_msg" not in export[0]
        overview = c.get("/api/notebooks/2/collaboration").json()
        assert overview["owner"]["id"] == 1 and overview["editors"] == ["a2@example.org"]
        assert overview["source_count"] == 2 and overview["is_public"] is False


def test_grant_specific_readback_probe(ledger, monkeypatch):
    calls, state, db = ledger
    async def readback(*args, **kwargs):
        raise sdk.RPCError("Sharing readback did not confirm 1 requested grant(s)")
    monkeypatch.setattr(sdk, "share_editor", readback)
    with TestClient(app) as c:
        result = c.post(PATH + "share-grant", json={"target_account_ids": [2, 2]})
        assert result.status_code == 200, result.text
        assert result.json()["granted"] == [{"account_id": 2, "verification": "verified_by_sources"}]
        assert calls == [("sources", "p2")]
        with sqlite3.connect(db) as conn:
            assert conn.execute("SELECT role FROM notebooks ORDER BY id").fetchall() == [("owner",), ("editor",)]
            assert json.loads(conn.execute("SELECT shared_emails_json FROM notebooks WHERE id=1").fetchone()[0]) == [
                "a2@example.org"
            ]
        state["is_public"] = True
        assert c.post(PATH + "share-grant", json={"target_account_ids": [3]}).status_code == 409


@pytest.mark.parametrize("readback", [False, True])
def test_real_grant_failure_never_dispatches(ledger, monkeypatch, readback):
    calls, state, db = ledger
    async def failure(*args, **kwargs):
        raise sdk.RPCError("Sharing readback did not confirm a grant" if readback else "permission denied")
    async def unreadable(profile, notebook):
        calls.append(("sources", profile))
        if profile == "p2":
            raise sdk.RPCError("unavailable")
        return [{"id": "s1"}]
    monkeypatch.setattr(sdk, "share_editor", failure)
    monkeypatch.setattr(sdk, "list_sources", unreadable)
    with TestClient(app) as c:
        assert c.post(PATH + "borrow-generate", json=BASE).status_code == 502
        assert (("sources", "p2") in calls) == readback
        assert not asyncio.run(fetch_all("SELECT * FROM tasks"))
        assert len(asyncio.run(fetch_all("SELECT * FROM notebooks"))) == 1


def test_validate_before_issuing_permissions(ledger):
    calls, state, db = ledger
    with TestClient(app) as c:
        for updates, code in [
            ({"actions": ["cinematic_video"], "executor_account_id": 3}, 409),
            ({"auto_grant_editor": False}, 409), ({"actions": ["comic"]}, 422),
            ({"source_ids": ["not-here"]}, 409), ({"actions": ["audio", "audio"]}, 422),
            ({"source_ids": []}, 422), ({"executor_account_id": 404}, 404), ({"ensure_public": "false"}, 422),
        ]:
            result = c.post(PATH + "borrow-generate", json={**BASE, **updates})
            assert result.status_code == code, result.text
        assert not any(call[0] in {"grant", "publish"} for call in calls)
        assert c.post(PATH + "share-grant", json={"set_public": True},
                      headers={"origin": "https://foreign.invalid"}).status_code == 403
        public = c.post(PATH + "share-grant", json={"set_public": True}).json()
        assert public["is_public"] and public["share_url"] and calls[-1] == ("publish", "p1")


@pytest.mark.parametrize(("policy", "expected"), [("max_remaining", 4), ("imminent_reset", 2),
                                                  ("conserve_ultra", 3), ("balanced", 4)])
def test_auto_select_fresh_quota_and_selected_sources(ledger, policy, expected):
    with TestClient(app) as c:
        r = c.post(PATH + "borrow-generate", json={"auto_pick_strategy": policy, "source_ids": ["s2"],
                                                   "actions": ["slide_deck"]})
        assert r.status_code == 200 and r.json()["executor_account_id"] == expected, r.text
        task = asyncio.run(fetch_one("SELECT * FROM tasks"))
        payload = json.loads(task["payload_json"])
        assert payload["source_ids"] == ["s2"] and payload["strict_account"] and payload["submit_only"]
        assert task["preferred_account_id"] == expected


def test_quota_boundaries_and_cinematic_language():
    stamp = datetime.now(timezone.utc)
    account = dict(id=2, alias="a", enabled=True, nlm_auth_status="ok", quota_status="ready", email="a@b.org",
                   tier="ultra", five_hour_remaining_pct=100, five_hour_resets_at=(stamp+timedelta(minutes=60)).isoformat(),
                   actions=[{"code": 3, "remaining_deferred_artifact_generations": 0}])
    def choice():
        return candidate(account, owner_id=1, editors=set(), actions=["cinematic_video"], buffer=10,
                         occupied=0, now=stamp)
    assert not choice()["eligible"] and not choice()["imminent"]
    assert choice()["remaining_deferred_artifact_generations"] == 0
    account.update(actions=[], five_hour_resets_at=(stamp+timedelta(seconds=100)).isoformat())
    assert choice()["eligible"] and choice()["imminent"] and choice()["remaining_deferred_artifact_generations"] is None
    assert choice()["estimated_cost_pct"] == 14.50
    o = generation_options("cinematic_video", "zh_Hans", "中文讲稿")
    assert o == {"language": "en", "instructions": "请全程使用简体中文旁白与字幕。\n中文讲稿"}
    assert generation_options("cinematic_video", "zh_Hans", o["instructions"]) == o


def test_uncertain_restart_cannot_charge_again(ledger):
    with TestClient(app) as c:
        r = c.post(PATH + "borrow-generate", json={**BASE, "actions": ["slide_deck", "audio"]})
        assert r.status_code == 200
        asyncio.run(execute("UPDATE tasks SET status='running',assigned_account_id=2"))
        asyncio.run(execute("UPDATE tasks SET remote_task_id='artifact1' WHERE id=2"))
    with TestClient(app) as c:
        tasks = asyncio.run(fetch_all("SELECT * FROM tasks ORDER BY id"))
        assert [t["status"] for t in tasks] == ["failed", "deferred_later"]
        assert c.post("/api/tasks/1/retry").status_code == 409
        assert c.post("/api/studio-audit/refresh").json()["updated"] == 1
        assert asyncio.run(fetch_one("SELECT COUNT(*) AS n FROM artifacts"))["n"] == 1
