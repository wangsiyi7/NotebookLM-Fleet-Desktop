"""Browser quota snapshots are display-only, scoped to the latest paired batch."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api import browser_usage
from app.core import discovery
from app.db import init_db
from app.main import app

POST = "/api/accounts/browser-usage"
GET = "/api/system/browser-usage"
PAIR = "/api/accounts/sync-discovered-batch"
EXT = "chrome-extension://" + "a" * 32
IDENTITY = {"browser_kind": "edge", "instance_id": "profile-1", "email": "test@example.org", "authuser": 0}
SAMPLE = {**IDENTITY, "ok": True, "five_used": 0, "weekly_used": 43,
          "five_reset": "Resets at 0:39", "weekly_reset": "Resets 12月15日 at 14:39"}
FAILURE = {**IDENTITY, "ok": False, "reason": "signed_out"}


@pytest.fixture()
def session(tmp_path, monkeypatch):
    path = tmp_path / "fleet.db"
    for key, value in {
        "FLEET_DATA_DIR": tmp_path / "data", "FLEET_DB_PATH": path, "NOTEBOOKLM_HOME": tmp_path / "nlm",
        "WORKSPACE_ROOT": tmp_path, "DRIVE_HUB_ROOT": tmp_path / "hub",
        "DRIVE_LIBRARY_ROOT": tmp_path / "library", "FLEET_DISABLE_WORKERS": "1", "DEFAULT_MASTER_EMAIL": "",
    }.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.setattr(discovery, "schedule_poll", lambda _aid: None)
    with TestClient(app) as client, sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        cfg = client.get("/api/accounts/heartbeat-config?protocol=2", headers={"Origin": EXT}).json()
        headers = {"Origin": EXT, "X-Fleet-Heartbeat-Token": cfg["token"]}
        yield client, db, headers, path


def pair(client, headers, **overrides):
    who = {**IDENTITY, **overrides}
    payload = {"browser_kind": who["browser_kind"], "instance_id": who["instance_id"],
               "accounts": [{"email": who["email"], "authuser": who["authuser"]}]}
    result = client.post(PAIR, headers=headers, json=payload)
    assert result.status_code == 200
    return result.json()["results"][0]["account_id"]


def test_display_only_success_failure_and_bounded_history(session, monkeypatch):
    client, db, headers, path = session
    aid = pair(client, headers)
    before = db.execute("SELECT * FROM accounts").fetchall()
    assert client.get(GET).json() == {"items": []}
    assert client.post(POST, headers=headers, json=FAILURE).is_success
    first = client.get(GET).json()["items"][0]
    assert not first["ok"] and first["five_used"] is None and first["measured_at"] is None and not first["history"]
    monkeypatch.setattr(browser_usage, "HISTORY_LIMIT", 3)
    for n in (80, 40, 10.5, 0):
        reply = client.post(POST, headers=headers, json={**SAMPLE, "five_used": n, "email": "TEST@example.org"})
        assert reply.is_success, reply.text
    latest = client.get(GET).json()["items"][0]
    assert latest["account_id"] == aid and latest["ok"] and latest["reason"] is None
    assert latest["five_used"] == 0 and latest["weekly_used"] == 43
    assert latest["five_reset"] == SAMPLE["five_reset"] and latest["weekly_reset"] == SAMPLE["weekly_reset"]
    assert [v["five_used"] for v in latest["history"]] == [40, 10.5, 0]
    dates = [datetime.fromisoformat(v["measured_at"]) for v in latest["history"]]
    assert dates == sorted(dates) and all(d.utcoffset() == timedelta(0) for d in dates)
    for reason in ("timeout", "identity_mismatch", "signed_out"):
        assert client.post(POST, headers=headers, json={**FAILURE, "reason": reason}).is_success
    after = client.get(GET).json()["items"][0]
    assert not after["ok"] and after["reason"] == "signed_out"
    assert after["history"] == latest["history"] and after["measured_at"] == latest["measured_at"]
    assert after["last_attempt_at"] > latest["measured_at"]
    assert after["five_used"] == 0 and after["weekly_used"] == 43
    assert db.execute("SELECT COUNT(*) FROM browser_usage_samples").fetchone()[0] == 4
    assert db.execute("SELECT * FROM accounts").fetchall() == before
    assert db.execute("SELECT count(*) FROM quota_snapshots").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
    assert all(secret not in json.dumps(after) for secret in ("email", "instance_id", IDENTITY["email"],
                                                               IDENTITY["instance_id"], headers["X-Fleet-Heartbeat-Token"]))
    asyncio.run(init_db(path))
    asyncio.run(init_db(path))
    assert client.get(GET).json()["items"][0] == after
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"


def test_only_current_paired_profile_and_local_reader(session):
    client, db, headers, _ = session
    assert client.post(POST, headers=headers, json=SAMPLE).status_code == 409
    assert not db.execute("SELECT id FROM accounts").fetchall()
    aid = pair(client, headers)
    assert client.post(POST, headers={"Origin": EXT}, json=SAMPLE).status_code == 401
    for origin in ("", "https://example.com", "chrome-extension://not-valid", "http://testserver"):
        altered = {**headers, "Origin": origin}
        assert client.post(POST, headers=altered, json=SAMPLE).status_code == 403
    assert client.get(GET, headers={"Origin": EXT}).status_code == 403
    assert client.get(GET, headers={"Host": "untrusted.example.org"}).status_code == 403
    for changes in ({"authuser": 1}, {"instance_id": "other"}, {"browser_kind": "chrome"}, {"email": "other@example.org"}):
        assert client.post(POST, headers=headers, json={**SAMPLE, **changes}).status_code == 409
    # Even another paired profile cannot claim this profile's slot.
    pair(client, headers, email="second@example.org", instance_id="other")
    assert client.post(POST, headers=headers, json={**SAMPLE, "instance_id":"other"}).status_code == 409
    assert client.post(POST, headers=headers, json=SAMPLE).is_success
    pair(client, headers, email="second@example.org")
    assert client.post(POST, headers=headers, json=SAMPLE).status_code == 409
    pair(client, headers)
    db.execute("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    db.commit()
    assert client.post(POST, headers=headers, json=SAMPLE).status_code == 409
    assert client.get(GET).json()["items"] == []
    db.execute("UPDATE accounts SET enabled=1,email='different@example.org' WHERE id=?", (aid,))
    db.commit()
    assert not db.execute("SELECT id FROM browser_usage_samples").fetchall()


def test_invalid_reports_are_never_persisted_or_echoed(session):
    client, db, headers, _ = session
    pair(client, headers)
    for patch in (
        {"ok": "true"}, {"ok": 1}, {"five_used": True}, {"five_used": "22"},
        {"weekly_used": -1}, {"weekly_used": 100.01}, {"weekly_used": None}, {"five_used": None},
        {"authuser": "0"}, {"authuser": False}, {"authuser": 16}, {"instance_id": ""},
        {"reason": "timeout"}, {"ok": False, "reason": "timeout"}, {"raw": "private-text"},
        {"five_reset": "private-text"}, {"five_reset": "test@example.org"}, {"weekly_reset": "<script>9</script>"},
        {"five_reset": "123456789012345678"}, {"five_reset": "Mon 11 secret title 11:12"}, {"five_reset": "reset\n12:34"}, {"five_reset":"x"*65},
    ):
        reply = client.post(POST, headers=headers, json={**SAMPLE, **patch})
        assert reply.status_code == 422, patch
        assert IDENTITY["email"] not in reply.text and "private-text" not in reply.text
    for value in (float("nan"), float("inf"), float("-inf")):
        body = json.dumps({**SAMPLE, "weekly_used": value})
        assert client.post(POST, headers={**headers, "Content-Type":"application/json"}, content=body).status_code == 422
    for patch in ({"reason": None}, {"reason": "private-text"}, {"five_used": 0}):
        assert client.post(POST, headers=headers, json={**FAILURE, **patch}).status_code == 422
    assert not db.execute("SELECT id FROM browser_usage_samples").fetchall()


def test_labels_and_profile_updates(session):
    client, db, headers, _ = session
    aid = pair(client, headers)
    for label in ("Resets at 0:39", "Resets 12月15日 at 14:39", "Resets tomorrow at 12:30 PM",
                  "Resets Dec 15 at 8:15 AM", "下午 2:39 重置", "0:39", "明天 15:40 重置", "將於 12月15日 中午12:12 重設",
                  "Resets at 9:30p.m.", "Resets 15 Dec at 4:30 PM", "重置时间：21:59", "", None):
        reply = client.post(POST, headers=headers, json={**SAMPLE, "five_used": 100, "five_reset": label})
        assert reply.is_success, label
    other = pair(client, headers, browser_kind="chrome", authuser=2, instance_id="other")
    assert other == aid
    msg = {**SAMPLE, "browser_kind":"chrome", "authuser": 2, "instance_id":"other"}
    assert client.post(POST, headers=headers, json=msg).is_success
    rows = client.get(GET).json()["items"]
    assert len(rows) == 1 and rows[0]["browser_kind"] == "chrome" and rows[0]["authuser"] == 2
    db.execute("DELETE FROM accounts WHERE id=?", (aid,))
    db.commit()
    assert not db.execute("SELECT id FROM browser_usage_samples").fetchall()
