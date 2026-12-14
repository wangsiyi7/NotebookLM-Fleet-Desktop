"""覆盖浏览器请求、受限 Agent、账号变更、可重试的研究及真实队列落库边界。"""
import asyncio
import json
import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient

from app.adapters import knowledge_chat, nlm_py_adapter as sdk
from app.core import knowledge_handoff
from app.db import init_db
from app.knowledge_mcp import LocalAPI, exposed
from app.main import app

URL = "/api/knowledge/v1/"


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    db = tmp_path / "fleet.db"
    for key, val in {"FLEET_DATA_DIR": tmp_path, "FLEET_DB_PATH": db, "DEFAULT_MASTER_EMAIL": "",
                     "FLEET_DISABLE_WORKERS": "1", "NOTEBOOKLM_HOME": tmp_path / "notebooklm",
                     "DRIVE_HUB_ROOT": tmp_path / "hub", "WORKSPACE_ROOT": tmp_path,
                     "DRIVE_LIBRARY_ROOT": tmp_path / "lib"}.items():
        monkeypatch.setenv(key, str(val))
    monkeypatch.delenv("NOTEBOOKLM_AUTH_JSON", raising=False)
    asyncio.run(init_db())
    with sqlite3.connect(db) as con:
        con.executemany("""INSERT INTO accounts (id,alias,email,nlm_profile,chrome_profile_dir,nlm_auth_status,
                         official_oauth_status,authuser_slot) VALUES (?,?,?,?,?,?,?,?)""",
                        [(i, f"团队 {i}", f"t{i}@example.org", f"profile{i}", "private-path",
                          "ok" if i < 3 else "unauthenticated", "ok", i-1) for i in range(1, 4)])
        con.executemany("""INSERT INTO notebooks(id,account_id,remote_notebook_id,title,role,source_count)
                           VALUES (?, ?, ?, ?, ?, 1)""",
                        [(1, 1, "remote1", "访谈", "owner"), (2, 2, "remote1", "访谈", "editor"),
                         (3, 3, "remote3", "年鉴", "owner")])
        con.execute("INSERT INTO quota_snapshots(account_id,status,five_hour_remaining_pct) VALUES(3,'ready',91)")
    calls = []

    async def ask(profile, remote, email, prompt, sources, conversation):
        calls.append(("ask", profile, remote, sources, conversation))
        return {"answer": "笔记结论[1]", "used_sources": ["s1"], "conversation_id": "conv", "turn": 1,
                "references": [{"source_id": "s1", "quote": "来源正文", "unit": "utf16", "title": "材料"}]}

    async def sources(profile, remote, email):
        calls.append(("sources", profile, remote))
        return [{"id": "s1", "title": "原始访谈"}]

    monkeypatch.setattr(knowledge_chat, "ask", ask)
    monkeypatch.setattr(knowledge_chat, "sources", sources)
    with TestClient(app, headers={"X-Fleet-Workspace": "1"}) as client:
        yield client, db, calls


def post(c, op, **body):
    r = c.post(URL+op, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def rows(c):
    return {i["row_id"]: i for i in post(c, "workspace.state")["entries"]}


def target(entry):
    return {"entry": entry["entry"], "source_ids": None}


def test_live_index_and_limits(desk, monkeypatch):
    c, db, calls = desk
    state = post(c, "workspace.state")
    assert state["summary"] == {"accounts": 3, "notebooks": 2, "documents": 0, "collections": 0}
    assert len(state["entries"]) == 3
    parsed = json.dumps(state)
    assert all(term not in parsed for term in ["@example.org", "profile1", "private-path", "remote1"])
    assert state["accounts"][2]["ch1"] == "ok" and state["accounts"][2]["quota"]["five"] is None
    assert rows(c)[3]["blocked"] and state["accounts"][2]["ch2"] == "unauthenticated"
    assert not calls
    assert c.post(URL+"library.summary", json={}, headers={"Origin": "https://example.org"}).status_code == 403
    assert c.post(URL+"library.summary", json={}, headers={"X-Fleet-Workspace": ""}).status_code == 403
    assert c.post(URL+"library.summary", json={}, headers={"sec-fetch-site": "same-site"}).status_code == 403
    assert c.post(URL+"library.summary", content=b"{}").status_code == 415
    assert c.post(URL+"library.summary", json={"extra": 1}).status_code == 400
    assert c.post(URL+"__class__", json={}).status_code == 404
    assert c.post(URL+"source.list", json={"entry": rows(c)[3]["entry"]}).status_code == 403
    monkeypatch.setenv("NOTEBOOKLM_HOME", str(db.parent / "different"))
    assert rows(c)[1]["blocked"]
    assert not calls


def test_workflow_and_identity(desk):
    c, db, calls = desk
    catalog = rows(c)
    a, b = catalog[1], catalog[2]
    assert a["book"] == b["book"] and a["entry"] != b["entry"]
    assert c.post(URL+"research.plan", json={"topic": "证据", "targets": [target(a), target(b)]}).status_code == 409
    args = {"targets": [target(a), target(catalog[3])], "topic": "材料"}
    plan = post(c, "research.plan", **args)
    assert plan["cloud_calls"] == 1 and not calls
    run = {**args, "request_id": uuid.uuid4().hex}
    assert c.post(URL+"research.run", json=run).status_code == 409 and not calls
    run["approval"] = plan["approval"]
    result = post(c, "research.run", **run)
    assert result["state"] == "partial" and result["items"][0]["references"][0]["unit"] == "utf16"
    assert post(c, "research.run", **run)["replayed"]
    assert len(calls) == 1
    assert post(c, "source.list", entry=a["entry"])["sources"][0]["id"] == "s1"
    with sqlite3.connect(db) as con:
        con.execute("UPDATE accounts SET email='different@example.org' WHERE id=1")
    assert rows(c)[1]["entry"] != a["entry"]
    assert post(c, "run.get", request_id=result["id"])["restricted"]
    assert "来源正文" not in post(c, "run.brief", request_id=result["id"])["markdown"]
    assert c.post(URL+"research.plan", json=args).status_code == 409


def test_studio_explicit_queue_and_replay(desk, monkeypatch):
    c, db, calls = desk
    book = rows(c)[1]
    args = {"targets": [target(book)], "topic": "出示证据"}
    plan = post(c, "research.plan", **args)
    row = post(c, "research.run", request_id=uuid.uuid4().hex, approval=plan["approval"], **args)
    draft = {"run_id": row["id"], "entry": book["entry"], "action": "slide_deck", "instructions": "根据原文核对"}
    for action in ("comic", "site", "data_table"):
        assert c.post(URL+"studio.plan", json={**draft, "action": action}).status_code == 409
    preview = post(c, "studio.plan", **draft)
    assert not preview["grants"] and not preview["change_link"] and preview["source_ids"] == ["s1"]
    data = {**draft, "confirmed": False, "approval": preview["approval"], "request_id": uuid.uuid4().hex}
    assert c.post(URL+"studio.submit", json=data).status_code == 409
    assert c.post(URL+"studio.submit", json={**data,"confirmed": True, "instructions": "changed"}).status_code == 409
    assert c.post(URL+"studio.submit", json={**data,"ensure_public": True}).status_code == 400
    assert len(calls) == 1

    async def status(profile, remote):
        return {"members": [{"email": "t1@example.org", "role": "owner"}], "is_public": False}

    async def sources(profile, remote):
        return [{"id": "s1", "title": "原始访谈", "status": "ready"}]

    async def quota(profile):
        return {"auth_status": "ok", "status": "ready", "email": "t1@example.org",
                "five_hour_remaining_pct": 85, "weekly_remaining_pct": 75, "actions": []}

    async def tick():
        calls.append(("dispatch",))
        return 0

    for key, fn in (("sharing_status", status), ("list_sources", sources), ("poll_account_usage", quota)):
        monkeypatch.setattr(sdk, key, fn)
    monkeypatch.setattr(knowledge_handoff, "run_scheduler_tick", tick)
    data["confirmed"] = True
    result = post(c, "studio.submit", **data)
    assert result["submitted"] and not result["replayed"]
    assert post(c, "studio.submit", **data)["replayed"] and calls.count(("dispatch",)) == 1
    current = post(c, "studio.status", request_id=data["request_id"])
    assert current["batch_id"] == result["batch_id"] and current["tasks"][0]["status"] == "pending"
    with sqlite3.connect(db) as con:
        data, account = con.execute("SELECT payload_json,preferred_account_id FROM tasks").fetchone()
        assert account == 1 and json.loads(data)["source_ids"] == ["s1"]
        assert con.execute("SELECT COUNT(*) FROM studio_batches").fetchone()[0] == 1


def test_local_roundtrip_and_agent_scopes(desk):
    c, _, calls = desk
    d = post(c, "document.add", title="简介", body="本地资料包含核验步骤。")
    entry = d["entry"]
    key = uuid.uuid4().hex
    row = post(c, "research.run", targets=[target(d)], request_id=key, topic="核验")
    assert row["state"] == "done" and not calls
    event = dict(preset="library.summary", event_id=key, v=1)
    result = post(c, "terminal.event", **event)
    assert result["result"]["documents"] == 1 and post(c, "terminal.event", **event)["replayed"]
    assert c.post(URL+"terminal.event", json={**event,"action":"studio.submit"}).status_code == 400
    assert not calls

    async def invoke(op, **args):
        return post(c, op, **args)
    commands = {f.__name__: f for f in exposed(invoke)}
    assert "fleet_brief" not in commands
    assert len(exposed(invoke, read_briefs=True)) == len(commands)+1 == 7
    assert asyncio.run(commands["fleet_find"]("简介"))["items"][0]["entry"] == entry
    with pytest.raises(ValueError):
        asyncio.run(commands["fleet_local_search"]([rows(c)[1]["entry"]], "问题", key))
    with pytest.raises(ValueError):
        LocalAPI(0)
    assert not calls


def test_official_catalog_checks_identity_before_and_after(desk, monkeypatch):
    c, db, calls = desk
    from app.adapters import official_api

    async def directory(alias, project, notebook_name, **_):
        calls.append((alias, project, notebook_name))
        return [{"displayName": "正式来源", "state": "ACTIVE", "textContent": "不可返回",
                 "name": "notebooks/r/sources/s", "url": "https://example.com/private"}]

    monkeypatch.setattr(official_api, "source_directory", directory)
    with sqlite3.connect(db) as con:
        con.execute("UPDATE app_settings SET value='true' WHERE key='official_api_enabled'")
        con.execute("UPDATE app_settings SET value='project' WHERE key='official_api_project_id'")
    cloud = rows(c)[3]
    assert cloud["blocked"]
    result = post(c, "catalog.sources", entry=cloud["entry"])
    assert result["provider"] == "official_rest"
    assert calls == [("团队 3", "project", "remote3")]
    assert result["sources"] == [{"title": "正式来源", "state": "ACTIVE", "kind": ""}]
    assert c.post(URL+"catalog.sources", json={"entry": cloud["entry"], "account_id": 1}).status_code == 400
    with sqlite3.connect(db) as con:
        con.execute("UPDATE accounts SET enabled=0 WHERE id=3")
    assert c.post(URL+"catalog.sources", json={"entry": cloud["entry"]}).status_code == 403
    assert len(calls) == 1


def test_directory_cursors_are_scoped(monkeypatch):
    from app.adapters import official_api
    calls = []

    async def request(alias, project, method, path, *, params, **_):
        calls.append((path, params))
        return ({"sources": [{"displayName": "第一份"}], "nextPageToken": "abc"}
                if len(calls)==1 else {"sources": [{"displayName": "第二份"}]})

    monkeypatch.setattr(official_api, "_request", request)
    result = asyncio.run(official_api.source_directory("alias", "project", "notebooks/key"))
    assert len(result) == 2 and [p for p,_ in calls] == ["notebooks/key/sources"] * 2
    assert calls[0][1] == {"pageSize": 100} and calls[1][1]["pageToken"] == "abc"

    async def repeated(*args, **kwargs):
        return {"nextPageToken": "same"}

    monkeypatch.setattr(official_api, "_request", repeated)
    with pytest.raises(ValueError, match="分页"):
        asyncio.run(official_api.source_directory("alias", "project", "key"))
    with pytest.raises(ValueError, match="标识"):
        asyncio.run(official_api.source_directory("alias", "project", "other/notebook"))


def test_official_sync_is_not_owner_confirmation(desk, monkeypatch):
    from app.adapters import official_api
    from app.api.inventory import CapabilityRouter

    c, db, calls = desk
    with sqlite3.connect(db) as con:
        con.execute("UPDATE accounts SET nlm_auth_status='unauthenticated'")
        con.execute("UPDATE app_settings SET value='project' WHERE key='official_api_project_id'")
    async def list_notebooks(alias,*_,**__):
        if alias=="团队 2":
            return [{"id":"remote1","title":"访谈","is_owner":True}, {"id":"extra","title":"新关联","is_owner":True}]
        return []
    monkeypatch.setattr(CapabilityRouter, "can_use_official", lambda self, account: True)
    monkeypatch.setattr(official_api, "list_notebooks", list_notebooks)
    res=c.post("/api/notebooks/sync-all?scan_studio_limit=0")
    assert res.status_code == 200 and res.json()["synced_notebooks"] == 2
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT role,is_master FROM notebooks WHERE remote_notebook_id='extra'").fetchone()==("unknown",0)
        assert con.execute("SELECT role FROM notebooks WHERE id=2").fetchone()[0]=="editor"


def test_open_workbench_and_templates(desk):
    c, _, _ = desk
    assert "/knowledge-ui" in c.get("/knowledge").text
    for name in ("workspace.css", "shell.css", "workspace.js", "model.js"):
        response = c.get("/knowledge-ui/" + name)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert c.get("/knowledge-ui/engine.py").status_code == 404
    assert post(c, "prompt.draft", template="来源 {{topic}}", topic="检查")["text"] == "来源 检查"
    assert c.post("/api/tasks",json={"task_type":"data_table"}).status_code==409
