"""桌面发布约束，测试不依赖已有发布目录、登录账号或计划任务。"""
from __future__ import annotations

import importlib.util
import json
import tomllib
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import desktop_launcher
from app import __version__
from app.core import studio_window
from app.main import app

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("fleet_release", ROOT / "build" / "package_release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


def test_release_version_and_packaging_contract():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    packages = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))["package"]
    version = next(p["version"] for p in packages if p["name"] == project["name"])
    assert version == project["version"] == __version__ == desktop_launcher.__version__ == app.version
    assert f'$Version = "{version}"' in (ROOT / "scripts/build_windows.ps1").read_text("utf-8-sig")
    installer = (ROOT / "build/installer.iss").read_text("utf-8-sig")
    assert f'#define MyAppVersion "{version}"' in installer
    assert "ArchitecturesAllowed=x64compatible" in installer
    assert "Uninstallable=NormalInstall" in installer
    assert "CreateUninstallRegKey=NormalInstall" in installer
    assert 'Parameters: "--setup-browser"' in installer
    manifest = json.loads((ROOT / "browser_extension/manifest.json").read_text("utf-8"))
    assert manifest["version"] == release.EXTENSION_VERSION == "2.0.0"
    assert "*://*.google.com/*" in manifest["host_permissions"]
    assert "cookies" not in manifest["permissions"]
    resources = set(release.resources())
    for name in ("app/schema.sql", "scripts/install_autostart_task.ps1", "docs/WINDOWS_CLIENT.md",
                 "web/index.html", "web/static/webview-check.html", "browser_extension/background.js"):
        assert ROOT / name in resources
    for path in resources:
        assert path.is_file()
        release.check_member(path.relative_to(ROOT))


def test_reject_runtime_files_and_private_configuration():
    for name in ("deeper/.env", ".env.local", "FLEET.db", "sessions/fleet.db-wal",
                 "d/fleet.db-shm", "data/archive.fleetvault", "db.sqlite3",
                 "history/Storage_State.json", "OAuth_tokens/config.json", "secrets/client_secret.json",
                 "data/runtime_port.json", "chrome_profiles/Default/history", "webview_cache/state",
                 "webview_profiles/one/Local State", "bad/../file.txt", "keys/prod.key",
                 "client_secret_fleet.json", "data.sqlite-wal", "archive_storage_state.json",
                 "webview_check/Default/tabs", "studio_external/state", "keys/sign.p12",
                 "local.dist-info/direct_url.json", "local.dist-info/uv_cache.json"):
        with pytest.raises(RuntimeError):
            release.check_member(Path(name))


def test_portable_no_overwrite(tmp_path):
    stage = tmp_path / "isolated"
    stage.mkdir()
    guide = ROOT / "docs/WINDOWS_CLIENT.md"
    target = tmp_path / "portable.zip"
    release.portable(__version__, stage, target, [])
    digest = release.digest(target)
    with zipfile.ZipFile(target) as archive:
        prefix = f"NotebookLM-Fleet-v{__version__}-win64/"
        assert archive.read(prefix + "使用说明.txt") == guide.read_bytes()
        assert b"portable=1" in archive.read(prefix + "portable.flag")
        assert b"--setup-browser" in archive.read(prefix + "配置浏览器扩展.cmd")
        assert b"--server-only" in archive.read(prefix + "启动本地Web服务器.cmd")
        assert b"NotebookLM-Fleet.exe" in archive.read(prefix + "启动桌面应用.cmd")
    with pytest.raises(FileExistsError):
        release.portable(__version__, stage, target, [])
    assert release.digest(target) == digest


def test_desktop_browser_check_never_opens_from_web_only(tmp_path, monkeypatch):
    for key, value in {
        "FLEET_DATA_DIR": tmp_path, "FLEET_DB_PATH": tmp_path / "fleet.db",
        "FLEET_DISABLE_WORKERS": "1", "DRIVE_HUB_ROOT": tmp_path / "hub",
        "DRIVE_LIBRARY_ROOT": tmp_path / "lib", "WORKSPACE_ROOT": tmp_path,
        "DEFAULT_MASTER_EMAIL": "", "NOTEBOOKLM_HOME": tmp_path / "profiles",
    }.items():
        monkeypatch.setenv(key, str(value))
    with TestClient(app) as client:
        info = client.get("/api/system/info").json()
        assert info["app_version"] == __version__ and not info["tray_active"]
        assert not info["desktop_mode"] and info["studio_window_count"] == 0
        path = "/api/system/webview-test"
        result = client.get(path).json()
        assert not any(result[k] for k in ("available", "opened", "ready", "loaded"))
        assert client.post(path, json={}).status_code == 409
        assert client.post(path, headers={"Origin": "https://other.example"}).status_code == 403
        assert client.get("/static/webview-check.html").status_code == 200
        assert client.get("/api/accounts").status_code == 200
        assert client.post("/api/system/activate", json={"pid": 1}).status_code == 409
        assert client.post("/api/system/activate", json={"pid": 1, "setup_browser": "yes"}).status_code == 422
        assert client.post("/api/system/activate", headers={"Origin": "https://example.org"},
                           json={"pid": 1}).status_code == 403
        assert client.post("/api/system/open-window", json={"path": "/\\outside.example/"}).status_code == 400
        assert not (tmp_path / "webview_check").exists()


def test_edge_diagnostic_has_own_folder_and_does_not_download(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DATA_DIR", str(tmp_path))
    window = studio_window.StudioWindow(None, "edge-check", None, "https://notebook.google.com/", None)
    assert window.diagnostic and window.folder == tmp_path.resolve() / "webview_check"
    assert not (tmp_path / "webview_profiles").exists()
    from types import SimpleNamespace
    event = SimpleNamespace(Cancel=False)
    window._download(None, event)
    assert event.Cancel


def test_second_launch_discards_invalid_state(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DATA_DIR", str(tmp_path))
    state = tmp_path / "runtime_port.json"
    assert desktop_launcher._activate_running_instance() is False
    for value in (None, [], {}, {"port": 99999, "pid": 1}, {"port": True, "pid": 42},
                  {"port": 8765, "pid": 123, "url": "https://outside.example/"},
                  {"port": 8765, "pid": 123, "url": "http://127.0.0.1:8765/other"}):
        state.write_text(json.dumps(value), encoding="utf-8")
        assert desktop_launcher._activate_running_instance(True) is False
