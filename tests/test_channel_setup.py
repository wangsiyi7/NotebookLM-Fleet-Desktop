"""在一次性台账和隔离的登录替身上检查两条桌面通道。"""

from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from wsgiref.util import setup_testing_defaults

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import desktop_launcher
from app.adapters import official_api
from app.api import accounts, official
from app.core import desktop_login as login
from app.core import net_env


def _account(aid=7):
    return {
        "id": aid, "alias": f"test-{aid}", "email": f"test-{aid}@example.org",
        "nlm_profile": f"isolated-{aid}", "enabled": 1,
    }


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("FLEET_DATA_DIR", str(data))
    monkeypatch.setenv("FLEET_DB_PATH", str(data / "test.db"))
    monkeypatch.setenv("FLEET_DISABLE_WORKERS", "1")
    monkeypatch.setenv("NOTEBOOKLM_HOME", str(data / "notebooklm"))
    monkeypatch.setattr(login, "_active", {})
    monkeypatch.setattr(login, "_status", {})
    monkeypatch.setattr(accounts, "_BG_OAUTH_TASKS", set())
    monkeypatch.setattr(official_api, "has_client_secret", lambda: True)
    monkeypatch.setattr(official_api, "check_oauth_status", lambda alias: "not_configured")
    monkeypatch.setattr(official.nlm_py_adapter, "check_local_auth", lambda profile: {"status": "unauthenticated"})
    monkeypatch.setattr(accounts, "fetch_one", AsyncMock(return_value=_account()))
    monkeypatch.setattr(official, "fetch_one", AsyncMock(return_value=_account()))
    monkeypatch.setattr(accounts, "execute", AsyncMock())
    settings = {"official_api_project_id": "test-project", "official_api_enabled": "true"}
    for api in (accounts, official):
        monkeypatch.setattr(api, "get_settings_map", AsyncMock(return_value=settings))
    # Even a routing regression must not invoke a browser, a real OAuth callback or the network.
    fail = Mock(side_effect=AssertionError("外部接口未隔离"))
    monkeypatch.setattr(official_api, "start_oauth_flow_for_account", fail)
    for adapter in (official_api, official.nlm_py_adapter):
        for method in ("list_notebooks", "list_sources"):
            monkeypatch.setattr(adapter, method, fail)
    monkeypatch.setattr(login.nlm_py_adapter, "poll_account_usage", fail)
    monkeypatch.setattr(login, "record_usage", fail)
    monkeypatch.setattr(login, "subprocess", SimpleNamespace(Popen=fail, DEVNULL=-3))
    return data


@pytest.fixture
def client(isolated):
    # Mount only these routes. Do not launch the application scheduler or background workers.
    app = FastAPI()
    app.include_router(accounts.router)
    app.include_router(official.router)
    app.state.bound_port = 8766
    with TestClient(app, base_url="http://127.0.0.1:8766") as session:
        yield session


@pytest.mark.parametrize("request_kind", ["oauth", "oauth-redirect"])
def test_oauth_uses_bound_instance_and_hint(client, monkeypatch, request_kind):
    saved = threading.Event()

    async def save(query, args):
        assert "official_oauth_status = 'ok'" in query and args == (7,)
        saved.set()

    start = Mock(return_value=("https://accounts.google.com/test-only", 12345, lambda: None))
    monkeypatch.setattr(accounts, "execute", save)
    monkeypatch.setattr(official_api, "start_oauth_flow_for_account", start)
    path = f"/api/accounts/7/{request_kind}"
    result = client.request("POST" if request_kind == "oauth" else "GET", path, follow_redirects=False)
    if request_kind == "oauth":
        assert result.status_code == 200 and result.json()["callback_port"] == 12345
    else:
        assert result.status_code == 302
        assert result.headers["location"] == "https://accounts.google.com/test-only"
        assert "no-store" in result.headers["cache-control"]
    assert start.call_count == 1
    assert start.call_args.args[0] == "test-7"
    assert start.call_args.kwargs["return_port"] == 8766
    assert start.call_args.kwargs["login_hint"] == "test-7@example.org"
    assert saved.wait(3), "未收到授权成功状态"


@pytest.mark.parametrize("query", ["code=offline-test", "error=access_denied"])
def test_callback_stays_on_original_loopback_and_never_echoes_query(query):
    cb = official_api._OAuthCallbackWSGIApp("<account>", return_port=8771)
    env = {}
    setup_testing_defaults(env)
    env.update(HTTP_HOST="localhost:14000", QUERY_STRING=query, PATH_INFO="/")
    body = b"".join(cb(env, lambda *args: None)).decode()
    assert "http://127.0.0.1:8771/?tab=panelLedger" in body and ":8765" not in body
    assert "&lt;account&gt;" in body and "<account>" not in body
    assert "noreferrer" in body and query not in body
    assert ("未完成" in body) == query.startswith("error=")


@pytest.mark.parametrize("verb,path", [
    ("GET", "oauth-redirect"), ("POST", "oauth"),
    ("GET", "desktop-login"), ("POST", "desktop-login"),
])
def test_cross_origin_page_cannot_start_or_poll_login(client, verb, path):
    result = client.request(verb, f"/api/accounts/7/{path}", headers={"Origin": "https://example.org"},
                            json={} if verb == "POST" else None, follow_redirects=False)
    assert result.status_code == 403


@pytest.mark.parametrize("channel", ["official_rest", "notebooklm_py"])
def test_readonly_routes_dispatch_only_the_verified_desktop_channel(client, monkeypatch, channel):
    if channel == "official_rest":
        adapter = official_api
        monkeypatch.setattr(adapter, "check_oauth_status", lambda alias: "ok")
    else:
        adapter = official.nlm_py_adapter
        monkeypatch.setattr(adapter, "check_local_auth", lambda profile: {"status": "ok"})
    books = AsyncMock(return_value=[{"id": "one"}])
    sources = AsyncMock(return_value=[{"id": "paper"}])
    monkeypatch.setattr(adapter, "list_notebooks", books)
    monkeypatch.setattr(adapter, "list_sources", sources)
    params = {"account_id": 7, "channel": channel}
    r = client.get("/api/official/notebooks", params=params)
    assert r.status_code == 200 and r.json() == {"channel_used": channel, "notebooks": [{"id": "one"}]}
    r = client.get("/api/official/sources", params={**params, "notebook_id": "one"})
    assert r.status_code == 200 and r.json() == {"channel_used": channel, "sources": [{"id": "paper"}]}
    for op in (books, sources):
        assert op.await_count == 1
        assert op.await_args.args[0] == ("test-7" if channel == "official_rest" else "isolated-7")
    assert "one" in sources.await_args.args
    accounts.execute.assert_not_awaited()


def test_readonly_quota_never_authorizes_an_unlinked_channel(client, monkeypatch):
    config = {"official_api_project_id": "test-project", "quota_reference_port": "8765",
              "quota_reference_account_ids": "7"}
    monkeypatch.setattr(official, "get_settings_map", AsyncMock(return_value=config))
    for channel in ("official_rest", "notebooklm_py"):
        assert client.get("/api/official/notebooks", params={"account_id": 7, "channel": channel}).status_code == 400
    monkeypatch.setattr(official_api, "check_oauth_status", lambda alias: "ok")
    assert client.get("/api/official/notebooks", params={"account_id": 7, "channel": "notebooklm_py"}).status_code == 400


@pytest.mark.parametrize("bad", ["", "../profile", "x\\profile", "with spaces", "--browser", "a" * 97])
def test_profile_argument_is_a_name_not_a_path_or_flag(bad):
    with pytest.raises(HTTPException) as caught:
        login.login_command(bad, "edge")
    assert caught.value.status_code == 422


def test_frozen_and_source_login_use_the_same_sdk_cli(monkeypatch, isolated):
    monkeypatch.setattr(net_env, "configure_network", lambda: None)
    monkeypatch.setattr(desktop_launcher, "is_frozen", lambda: False)
    entry = Mock(return_value=0)
    cli = SimpleNamespace(cli=SimpleNamespace(main=entry))
    monkeypatch.setitem(sys.modules, "notebooklm.notebooklm_cli", cli)
    for browser, expected in (("edge", "msedge"), ("chrome", "chrome")):
        monkeypatch.setattr(login, "is_frozen", lambda: False)
        dev = login.login_command("fleet-7", browser)
        monkeypatch.setattr(login, "is_frozen", lambda: True)
        frozen = login.login_command("fleet-7", browser)
        assert frozen == [sys.executable, "--nlm-login", "fleet-7", expected]
        assert desktop_launcher.main(frozen[1:]) == 0
        args = entry.call_args.kwargs["args"]
        assert args == dev[3:] == ["-p", "fleet-7", "login", "--browser", expected, "--browser-timeout", "900"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 桌面版专用的独立 D 盘路径")
def test_login_rejects_alternate_home_before_launch(isolated, monkeypatch):
    monkeypatch.setenv("NOTEBOOKLM_HOME", str(isolated.parent / "other"))
    with pytest.raises(HTTPException) as caught:
        login._login_context("test-one")
    assert caught.value.status_code == 409
    login.subprocess.Popen.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 桌面版专用的独立 D 盘路径")
def test_login_uses_d_only_and_reentrant_launch_is_isolated(isolated, monkeypatch):
    assert isolated.drive.casefold() == "d:"
    monkeypatch.setenv("NOTEBOOKLM_AUTH_JSON", "not-an-account")
    monkeypatch.setenv("NOTEBOOKLM_PROFILE", "unrelated")
    child = SimpleNamespace(returncode=1, poll=lambda: 1)
    popen = Mock(return_value=child)
    monkeypatch.setattr(login.subprocess, "Popen", popen)

    async def find(query, params):
        return _account(params[0])

    monkeypatch.setattr(login, "fetch_one", find)

    async def check():
        assert (await login.start(7, "edge"))["state"] == "waiting"
        assert (await login.start(7, "edge"))["state"] == "waiting"
        with pytest.raises(HTTPException) as caught:
            await login.start(8, "chrome")
        assert caught.value.status_code == 409 and popen.call_count == 1
        assert login.status(8)["state"] == "idle"
        options = popen.call_args.kwargs
        env = options["env"]
        assert "NOTEBOOKLM_AUTH_JSON" not in env and "NOTEBOOKLM_PROFILE" not in env
        assert Path(env["NOTEBOOKLM_HOME"]) == isolated / "notebooklm"
        assert Path(env["TEMP"]) == Path(env["TMP"]) == options["cwd"]
        assert options["cwd"].resolve().is_relative_to(isolated.resolve())
        assert (isolated / "notebooklm" / "profiles" / "isolated-7").is_dir()
        await login._active[7]
        assert login.status(7)["state"] == "error" and not login._active
        await login.start(8, "chrome")
        await login._active[8]
        assert popen.call_count == 2

    asyncio.run(check())


@pytest.mark.parametrize("outcome", ["correct", "other-email", "disabled", "network-error", "rejected"])
def test_login_only_marks_ready_after_identity_and_quota_check(isolated, monkeypatch, outcome):
    acct = _account()
    if outcome == "disabled":
        acct["enabled"] = 0
    monkeypatch.setattr(login, "fetch_one", AsyncMock(return_value=acct))
    usage = {"auth_status": "ok", "email": "TEST-7@example.org"}
    if outcome == "other-email":
        usage["email"] = "other@example.org"
    probe = AsyncMock(return_value=usage)
    if outcome == "network-error":
        probe.side_effect = RuntimeError("private-test-error")
    record = AsyncMock(return_value={"nlm_auth_status": "error" if outcome == "rejected" else "ok"})
    monkeypatch.setattr(login.nlm_py_adapter, "poll_account_usage", probe)
    monkeypatch.setattr(login, "record_usage", record)
    child = SimpleNamespace(returncode=0, poll=lambda: 0)
    asyncio.run(login._login(7, "test-7@example.org", "isolated-7", child))
    state = login.status(7)
    assert state["state"] == ("ready" if outcome == "correct" else "error")
    assert "private-test-error" not in state["message"] and "@" not in state["message"]
    assert login.status(8)["state"] == "idle"
    if outcome in ("correct", "rejected"):
        record.assert_awaited_once_with(7, usage)
    else:
        record.assert_not_awaited()
