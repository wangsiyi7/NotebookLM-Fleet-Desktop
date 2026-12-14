"""桌面设置、恢复副本、加密元数据和去敏诊断。所有操作均落在 pytest 私有目录。"""
from __future__ import annotations

import asyncio
import os
import secrets
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_db_path
from app.core import maintenance, vault
from app.db import execute, fetch_one
from app.main import app


@pytest.fixture()
def env(tmp_path, monkeypatch):
    def select(case):
        base = tmp_path / case
        base.mkdir(exist_ok=True)
        for key, value in {"FLEET_DATA_DIR": base, "FLEET_DB_PATH": base / "fleet.db",
                           "FLEET_DISABLE_WORKERS": "1", "DRIVE_HUB_ROOT": base / "hub",
                           "DRIVE_LIBRARY_ROOT": base / "lib", "WORKSPACE_ROOT": base,
                           "DEFAULT_MASTER_EMAIL": ""}.items():
            monkeypatch.setenv(key, str(value))
        return base
    select("first")
    return select


def seed():
    asyncio.run(execute("""INSERT INTO accounts(email,alias,nlm_profile,chrome_profile_dir,tier,note)
                         VALUES('a@example.org','第一组','p1','path','pro','保密备注')"""))
    asyncio.run(execute("""INSERT INTO notebooks(account_id,remote_notebook_id,title,role) VALUES (1,'nb-123','课堂材料','owner')"""))


def test_preferences_validation_and_reload(env):
    with TestClient(app) as client:
        original = client.get("/api/settings").json()["settings"]
        changes = {"network_mode":"manual", "network_proxy_url":"socks5://127.0.0.1:11888",
                   "window_close_action":"exit", "tray_notifications":False, "font_scale":115,
                   "theme_mode":"obsidian", "max_studio_slots":3, "borrow_strategy":"max_remaining",
                   "cinematic_chinese":False, "safety_buffer_pct":14, "browser_max_slots":8,
                   "browser_sync_minutes":8, "browser_auto_register":False}
        resp = client.put("/api/settings", json={"updates":changes})
        assert resp.status_code == 200, resp.text
        assert os.environ["HTTPS_PROXY"] == changes["network_proxy_url"]
        assert "127.0.0.1" in os.environ["NO_PROXY"]
        for bad in [{"network_mode":"redirect"}, {"theme_mode":"none"}, {"borrow_strategy":"random"},
                    {"tray_notifications":"yes"}, {"network_proxy_url":"http://user:pw@localhost:1080/"},
                    {"workspace_root":"relative/path"}]:
            assert client.put("/api/settings", json={"updates":bad}).status_code == 422
        assert client.put("/api/settings", json={"updates":changes}, headers={"origin":"https://bad.invalid"}).status_code == 403
    with TestClient(app) as client:
        saved = client.get("/api/settings").json()["settings"]
        assert saved["borrow_safety_buffer_pct"] == "14"
        for field, value in changes.items():
            assert saved[field] == str(value).lower()
        client.put("/api/settings", json={"updates":{"network_mode":"direct"}})
        assert not os.environ.get("HTTPS_PROXY")
        client.put("/api/settings", json={"updates":{"network_mode":original["network_mode"],"network_proxy_url":""}})


def test_sqlite_backup_wal_restore_switch_and_no_overwrite(env):
    with TestClient(app) as client:
        seed()
        database = get_db_path()
        with sqlite3.connect(database) as live_db:
            live_db.execute("INSERT INTO tasks(task_type,status) VALUES('slide_deck','pending')")
            live_db.commit()
            state = client.get("/api/system/storage").json()
            assert state["quick_check"] and state["foreign_keys_ok"] and state["tables"]["tasks"] == 1
            assert state["wal_bytes"] > 0
            backup = client.post("/api/system/backup").json()
        with sqlite3.connect(backup["path"]) as copy:
            assert copy.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1
        assert client.post("/api/system/restore", json={"name":"../fleet.db"}).status_code == 422
        req = {"name":backup["name"]}
        preview = client.post("/api/system/restore", json=req).json()
        assert preview["counts"] == {"accounts":1,"notebooks":1,"tasks":1} and not preview["pending"]
        assert client.post("/api/system/restore", json={**req,"checksum":"a"*64}).status_code == 422
        req["checksum"] = preview["sha256"]
        assert client.post("/api/system/restore", json=req).json()["pending"]
        assert not client.delete("/api/system/restore").json()["pending"]
        assert client.post("/api/system/restore", json=req).json()["pending"]
        asyncio.run(execute("UPDATE accounts SET alias='原库仍在' WHERE id=1"))
        assert get_db_path() == database
    with TestClient(app) as client:
        assert get_db_path() != database and get_db_path().parent.name == "restored"
        assert client.get("/api/system/storage").json()["restored"]
        assert asyncio.run(fetch_one("SELECT alias FROM accounts"))["alias"] == "第一组"
        assert asyncio.run(fetch_one("SELECT status FROM tasks"))["status"] == "canceled"
        with sqlite3.connect(database) as old:
            assert old.execute("SELECT alias FROM accounts").fetchone()[0] == "原库仍在"
    with TestClient(app):
        assert get_db_path().parent.name == "restored"


def test_diagnostic_zip_and_logs_use_route_templates(env):
    with TestClient(app) as client:
        seed()
        client.get("/api/notebooks",params={"q":"不要写入日志的内容"})
        client.get("/api/system/storage")
        logs = client.get("/api/system/logs").json()["events"]
        assert any(r["operation"].endswith("/api/system/storage") for r in logs)
        result = client.post("/api/system/diagnostics/export").json()
        assert maintenance.digest(Path(result["path"])) == result["sha256"]
        with zipfile.ZipFile(result["path"]) as archive:
            assert sorted(archive.namelist()) == ["health.json","operations.json"]
            content = "".join(archive.read(k).decode() for k in archive.namelist())
        for word in ("a@example.org","不要写入日志的内容","保密备注","cookie_heartbeat_token","课堂材料"):
            assert word not in content


def test_encrypted_preview_then_merge_preserves_local_data(env):
    password = secrets.token_urlsafe(18)
    with TestClient(app) as client:
        seed()
        client.put("/api/settings",json={"updates":{"theme_mode":"obsidian","openlist_token":"秘密值"}})
        assert client.post("/api/system/vault/export",json={"passphrase":"short"}).status_code==422
        r = client.post("/api/system/vault/export",json={"passphrase":password})
        assert r.status_code == 200, r.text
        blob = Path(r.json()["path"]).read_bytes()
        assert b"a@example.org" not in blob
        contents = vault._open(blob,password).model_dump_json()
        for term in ("openlist_token","秘密值","保密备注","chrome_profile_dir","nlm_profile","cookie_heartbeat_token"):
            assert term not in contents
    env("second")
    with TestClient(app) as client:
        files = {"file":("copy.fleetvault",blob,"application/octet-stream")}
        def upload(**params):
            return client.post("/api/system/vault/import",data={"passphrase":password,**params},files=files)
        assert upload(passphrase="incorrect-passphrase").status_code==422
        damaged = blob[:-1]+bytes([blob[-1]^1])
        assert client.post("/api/system/vault/import",data={"passphrase":password},files={"file":damaged}).status_code==422
        preview = upload().json()
        assert preview["new_accounts"]==["a@example.org"] and preview["new_notebooks"]==1
        assert preview["preference_diff"]["theme_mode"]["new"]=="obsidian"
        assert not asyncio.run(fetch_one("SELECT * FROM accounts"))
        assert upload(preview_id="0"*64).status_code==409
        merged = upload(preview_id=preview["preview_id"],apply_prefs="true")
        assert merged.status_code==200 and merged.json()["reauthorization_ids"]==[1]
        assert client.get("/api/settings").json()["settings"]["theme_mode"]=="obsidian"
        current = asyncio.run(fetch_one("SELECT * FROM accounts"))
        assert current["nlm_auth_status"]=="unauthenticated" and current["nlm_profile"]!="p1"
        asyncio.run(execute("UPDATE accounts SET alias='本地命名'"))
        again = upload().json()
        assert again["new_accounts"]==[] and again["matched_notebooks"]==1
        assert upload(preview_id=again["preview_id"]).json()["applied"]
        assert asyncio.run(fetch_one("SELECT alias FROM accounts"))["alias"]=="本地命名"
