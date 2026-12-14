"""启动器回归。仅使用临时工作区和本机回环，不打开图形窗口。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import runpy
import socket
import sys
from types import SimpleNamespace
import urllib.request

import pytest

import desktop_launcher as launcher
from app.core import net_env

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    for name in ("FLEET_ACCEPTANCE_ID", "FLEET_ACCEPTANCE_ROOT", "NOTEBOOKLM_AUTH_JSON", "NOTEBOOKLM_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    for key, value in {
        "FLEET_DATA_DIR": folder, "FLEET_DB_PATH": folder / "fleet.db", "FLEET_DISABLE_WORKERS": "1",
        "NOTEBOOKLM_HOME": folder / "notebooklm", "WORKSPACE_ROOT": tmp_path, "DEFAULT_MASTER_EMAIL": "",
        "DRIVE_HUB_ROOT": tmp_path / "hub", "DRIVE_LIBRARY_ROOT": tmp_path / "library",
        "COLAB_RELAY_CONFIG_PATH": tmp_path / "relay.json", "TEMP": tmp_path, "TMP": tmp_path,
    }.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.setattr(launcher.webbrowser, "open", lambda *_: pytest.fail("测试禁止打开浏览器"))
    return folder


@pytest.fixture
def accept(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "build"))
    return SimpleNamespace(**runpy.run_path(str(ROOT / "build/accept_windows.py")))


@pytest.mark.parametrize("frozen", [False, True])
def test_default_sdk_home_and_explicit_override(isolated, monkeypatch, frozen):
    monkeypatch.setattr(launcher, "is_frozen", lambda: frozen)
    monkeypatch.delenv("NOTEBOOKLM_HOME")
    monkeypatch.setenv("NOTEBOOKLM_AUTH_JSON", "must-not-inherit")
    monkeypatch.setenv("NOTEBOOKLM_PROFILE", "external-override")
    launcher._configure_runtime()
    assert Path(os.environ["NOTEBOOKLM_HOME"]) == isolated / "notebooklm"
    assert "NOTEBOOKLM_AUTH_JSON" not in os.environ and "NOTEBOOKLM_PROFILE" not in os.environ
    other = isolated.parent / "sdk"
    monkeypatch.setenv("NOTEBOOKLM_HOME", str(other))
    launcher._configure_runtime()
    assert Path(os.environ["NOTEBOOKLM_HOME"]) == other
    with pytest.raises(ValueError):
        launcher._checked(Path("..") / "outside")


@pytest.mark.parametrize("host", ["0.0.0.0", "host.example", "::", "127.0.0.1:80", ""])
def test_forbid_nonlocal_hosts(host):
    with pytest.raises(ValueError):
        launcher._bind_loopback(0, host)


def test_busy_port_stops_before_worker_or_healthcheck(isolated, monkeypatch):
    monkeypatch.setattr(launcher, "_workspace_lock", lambda: pytest.fail("不应触及工作区"))
    monkeypatch.setattr(launcher, "_wait_for_health", lambda *args: pytest.fail("不能误报旧服务"))
    with launcher._bind_loopback(0) as used:
        used.listen()
        assert launcher._run_server_only(used.getsockname()[1], True) == 1
    assert not (isolated / "fleet.db").exists()


def test_workspace_and_database_locks_held_until_exit(isolated, monkeypatch):
    with launcher._workspace_lock():
        with pytest.raises(RuntimeError, match="已有服务"):
            with launcher._workspace_lock():
                pytest.fail("同工作区并发运行")
        monkeypatch.setenv("FLEET_DATA_DIR", str(isolated.parent / "second"))
        with pytest.raises(RuntimeError, match="已有服务"):
            with launcher._workspace_lock():
                pytest.fail("同数据库并发运行")
    with launcher._workspace_lock():
        assert not (isolated / "fleet.db").exists()


def test_legacy_runtime_preserved(isolated):
    with launcher._bind_loopback(0) as previous:
        previous.listen()
        marker = launcher._write_runtime_port(previous.getsockname()[1])
        old = marker.read_bytes()
        with pytest.raises(RuntimeError, match="原服务"):
            with launcher._workspace_lock():
                pytest.fail("不能覆盖旧台账")
        assert marker.read_bytes() == old
    with launcher._workspace_lock():
        pass


def test_prebound_server_and_real_empty_workspace(isolated, accept, monkeypatch):
    from app.main import app

    monkeypatch.setattr(app.state, "bound_port", None, raising=False)
    monkeypatch.setattr(app.state, "desktop_controller", None, raising=False)
    with launcher._backend(0, host="localhost") as (base, server, thread, active):
        assert server.started and thread.is_alive()
        record = launcher._runtime_port_file()
        state = json.loads(record.read_text("utf-8"))
        assert state["pid"] == os.getpid() and state["url"] == base + "/"
        assert base == "http://127.0.0.1:" + str(state["port"])
        assert (isolated / "fleet.db").is_file()
        item = accept.Desktop.__new__(accept.Desktop)
        item.url, item.port_file = base, record
        item.proc = SimpleNamespace(pid=os.getpid(), poll=lambda: None)
        item.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        item.knowledge()
        restored = []
        active.state.desktop_controller = SimpleNamespace(main_window=True, show_main_window=restored.append)
        assert launcher._activate_running_instance(knowledge=True)
        assert launcher._activate_running_instance(setup_browser=True)
        assert restored == ["/?tab=panelKnowledge", "/?tab=panelLedger&connect=1"]
    assert not thread.is_alive() and not record.exists()


def test_knowledge_launch_parameters(isolated, monkeypatch):
    calls = []
    monkeypatch.setattr(net_env, "configure_network", lambda: None)
    monkeypatch.setattr(launcher, "_run_desktop_gui", lambda *a, **kw: calls.append((a, kw)) or 0)
    monkeypatch.setattr(launcher, "_run_server_only", lambda *a, **kw: calls.append((a, kw)) or 0)
    assert launcher.main(["--knowledge"]) == 0
    assert launcher.main(["--knowledge", "--server-only", "--no-browser", "--port", "0"]) == 0
    assert launcher._landing(knowledge=True) == "/?tab=panelKnowledge"
    assert calls == [
        ((None,), {"setup_browser": False, "knowledge": True}),
        ((0, True), {"host": "127.0.0.1", "knowledge": True}),
    ]
    with pytest.raises(SystemExit):
        launcher.main(["--setup-browser", "--knowledge"])


@pytest.mark.skipif(os.name != "nt", reason="Windows 桌面互斥锁")
def test_acceptance_mutex_isolated_repeat_and_invalid_context(tmp_path, isolated, accept, monkeypatch):
    assert launcher._desktop_mutex_name(isolated) == launcher.MUTEX_NAME
    folder = tmp_path / "验收程序"
    launcher._checked(folder).mkdir()
    exe = launcher._checked(folder / accept.bundle.EXE)
    exe.touch()
    monkeypatch.delenv("FLEET_DB_PATH")
    env = accept.acceptance_environment(tmp_path, folder, isolated, {"FLEET_DISABLE_WORKERS": "1"})
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(launcher, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(os, "getppid", os.getpid)
    mutex = launcher._desktop_mutex_name(isolated)
    assert mutex.startswith(launcher.MUTEX_NAME + "-Verification-")
    activations = []
    monkeypatch.setattr(launcher, "_activate_running_instance", lambda *args: activations.append(args) or True)
    handle = launcher._acquire_single_instance_mutex()
    assert handle
    try:
        assert launcher._acquire_single_instance_mutex(knowledge=True) is False
        assert activations == [(False, True)]
    finally:
        launcher._release_mutex(handle)
    with pytest.raises(ValueError):
        launcher._desktop_mutex_name(tmp_path.parent)
    with pytest.raises(ValueError):
        launcher._desktop_mutex_name(tmp_path / "other")
    monkeypatch.setenv("FLEET_DISABLE_WORKERS", "0")
    with pytest.raises(ValueError):
        launcher._desktop_mutex_name(isolated)
    assert activations == [(False, True)]
