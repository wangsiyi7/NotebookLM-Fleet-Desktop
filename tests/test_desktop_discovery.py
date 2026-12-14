"""Regression tests for the v2 identity bridge and production-safe schema changes."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import browser_profiles, discovery, net_env, quota_poller
from app.db import fetch_one, init_db
from app.main import app


@pytest.fixture
def local(tmp_path, monkeypatch):
    for key, val in {
        "FLEET_DISABLE_WORKERS": "1", "DEFAULT_MASTER_EMAIL": "",
        "FLEET_DATA_DIR": tmp_path / "data", "FLEET_DB_PATH": tmp_path / "test.db",
        "NOTEBOOKLM_HOME": tmp_path / "nlm", "DRIVE_HUB_ROOT": tmp_path / "hub",
        "DRIVE_LIBRARY_ROOT": tmp_path / "lib", "WORKSPACE_ROOT": tmp_path,
    }.items():
        monkeypatch.setenv(key, str(val))
    return tmp_path


def test_migrate_existing_account_and_history_twice(local):
    schema = Path("app/schema.sql").read_text("utf-8")
    new_columns = {"source_browser", "preferred_browser", "authuser_slot", "last_cookie_sync_at",
                   "last_discovered_at", "tier_verified_at"}
    added_task = {"borrowed_from_owner_id", "before_remaining_pct", "after_remaining_pct"}
    added_book = {"is_public", "sharing_synced_at"}
    skip = new_columns | added_task | added_book
    legacy = "\n".join(line for line in schema.splitlines() if not line.split() or line.split()[0] not in skip)
    path = local / "test.db"
    with sqlite3.connect(path) as db:
        db.executescript(legacy)
        db.execute("INSERT INTO accounts(id,email,alias,tier,nlm_profile,chrome_profile_dir,note) "
                   "VALUES(23,'Owner@work.org','负责人','pro','kept','existing','原备注')")
        db.execute("INSERT INTO tasks(task_type,assigned_account_id,status) VALUES('audio',23,'done')")
        db.execute("INSERT INTO quota_snapshots(account_id,status,weekly_remaining_pct) VALUES(23,'ready',44.3)")
    for _ in range(2):
        asyncio.run(init_db())
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT id,alias,tier,nlm_profile,note,source_browser,authuser_slot FROM accounts").fetchall() == [
            (23, "负责人", "pro", "kept", "原备注", "manual", None)]
        assert db.execute("SELECT assigned_account_id,status FROM tasks").fetchone() == (23, "done")
        assert db.execute("SELECT account_id,weekly_remaining_pct FROM quota_snapshots").fetchone() == (23, 44.3)
        assert new_columns <= {c[1] for c in db.execute("PRAGMA table_info(accounts)")}
        assert added_task <= {c[1] for c in db.execute("PRAGMA table_info(tasks)")}
        assert added_book <= {c[1] for c in db.execute("PRAGMA table_info(notebooks)")}
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"


def test_metadata_only_scan_and_bad_profile(local, monkeypatch):
    for kind, vendor in browser_profiles.VENDORS.items():
        path = local / vendor / "User Data" / "Local State"
        path.parent.mkdir(parents=True)
        payload = {"profile":{"info_cache":{"Profile 1":{"name":"教学", "user_name":"A@Dept.edu.cn",
                                                       "unrelated":"not interesting"}}}, "other":"not visible"}
        path.write_text(json.dumps(payload) if kind == "edge" else "invalid", "utf-8")
    original_open = Path.open
    filenames = []
    def track(self, *args, **kwargs):
        filenames.append(self.name)
        return original_open(self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", track)
    edge, chrome = browser_profiles.scan_profiles(local)
    assert filenames.count("Local State") == 2
    assert not {"Cookies", "History", "Login Data"} & set(filenames)
    assert edge["profiles"][0]["email"] == "a@dept.edu.cn"
    assert "unrelated" not in str(edge)
    assert chrome["profiles"] == [] and chrome["state"] == "unreadable"


def test_batch_deduplicates_and_gates_automatic_registration(local, monkeypatch):
    polled = []
    async def record(aid, *, auto_refresh):
        assert not auto_refresh
        polled.append(aid)
    monkeypatch.setattr(discovery, "poll_one_account", record)
    with TestClient(app) as client:
        assert client.get("/api/accounts").json()["accounts"] == []
        cfg = client.get("/api/accounts/heartbeat-config?protocol=2").json()
        assert cfg["protocol"] == 2 and cfg["max_slots"] == 16 and cfg["interval_minutes"] == 15
        assert cfg["desktop_mode"] is False and "port" in cfg
        headers = {"X-Fleet-Heartbeat-Token":cfg["token"]}
        batch = {"browser_kind":"edge", "accounts":[{"email":"Me@company.edu.cn","authuser":15},
                 {"email":"me@company.edu.cn","authuser":0}, {"email":"me@company.org","authuser":2}]}
        url = "/api/accounts/sync-discovered-batch"
        assert client.post(url, json=batch).status_code == 401
        assert client.post(url, json=batch, headers={**headers,"origin":"https://other.example"}).status_code == 403
        assert client.post(url, json={**batch, "cookies":[]}, headers=headers).status_code == 422
        assert client.post(url, json={**batch, "accounts":[{"email":"a@b.io","authuser":16}]}, headers=headers).status_code == 422
        assert client.post(url, json={**batch,"auto_register":False}, headers=headers).json()["created_count"] == 0
        def submit(kind):
            result = client.post(url, json={**batch, "browser_kind":kind}, headers=headers)
            assert result.status_code == 200, result.text
            return result.json()["created_count"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            assert sum(pool.map(submit, ["edge","chrome","chrome","edge"])) == 2
        rows = client.get("/api/accounts").json()["accounts"]
        assert len(rows) == len(set(polled)) == 2
        assert {r["alias"] for r in rows} == {"me","me-2"}
        assert len({r["cdp_port"] for r in rows}) == len({r["nlm_profile"] for r in rows}) == 2
        assert {r["authuser_slot"] for r in rows} == {0,2}
        assert all(r["tier"]=="free" and r["nlm_auth_status"]=="unauthenticated" for r in rows)
        assert all(r["last_cookie_sync_at"] is None for r in rows)
        assert all(b["connected"] for b in client.get("/api/system/browser-discovery").json()["browsers"])
        client.put("/api/accounts/1", json={"enabled":False, "note":"保留", "tier":"pro"})
        outcome = client.post(url, json=batch, headers=headers).json()
        assert outcome["results"][0]["status"] == "disabled"
        assert client.get("/api/accounts").json()["accounts"][0]["note"] == "保留"
        client.put("/api/settings", json={"updates":{"browser_auto_register":"false"}})
        new = {"browser_kind":"chrome","accounts":[{"email":"new@school.edu","authuser":1}]}
        assert client.post(url, json=new, headers=headers).json()["created_count"] == 0


def test_account_validation_and_local_boundaries(local):
    with TestClient(app, client=("192.0.2.1", 4747)) as client:
        for path in ("accounts/heartbeat-config","system/network-test","system/browser-discovery"):
            assert client.get("/api/" + path).status_code == 403
    with TestClient(app) as client:
        assert client.get("/api/accounts/heartbeat-config",headers={"host":"remote.example"}).status_code == 403
        assert client.get("/api/accounts/heartbeat-config",headers={"origin":"http://localhost:8080"}).status_code == 403
        assert client.get("/api/accounts/heartbeat-config",headers={"origin":"chrome-extension://"+"a"*32}).status_code == 200


@pytest.mark.parametrize("tier", ["ultra", "pro", "plus", "free"])
def test_poll_updates_tier_and_limits(local, tier):
    class Adapter:
        @staticmethod
        def check_local_auth(_):
            return {"exists":True, "status":"ok"}
        @staticmethod
        async def poll_account_usage(_):
            return {"auth_status":"ok", "detected_tier":tier, "source_limit":245, "notebook_limit":227,
                    "five_hour_remaining_pct":42.5, "weekly_remaining_pct":82, "actions":[]}
    with TestClient(app) as client:
        client.post("/api/accounts",json={"email":"team@example.org","tier":"free"})
        asyncio.run(quota_poller.poll_one_account(1,adapter=Adapter(),auto_refresh=False))
        row = asyncio.run(fetch_one("SELECT * FROM accounts WHERE id=1"))
        assert row["tier"] == tier and row["tier_verified_at"] and row["notebook_limit"] == 227
        assert row["source_limit"] == 245
        snapshot = asyncio.run(fetch_one("SELECT * FROM quota_snapshots WHERE account_id=1"))
        assert snapshot["five_hour_remaining_pct"] == 42.5 and snapshot["weekly_remaining_pct"] == 82


def test_network_policy(monkeypatch, local):
    monkeypatch.setattr(net_env, "_CLEANED", set())
    monkeypatch.setattr(net_env, "_MODE", "system")
    monkeypatch.setattr(net_env, "_MANUAL", "")
    for env in ["HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","NO_PROXY","SSL_CERT_FILE","REQUESTS_CA_BUNDLE"]:
        monkeypatch.setenv(env, str(local / "temp" / "invalid.pem"))
    routes = net_env.parse_system_proxy("http=localhost:9999;https=127.0.0.1:12000")
    monkeypatch.setattr(net_env, "system_proxies", lambda:routes)
    policy = net_env.configure_network()
    assert policy["proxy"] == "http://127.0.0.1:12000"
    assert os.environ["NO_PROXY"].startswith("127.0.0.1,localhost")
    assert "ALL_PROXY" not in os.environ and os.getenv("HTTP_PROXY") == "http://localhost:9999"
    assert set(policy["cleaned"]) == {"SSL_CERT_FILE","REQUESTS_CA_BUNDLE"}
    assert net_env.tls_context().check_hostname
    net_env.configure_network({"network_mode":"direct"})
    assert "HTTPS_PROXY" not in os.environ
    assert net_env.proxy_url("socks5://127.0.0.1:12000") == "socks5://127.0.0.1:12000"
    for bad in ("http://bad:pass@host:8080", "file:///x","localhost","localhost:999999"):
        with pytest.raises(ValueError):
            net_env.proxy_url(bad)


def test_identity_heartbeat_and_wrong_account_is_not_marked_authorized(local, monkeypatch):
    monkeypatch.setattr(discovery, "schedule_poll", lambda _aid: None)
    class Mismatched:
        @staticmethod
        def check_local_auth(profile):
            return {"exists": True, "status": "ok"}

        @staticmethod
        async def poll_account_usage(profile):
            return {"auth_status":"ok", "email":"someone@other.org", "detected_tier":"ultra"}

    with TestClient(app) as client:
        cfg = client.get("/api/accounts/heartbeat-config").json()
        response = client.post("/api/accounts/cookie-heartbeat", headers={"X-Fleet-Heartbeat-Token":cfg["token"]},
                               json={"email":"employee@school.edu", "authuser":0, "browser_kind":"chrome"})
        assert response.status_code == 200 and response.json()["created_count"] == 1
        assert client.get("/api/accounts/heartbeat-config?protocol=2").json()["accounts"] == []
        polled = asyncio.run(quota_poller.poll_one_account(1,adapter=Mismatched(),auto_refresh=False))
        assert polled["nlm_auth_status"] == "expired"
        assert asyncio.run(fetch_one("SELECT tier FROM accounts"))["tier"] == "free"


def test_import_resolves_authorized_profiles_without_placeholder_or_overwrite(local, monkeypatch):
    from app.adapters import nlm_py_adapter
    monkeypatch.setattr(nlm_py_adapter, "discover_existing_profiles", lambda: [
        {"profile":"user1","status":"ok"}, {"profile":"user2","status":"expired"}])
    async def usage(profile):
        return {"auth_status":"ok", "email":"staff@school.edu", "detected_tier":"plus",
                "weekly_remaining_pct":45.0, "notebook_limit":78, "source_limit":34}
    monkeypatch.setattr(nlm_py_adapter, "poll_account_usage", usage)
    with TestClient(app) as client:
        url="/api/accounts/import-existing-profiles"
        result=client.post(url).json()
        assert result["imported"] == ["user1"] and len(result["skipped"]) == 1
        assert not client.post(url).json()["imported"]
        rows=client.get("/api/accounts").json()["accounts"]
        assert len(rows)==1 and rows[0]["email"]=="staff@school.edu"
        assert rows[0]["tier"]=="plus" and rows[0]["weekly_remaining_pct"]==45


def test_bridge_announces_only_live_desktop_windows(local, monkeypatch):
    from types import SimpleNamespace

    with TestClient(app) as client:
        controller = SimpleNamespace(main_window=None)
        monkeypatch.setattr(app.state, "bound_port", 8766, raising=False)
        monkeypatch.setattr(app.state, "desktop_controller", controller, raising=False)
        path = "/api/accounts/heartbeat-config?protocol=2"
        assert client.get(path).json()["desktop_mode"] is False
        controller.main_window = object()
        cfg = client.get(path).json()
        assert cfg["desktop_mode"] is True and cfg["port"] == 8766
        assert cfg["accounts"] == []


def test_quota_projection_exposes_measurements_without_profiles_or_authorizing(local, monkeypatch):
    from app.adapters import nlm_py_adapter

    def unexpected_access(*args, **kwargs):
        raise AssertionError("额度视图不应访问登录配置")

    with TestClient(app) as client:
        monkeypatch.setattr(nlm_py_adapter, "check_local_auth", unexpected_access)
        with sqlite3.connect(local / "test.db") as db:
            db.execute("INSERT INTO accounts(id,email,alias,tier,nlm_profile,chrome_profile_dir,nlm_auth_status) "
                       "VALUES(41,'quota@example.org','view','free','profile','unused','expired')")
            db.execute("INSERT INTO quota_snapshots(account_id,status,five_hour_remaining_pct,weekly_remaining_pct) "
                       "VALUES(41,'ready',0,57)")
            db.execute("INSERT INTO quota_snapshots(account_id,status,error_msg) VALUES(41,'error','unavailable')")
        data = client.get("/api/accounts?quota_view=true").json()
        assert data["quota_view"] == 1
        row = next(r for r in data["accounts"] if r["id"] == 41)
        assert row["nlm_auth_status"] == "expired" and row["five_hour_remaining_pct"] is None
        assert row["last_successful_quota"]["five_hour_remaining_pct"] == 0
        assert row["last_successful_quota"]["weekly_remaining_pct"] == 57
        assert not ({"nlm_profile", "chrome_profile_dir", "actions_json", "note", "quota_error_msg"} & row.keys())
