"""Tests for Windows runtime helpers, frozen-path safety, BaiduPan adapter, and Cloud Bridge."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.baidupan_adapter import (
    BaiduAuthManager,
    BaiduPanError,
    PanFileItem,
    baidu_client,
)
from app.api.workspace import is_sensitive_path
from app.core.cloud_bridge import CloudBridgeEngine, cloud_bridge_engine
from app.core.win_runtime import (
    detect_google_drive_mounts,
    find_available_port,
    get_default_data_dir,
    get_default_drive_paths,
    sanitize_windows_filename,
)
from app.db import fetch_all, init_db
from app.main import app


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    data_dir = tmp_path / "data"
    db_file = data_dir / "test_bridge.db"
    hub_dir = tmp_path / "DriveHub"
    lib_dir = tmp_path / "DriveLib"
    ws_dir = tmp_path / "Workspace"
    ws_dir.mkdir(parents=True)
    lib_dir.mkdir(parents=True)
    hub_dir.mkdir(parents=True)
    (lib_dir / "资料库").mkdir(parents=True)
    (lib_dir / "资料库" / "study_note.md").write_text("# Study Note\nOK", encoding="utf-8")

    monkeypatch.setenv("FLEET_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FLEET_DB_PATH", str(db_file))
    monkeypatch.setenv("FLEET_DISABLE_WORKERS", "1")
    monkeypatch.setenv("DEFAULT_MASTER_EMAIL", "ultra-1@example.com")
    monkeypatch.setenv("WORKSPACE_ROOT", str(ws_dir))
    monkeypatch.setenv("DRIVE_HUB_ROOT", str(hub_dir))
    monkeypatch.setenv("DRIVE_LIBRARY_ROOT", str(lib_dir))
    return {"data": data_dir, "db": db_file, "hub": hub_dir, "lib": lib_dir, "ws": ws_dir}


def test_win_runtime_paths_sanitization_and_ports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert sanitize_windows_filename("CON") == "_CON"
    assert sanitize_windows_filename("nul.txt") == "_nul.txt"
    assert sanitize_windows_filename('a<b:c/d\\e|f?g*h.md') == "a_b_c_d_e_f_g_h.md"
    long_pdf = sanitize_windows_filename("x" * 180 + ".pdf", max_len=60)
    assert len(long_pdf) <= 60 and long_pdf.endswith(".pdf")

    # Test frozen portable vs LocalAppData resolution
    fake_exe_dir = tmp_path / "PortableApp"
    fake_exe_dir.mkdir(parents=True)
    (fake_exe_dir / "portable.flag").write_text("1", encoding="utf-8")
    monkeypatch.delenv("FLEET_DATA_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe_dir / "NotebookLM-Fleet.exe"))
    assert get_default_data_dir() == fake_exe_dir / "data"

    (fake_exe_dir / "portable.flag").unlink()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    assert get_default_data_dir() == (tmp_path / "LocalAppData" / "NotebookLM-Fleet" / "data")

    # Sensitive credential exclusion covers baidupan_auth.json and runtime_port.json
    assert is_sensitive_path(tmp_path / "baidupan_auth.json")
    assert is_sensitive_path(tmp_path / "runtime_port.json")
    assert not is_sensitive_path(tmp_path / "report.md")

    # Google Drive default fallback never crashes or hardcodes drive letter
    mounts = detect_google_drive_mounts()
    assert isinstance(mounts, list)
    lib_p, hub_p = get_default_drive_paths(tmp_path / "custom_data")
    assert "Drive_Library" in lib_p or "Drive" in lib_p or "云端硬盘" in lib_p
    assert hub_p.endswith("NLM_Hub")

    # find_available_port skips an occupied socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        busy_port = s.getsockname()[1]
        if busy_port < 65500:
            free_port = find_available_port(busy_port, busy_port + 20)
            assert free_port != busy_port


def test_baidu_auth_manager_curl_cookie_cdp_and_logout(tmp_path: Path) -> None:
    auth_file = tmp_path / "baidupan_auth.json"
    mgr = BaiduAuthManager(auth_file=auth_file)
    assert not mgr.status_summary()["authenticated"]

    # Chrome bash Copy as cURL
    curl_bash = (
        "curl 'https://pan.baidu.com/api/list' \\\n"
        "  -H 'accept: application/json' \\\n"
        "  -b 'BDUSS=test_bduss_12345; STOKEN=test_stoken_67890; BAIDUID=xyz'"
    )
    st = mgr.import_cookie_string(curl_bash)
    assert st.is_authenticated
    assert st.cookies["BDUSS"] == "test_bduss_12345"
    assert st.cookies["STOKEN"] == "test_stoken_67890"

    # Bare BDUSS + separate stoken
    st2 = mgr.import_cookie_string("bare_bduss_token_999", stoken="bare_st_111")
    assert st2.cookies["BDUSS"] == "bare_bduss_token_999"
    assert st2.cookies["STOKEN"] == "bare_st_111"

    # CDP cookies filter .baidu.com only
    st3 = mgr.import_cdp_cookies(
        [
            {"name": "SID", "value": "google_ignore", "domain": ".google.com"},
            {"name": "BDUSS", "value": "cdp_bduss_777", "domain": ".baidu.com"},
            {"name": "STOKEN", "value": "cdp_stoken_888", "domain": "pan.baidu.com"},
        ]
    )
    assert st3.cookies["BDUSS"] == "cdp_bduss_777"
    assert "SID" not in st3.cookies

    # OpenAPI token mode
    st4 = mgr.set_openapi_token("open_acc_token", refresh_token="open_ref_token", expires_in=3600)
    assert st4.mode == "openapi" and st4.is_authenticated

    mgr.clear()
    assert not mgr.status_summary()["authenticated"]
    assert not auth_file.exists()


class _FakeBaiduPanClient:
    def __init__(self) -> None:
        self.created_dirs: list[str] = []
        self.uploaded: list[tuple[str, str, int]] = []
        self.deleted: list[str] = []
        self.existing_remote_files: dict[str, dict[str, int]] = {}
        self.fail_next_download = False

    async def walk_files(self, path: str) -> list[PanFileItem]:
        if path == "/课程资料":
            return [
                PanFileItem(fs_id=101, path="/课程资料/week1/讲义.md", server_filename="讲义.md", size=11, isdir=False),
                PanFileItem(fs_id=102, path="/课程资料/CON.txt", server_filename="CON.txt", size=9, isdir=False),
            ]
        raise BaiduPanError(f"路径不存在: {path}", errno=-9)

    async def download_file(
        self,
        remote_path: str,
        dest_path: str | Path,
        *,
        fs_id: int | None = None,
        expected_size: int | None = None,
        progress_cb: Any = None,
        cancel_check: Any = None,
    ) -> dict[str, Any]:
        if self.fail_next_download:
            self.fail_next_download = False
            raise BaiduPanError("模拟网络超时")
        payload = f"content:{remote_path}".encode("utf-8")
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload[:expected_size] if expected_size else payload)
        if progress_cb:
            await progress_cb(dest.stat().st_size, dest.stat().st_size)
        return {"remote_path": remote_path, "local_path": str(dest), "bytes": dest.stat().st_size}

    async def create_directory(self, path: str) -> dict[str, Any]:
        self.created_dirs.append(path)
        return {"errno": 0}

    async def list_all_files(self, path: str = "/") -> list[PanFileItem]:
        files = self.existing_remote_files.get(path, {})
        return [
            PanFileItem(fs_id=i + 1, path=p, server_filename=Path(p).name, size=sz, isdir=False)
            for i, (p, sz) in enumerate(files.items())
        ]

    async def upload_file(
        self,
        local_path: str | Path,
        remote_path: str,
        *,
        progress_cb: Any = None,
        cancel_check: Any = None,
    ) -> dict[str, Any]:
        src = Path(local_path)
        sz = src.stat().st_size
        self.uploaded.append((str(src), remote_path, sz))
        parent = "/" + "/".join(remote_path.strip("/").split("/")[:-1])
        self.existing_remote_files.setdefault(parent or "/", {})[remote_path] = sz
        if progress_cb:
            await progress_cb(sz, sz)
        return {"errno": 0, "path": remote_path}

    async def delete_files(self, paths: list[str]) -> dict[str, Any]:
        self.deleted.extend(paths)
        return {"errno": 0}


def test_cloud_bridge_bidirectional_and_auto_ingest(isolated_env: dict[str, Path]) -> None:
    async def _run() -> None:
        await init_db()
        from app.db import execute

        topic_id = await execute(
            "INSERT INTO topics (name, drive_folder_path) VALUES (?, ?)",
            ("网盘联动专题", str(isolated_env["hub"] / "02_Topics" / "网盘联动专题")),
        )
        fake_client = _FakeBaiduPanClient()
        engine = CloudBridgeEngine(client=fake_client)  # type: ignore[arg-type]

        # 1. Baidu -> Google Drive + auto ingest into topic
        job = await engine.create_baidu_to_gdrive_job(
            source_paths=["/课程资料"],
            gdrive_subdir="百度同步测试",
            preserve_tree=True,
            skip_existing=True,
            auto_ingest_topic_id=topic_id,
            wait=True,
        )
        assert job["status"] == "completed"
        assert job["completed_files"] == 2
        assert (isolated_env["lib"] / "百度同步测试" / "课程资料" / "week1" / "讲义.md").exists()
        assert (isolated_env["lib"] / "百度同步测试" / "课程资料" / "_CON.txt").exists()

        queued_tasks = await fetch_all("SELECT * FROM tasks WHERE topic_id = ?", (topic_id,))
        assert len(queued_tasks) == 2
        assert all(t["task_type"] == "ingest_file" for t in queued_tasks)

        # 2. Second run skips existing matching-size files
        job2 = await engine.create_baidu_to_gdrive_job(
            source_paths=["/课程资料"],
            gdrive_subdir="百度同步测试",
            preserve_tree=True,
            skip_existing=True,
            wait=True,
        )
        assert job2["status"] == "completed"
        assert job2["skipped_files"] == 2
        assert job2["completed_files"] == 0

        # 3. Retry failed item recovers cleanly
        fake_client.fail_next_download = True
        job_fail = await engine.create_baidu_to_gdrive_job(
            source_paths=["/课程资料"],
            gdrive_subdir="百度重试测试",
            preserve_tree=True,
            skip_existing=True,
            wait=True,
        )
        assert job_fail["status"] == "partial_failed"
        retried_done = await engine.retry_failed(job_fail["job_id"], wait=True)
        assert retried_done["status"] == "completed"
        assert retried_done["completed_files"] == 1
        assert (isolated_env["lib"] / "百度重试测试" / "课程资料" / "week1" / "讲义.md").exists()

        # 4. Google Drive -> Baidu Netdisk reverse sync + incremental skip
        rev_job = await engine.create_gdrive_to_baidu_job(
            local_paths=[str(isolated_env["lib"] / "资料库")],
            baidu_target_dir="/NotebookLM_反向同步",
            preserve_tree=True,
            skip_existing=True,
            wait=True,
        )
        assert rev_job["status"] == "completed"
        assert rev_job["completed_files"] == 1
        assert len(fake_client.uploaded) == 1
        assert fake_client.uploaded[0][1] == "/NotebookLM_反向同步/资料库/study_note.md"

        rev_job2 = await engine.create_gdrive_to_baidu_job(
            local_paths=[str(isolated_env["lib"] / "资料库")],
            baidu_target_dir="/NotebookLM_反向同步",
            preserve_tree=True,
            skip_existing=True,
            wait=True,
        )
        assert rev_job2["status"] == "completed"
        assert rev_job2["skipped_files"] == 1

        # 5. Reverse sync must reject credential files
        secret_file = isolated_env["data"] / "baidupan_auth.json"
        secret_file.write_text('{"cookies":{"BDUSS":"secret"}}', encoding="utf-8")
        with pytest.raises(PermissionError):
            await engine.create_gdrive_to_baidu_job(
                local_paths=[str(secret_file)],
                baidu_target_dir="/leak_test",
                wait=True,
            )

    asyncio.run(_run())


def test_bridge_and_system_routes_e2e(
    isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_client = _FakeBaiduPanClient()
    monkeypatch.setattr(cloud_bridge_engine, "client", fake_client)

    with TestClient(app) as client:
        r_sys = client.get("/api/system/info")
        assert r_sys.status_code == 200
        sys_data = r_sys.json()
        assert sys_data["app_version"] == app.version
        assert sys_data["desktop_mode"] is False

        r_win_bad = client.post("/api/system/open-window", json={"path": "//evil.example.com"})
        assert r_win_bad.status_code == 400

        r_win_ok = client.post("/api/system/open-window", json={"path": "/notebooks/1"})
        assert r_win_ok.status_code == 200
        assert r_win_ok.json()["opened_native"] is False

        # Reveal blocks credential files and outside paths
        secret_p = isolated_env["data"] / "baidupan_auth.json"
        secret_p.write_text("{}", encoding="utf-8")
        r_rev_sec = client.post("/api/system/reveal-path", json={"path": str(secret_p)})
        assert r_rev_sec.status_code == 403

        r_br_status = client.get("/api/bridge/status?live_check=false")
        assert r_br_status.status_code == 200
        assert "baidu" in r_br_status.json() and "gdrive" in r_br_status.json()

        r_browse = client.get("/api/bridge/gdrive/browse?root=drive_library&subpath=资料库")
        assert r_browse.status_code == 200
        names = [e["name"] for e in r_browse.json()["entries"]]
        assert "study_note.md" in names

        r_upload = client.post(
            "/api/bridge/jobs/gdrive-to-baidu",
            json={
                "local_paths": [str(isolated_env["lib"] / "资料库" / "study_note.md")],
                "baidu_target_dir": "/WebRouteUpload",
                "preserve_tree": False,
                "skip_existing": True,
            },
        )
        assert r_upload.status_code == 200
        jid = r_upload.json()["job_id"]

        r_jobs = client.get("/api/bridge/jobs")
        assert r_jobs.status_code == 200
        assert any(j["job_id"] == jid for j in r_jobs.json()["jobs"])


def test_desktop_isolation_cmd_login_and_persistence(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.adapters import browser_takeover, nlm_py_adapter
    from app.core.quota_poller import poll_one_account
    from app.core.win_runtime import get_current_desktop_name, is_interactive_desktop

    nlm_home = isolated_env["data"] / "nlm_home"
    monkeypatch.setenv("NOTEBOOKLM_HOME", str(nlm_home))

    assert isinstance(get_current_desktop_name(), str)
    assert isinstance(is_interactive_desktop(), bool)

    # URL validation + Google AccountChooser construction
    g_url = browser_takeover.build_google_login_url("worker@gmail.com", "https://notebook.google.com/")
    assert g_url.startswith("https://accounts.google.com/AccountChooser?")
    assert "Email=worker%40gmail.com" in g_url
    assert browser_takeover.build_google_login_url(None, "https://pan.baidu.com/disk/main") == "https://pan.baidu.com/disk/main"
    with pytest.raises(ValueError):
        browser_takeover.build_google_login_url(None, "file:///C:/Windows/System32/calc.exe")
    with pytest.raises(ValueError):
        browser_takeover.build_google_login_url(None, "--gpu-launcher=evil")

    # Isolated desktop refusal: never spawns hidden browser
    spawned: list[Any] = []
    monkeypatch.setattr(browser_takeover, "find_browser_executable", lambda b="chrome": ("chrome", Path(sys.executable)))
    monkeypatch.setattr(browser_takeover, "is_interactive_desktop", lambda: False)
    monkeypatch.setattr(browser_takeover, "get_current_desktop_name", lambda: "exebox-TEST")
    monkeypatch.setattr(browser_takeover, "_get_cdp_browser_info", lambda _port: None)
    monkeypatch.setattr(
        browser_takeover,
        "_launch_visible_windows",
        lambda exe, args: spawned.append((exe, args)) or (True, 123),
    )

    iso_res = browser_takeover.open_account_browser(
        "ultra-test",
        isolated_env["data"] / "chrome_profiles" / "ultra-test",
        9255,
        url=g_url,
        browser="chrome",
    )
    assert spawned == []
    assert iso_res["launched"] is False
    assert iso_res["desktop_isolated"] is True
    assert iso_res["desktop_name"] == "exebox-TEST"
    assert iso_res["cdp_ready"] is False
    assert "--remote-debugging-port=9255" in iso_res["manual_cmd"]

    # Generated .cmd login script must use CRLF, UTF-8 (no BOM) and sanitize dangerous chars
    cmd_text = browser_takeover.generate_windows_login_cmd_script(
        alias='acct&|<>^"',
        chrome_profile_dir=isolated_env["data"] / "chrome_profiles" / "ultra-test",
        cdp_port=9255,
        url=g_url,
        browser="chrome",
        api_capture_url="http://127.0.0.1:8765/api/accounts/1/capture-cdp",
    )
    assert cmd_text.startswith("@echo off\r\nchcp 65001 >nul\r\n")
    assert "\xef\xbb\xbf" not in cmd_text
    assert "AccountChooser" in cmd_text
    assert "http://127.0.0.1:8765/api/accounts/1/capture-cdp" in cmd_text

    # Persistence detection: short_term (OSID only) vs long_term (accounts.google.com LSID)
    short_cookies = [
        {"name": "SID", "value": "sid-val", "domain": ".google.com", "path": "/"},
        {"name": "__Secure-1PSIDTS", "value": "ts-val", "domain": ".google.com", "path": "/"},
        {"name": "OSID", "value": "osid-val", "domain": "notebook.google.com", "path": "/"},
    ]
    res_short = nlm_py_adapter.import_cookies_into_profile("prof_short", short_cookies, email="short@gmail.com", authuser=0)
    assert res_short["persistence_level"] == "short_term"
    assert nlm_py_adapter.check_local_auth("prof_short")["persistence_level"] == "short_term"

    long_cookies = short_cookies + [
        {"name": "LSID", "value": "lsid-val", "domain": "accounts.google.com", "path": "/"},
        {"name": "APISID", "value": "api-val", "domain": ".google.com", "path": "/"},
        {"name": "SAPISID", "value": "sapi-val", "domain": ".google.com", "path": "/"},
    ]
    res_long = nlm_py_adapter.import_cookies_into_profile("prof_long", long_cookies, email="long@gmail.com", authuser=0)
    assert res_long["has_lsid"] is True
    assert res_long["persistence_level"] == "long_term"
    assert nlm_py_adapter.check_local_auth("prof_long")["persistence_level"] == "long_term"

    # Web routes for system info, .cmd script download, CMD launch, and silent refresh
    with TestClient(app) as client:
        r_sys = client.get("/api/system/info")
        assert r_sys.status_code == 200
        assert r_sys.json()["app_version"] == app.version
        assert "interactive_desktop" in r_sys.json()

        r_acct = client.post(
            "/api/accounts",
            json={"alias": "ultra-cmd", "email": "worker@gmail.com", "tier": "ultra"},
        )
        assert r_acct.status_code == 200
        acct_id = r_acct.json()["account"]["id"]

        r_cmd_dl = client.get(f"/api/accounts/{acct_id}/login-script.cmd?browser=chrome")
        assert r_cmd_dl.status_code == 200
        assert r_cmd_dl.text.startswith("@echo off")
        assert "Email=worker%%40gmail.com&continue=https%%3A%%2F%%2Fnotebook.google.com%%2F" in r_cmd_dl.text

        r_cmd_launch = client.post(
            f"/api/accounts/{acct_id}/launch-cmd-login",
            json={"url": "https://notebook.google.com/", "browser": "chrome"},
        )
        assert r_cmd_launch.status_code == 200
        assert r_cmd_launch.json()["desktop_isolated"] is True
        assert "login-script.cmd" in r_cmd_launch.json()["script_download_url"]

        r_br_dl = client.get("/api/bridge/auth/login-script.cmd?browser=chrome")
        assert r_br_dl.status_code == 200
        assert "pan.baidu.com" in r_br_dl.text

        # Test auto self-healing + transient error preservation in poll_one_account
        nlm_py_adapter.import_cookies_into_profile("ultra-cmd", short_cookies, email="worker@gmail.com", authuser=0)

        async def _fake_refresh(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {
                "refreshed": True,
                "cookies": long_cookies,
                "source": "headless_chrome",
                "final_url": "https://notebook.google.com/",
            }

        monkeypatch.setattr(browser_takeover, "silent_refresh_cookies_from_profile", _fake_refresh)

        poll_calls = {"n": 0}

        class _HealAdapter:
            check_local_auth = staticmethod(nlm_py_adapter.check_local_auth)
            import_cookies_into_profile = staticmethod(nlm_py_adapter.import_cookies_into_profile)

            @staticmethod
            async def poll_account_usage(_profile: str) -> dict[str, Any]:
                poll_calls["n"] += 1
                if poll_calls["n"] == 1:
                    return {"auth_status": "expired", "status": "error", "error_msg": "Authentication expired"}
                if poll_calls["n"] == 2:
                    return {
                        "auth_status": "ok",
                        "status": "ready",
                        "five_hour_used_pct": 10.0,
                        "five_hour_remaining_pct": 90.0,
                        "weekly_used_pct": 5.0,
                        "weekly_remaining_pct": 95.0,
                        "actions": [],
                    }
                return {"auth_status": "error", "status": "error", "error_msg": "Temporary RPC 503 timeout"}

        healed = asyncio.run(poll_one_account(acct_id, adapter=_HealAdapter()))
        assert healed["nlm_auth_status"] == "ok"
        assert healed["session_refreshed"] is True
        assert nlm_py_adapter.check_local_auth("ultra-cmd")["persistence_level"] == "long_term"

        # Transient error when healthy must preserve nlm_auth_status='ok'
        transient = asyncio.run(poll_one_account(acct_id, adapter=_HealAdapter(), auto_refresh=False))
        assert transient["nlm_auth_status"] == "ok"

        async def _ok_usage(_profile: str) -> dict[str, Any]:
            return {
                "auth_status": "ok",
                "status": "ready",
                "five_hour_used_pct": 12.0,
                "five_hour_remaining_pct": 88.0,
                "weekly_used_pct": 4.0,
                "weekly_remaining_pct": 96.0,
                "actions": [],
            }

        monkeypatch.setattr(nlm_py_adapter, "poll_account_usage", _ok_usage)
        r_ref = client.post(f"/api/accounts/{acct_id}/refresh-session")
        assert r_ref.status_code == 200
        assert r_ref.json()["ok"] is True
        assert r_ref.json()["refreshed"] is True
        assert r_ref.json()["saved"]["has_lsid"] is True


def test_p1_coupling_fallback_and_strict_generate_payload(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.adapters.router import CapabilityRouter
    from app.core.coupling import ensure_topic_notebook_for_account
    from app.db import execute, fetch_one

    async def _case() -> None:
        await init_db()
        m_id = await execute(
            "INSERT INTO accounts (alias, email, tier, nlm_profile, chrome_profile_dir, nlm_auth_status, is_hub_master) VALUES ('master', 'master@gmail.com', 'ultra', 'master', 'prof-master', 'ok', 1)"
        )
        w_id = await execute(
            "INSERT INTO accounts (alias, email, tier, nlm_profile, chrome_profile_dir, nlm_auth_status) VALUES ('worker', 'worker@gmail.com', 'pro', 'worker', 'prof-worker', 'ok')"
        )
        t_dir = isolated_env["hub"] / "02_Topics" / "CouplingFallback"
        (t_dir / "Sources").mkdir(parents=True, exist_ok=True)
        topic_id = await execute(
            "INSERT INTO topics (name, drive_folder_path, coupling_mode) VALUES ('CouplingFallback', ?, 'shared_with_drive_fallback')",
            (str(t_dir),),
        )
        await execute(
            "INSERT INTO notebooks (topic_id, account_id, remote_notebook_id, title, is_master, source_count) VALUES (?, ?, 'nb-master-1', 'CouplingFallback', 1, 1)",
            (topic_id, m_id),
        )
        topic = await fetch_one("SELECT * FROM topics WHERE id = ?", (topic_id,))
        worker = await fetch_one("SELECT * FROM accounts WHERE id = ?", (w_id,))
        assert topic is not None and worker is not None

        class _StubRouter:
            async def share_editor(self, *_args: Any, **_kwargs: Any) -> None:
                raise RuntimeError("Share RPC rejected")

            async def create_notebook(self, _acct: dict[str, Any], title: str) -> tuple[dict[str, Any], str]:
                return {"id": "nb-mirror-1", "title": title}, "notebooklm_py"

            async def ingest_file(self, *_args: Any, **_kwargs: Any) -> None:
                return None

        nb_row, remote_id, is_shared = await ensure_topic_notebook_for_account(
            topic, worker, _StubRouter()  # type: ignore[arg-type]
        )
        assert is_shared is False
        assert remote_id == "nb-mirror-1"
        assert nb_row["account_id"] == w_id

    asyncio.run(_case())

    with TestClient(app) as client:
        r_acct = client.post(
            "/api/accounts",
            json={"alias": "strict-acct", "email": "strict@gmail.com", "tier": "ultra"},
        )
        aid = r_acct.json()["account"]["id"]
        # This payload test requires an online account. Verify auth rejection separately.
        asyncio.run(execute("UPDATE accounts SET nlm_auth_status = 'ok' WHERE id = ?", (aid,)))
        from unittest.mock import AsyncMock
        monkeypatch.setattr("app.api.inventory.run_scheduler_tick", AsyncMock(return_value=0))
        nb_id = asyncio.run(
            execute(
                "INSERT INTO notebooks (account_id, remote_notebook_id, title, role, source_count) VALUES (?, 'remote-strict-1', 'Strict Test NB', 'owner', 1)",
                (aid,),
            )
        )
        r_gen = client.post(
            f"/api/notebooks/{nb_id}/generate",
            json={"actions": ["report"], "language": "zh"},
        )
        assert r_gen.status_code == 200
        task_id = r_gen.json()["task_ids"][0]
        row = asyncio.run(fetch_one("SELECT payload_json FROM tasks WHERE id = ?", (task_id,)))
        assert row is not None
        payload = json.loads(row["payload_json"])
        assert payload["strict_account"] is True


def test_workspace_rich_preview_raw_and_studio_kind_filter(isolated_env: dict[str, Path]) -> None:
    from app.db import execute

    ws = isolated_env["ws"]
    (ws / "guide.md").write_text("# 标题\n\n- 要点 1\n", encoding="utf-8")
    (ws / "sample.html").write_text("<script>alert(1)</script>", encoding="utf-8")
    (ws / "pixel.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    (ws / ".env").write_text("SECRET_KEY=topsecret", encoding="utf-8")

    with TestClient(app) as client:
        # 1. Markdown preview + raw_url
        r_md = client.get("/api/workspace/preview?root=workspace&subpath=guide.md")
        assert r_md.status_code == 200
        md_json = r_md.json()
        assert md_json["preview_kind"] == "markdown"
        assert md_json["raw_url"].startswith("/api/workspace/raw?")

        # 2. preview-path by allowed absolute path
        r_pp = client.get("/api/workspace/preview-path", params={"path": str(ws / "guide.md")})
        assert r_pp.status_code == 200
        assert r_pp.json()["preview_kind"] == "markdown"

        # 3. Safe raw streaming for PNG & Markdown, but strict block on HTML & .env
        r_png = client.get("/api/workspace/raw?root=workspace&subpath=pixel.png")
        assert r_png.status_code == 200
        assert r_png.headers["x-content-type-options"] == "nosniff"

        r_html_raw = client.get("/api/workspace/raw?root=workspace&subpath=sample.html")
        assert r_html_raw.status_code == 403

        r_env_raw = client.get("/api/workspace/raw?root=workspace&subpath=.env")
        assert r_env_raw.status_code == 403

        r_env_pp = client.get("/api/workspace/preview-path", params={"path": str(ws / ".env")})
        assert r_env_pp.status_code == 403

        # 4. GET /api/notebooks?studio_kind=video accurate filtering
        r_acct = client.post(
            "/api/accounts",
            json={"alias": "filter-acct", "email": "filter@gmail.com", "tier": "ultra"},
        )
        aid = r_acct.json()["account"]["id"]
        stats_video = json.dumps({
            "total": 2,
            "by_kind": [{"kind": "video", "label": "视频概览", "count": 2, "pct": 100.0}],
        })
        stats_report = json.dumps({
            "total": 1,
            "by_kind": [{"kind": "report", "label": "简报 / 指南", "count": 1, "pct": 100.0}],
        })
        asyncio.run(
            execute(
                "INSERT INTO notebooks (account_id, remote_notebook_id, title, artifact_count, studio_stats_json, studio_synced_at) VALUES (?, 'nb-vid', 'Video NB', 2, ?, datetime('now'))",
                (aid, stats_video),
            )
        )
        asyncio.run(
            execute(
                "INSERT INTO notebooks (account_id, remote_notebook_id, title, artifact_count, studio_stats_json, studio_synced_at) VALUES (?, 'nb-rep', 'Report NB', 1, ?, datetime('now'))",
                (aid, stats_report),
            )
        )
        r_vid = client.get("/api/notebooks?studio_kind=video")
        assert r_vid.status_code == 200
        assert r_vid.json()["total"] == 1
        assert r_vid.json()["notebooks"][0]["title"] == "Video NB"


def test_studio_language_normalization_and_cinematic_fallback(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from notebooklm.exceptions import RPCError
    from app.adapters import nlm_py_adapter
    from app.core.scheduler import run_scheduler_tick
    from app.db import execute, fetch_one, get_settings_map

    # 1. Language normalization & hardcoded English resolution for cinematic_video
    assert nlm_py_adapter.normalize_studio_language("zh-Hans") == "zh_Hans"
    assert nlm_py_adapter.normalize_studio_language("zh-CN") == "zh_Hans"
    assert nlm_py_adapter.normalize_studio_language("zh-TW") == "zh_Hant"
    assert nlm_py_adapter.normalize_studio_language("en-US") == "en"
    assert nlm_py_adapter.normalize_studio_language("ja-JP") == "ja"
    assert nlm_py_adapter.normalize_studio_language(None) == "zh_Hans"
    cine_lang, cine_note = nlm_py_adapter.resolve_studio_language_for_kind("cinematic_video", "zh-Hans")
    assert cine_lang == "en" and cine_note is not None and "en" in cine_note
    assert nlm_py_adapter.resolve_studio_language_for_kind("cinematic_video", "en") == ("en", None)
    assert nlm_py_adapter.resolve_studio_language_for_kind("audio", "zh-Hans") == ("zh_Hans", None)
    with pytest.raises(ValueError):
        nlm_py_adapter.normalize_studio_language("xx-invalid-code")

    # 2. init_db migrates legacy 'zh-Hans' setting to 'zh_Hans'
    async def _seed_legacy_lang() -> dict[str, str]:
        await init_db()
        await execute("UPDATE app_settings SET value = 'zh-Hans' WHERE key = 'default_language'")
        await init_db()
        return await get_settings_map()

    migrated = asyncio.run(_seed_legacy_lang())
    assert migrated["default_language"] == "zh_Hans"

    # 3. cinematic_video directly submits language='en' once (no wasted invalid RPC) + on_started + unlocked polling
    seen_langs: list[str] = []
    started_events: list[tuple[str, str | None]] = []

    class _FakeArtifacts:
        async def generate_cinematic_video(
            self, _nb: str, *, source_ids: Any = None, language: str = "en", instructions: Any = None
        ) -> Any:
            seen_langs.append(language)
            if language != "en":
                raise RPCError("The server rejected this request (invalid argument).", rpc_code=3)
            return SimpleNamespace(task_id="task-cine-1", is_scheduled=False)

        async def wait_for_completion(self, _nb: str, task_id: str, **_kw: Any) -> Any:
            assert nlm_py_adapter._get_lock("prof-cine").locked() is False
            return SimpleNamespace(
                task_id=task_id,
                status="completed",
                is_complete=True,
                is_failed=False,
                error=None,
                error_code=None,
            )

        async def download_video(self, _nb: str, out_path: str, **_kw: Any) -> None:
            Path(out_path).write_bytes(b"mp4data")

    class _FakeClient:
        def __init__(self) -> None:
            self.artifacts = _FakeArtifacts()

        async def __aenter__(self) -> Any:
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            return None

    monkeypatch.setattr(
        nlm_py_adapter.NotebookLMClient,
        "from_storage",
        classmethod(lambda cls, **_kw: _FakeClient()),
    )

    out_dir = isolated_env["hub"] / "03_Exports" / "TestNB"
    gen_res = asyncio.run(
        nlm_py_adapter.generate_and_download(
            "prof-cine",
            "nb-remote-1",
            "cinematic_video",
            out_dir,
            language="zh-Hans",
            on_started=lambda tid, note: started_events.append((tid, note)),
        )
    )
    assert seen_langs == ["en"]
    assert started_events and started_events[0][0] == "task-cine-1"
    assert gen_res["status"] == "done"
    assert gen_res["note"] and "en" in gen_res["note"]
    assert Path(gen_res["local_drive_path"]).exists()

    # 4. Per-kind instructions & hardcoded 'en' on /generate + retry legacy cinematic_video + GET /api/tasks notebook_title
    with TestClient(app) as client:
        r_acct = client.post(
            "/api/accounts",
            json={"alias": "studio-acct", "email": "studio@gmail.com", "tier": "ultra"},
        )
        aid = r_acct.json()["account"]["id"]
        # This payload test requires an online account. Verify auth rejection separately.
        asyncio.run(execute("UPDATE accounts SET nlm_auth_status = 'ok' WHERE id = ?", (aid,)))
        from unittest.mock import AsyncMock
        monkeypatch.setattr("app.api.inventory.run_scheduler_tick", AsyncMock(return_value=0))
        nb_id = asyncio.run(
            execute(
                "INSERT INTO notebooks (account_id, remote_notebook_id, title, role, source_count) VALUES (?, 'nb-rem-st', 'Compiler Notes', 'owner', 3)",
                (aid,),
            )
        )

        # Mixed batch: report stays zh_Hans with general instructions; cinematic_video forces en + cinematic_instructions
        r_gen_mix = client.post(
            f"/api/notebooks/{nb_id}/generate",
            json={
                "actions": ["report", "cinematic_video"],
                "language": "zh_Hans",
                "instructions": "中文简报要求",
                "cinematic_instructions": "Focus on compiler pipeline visuals",
            },
        )
        assert r_gen_mix.status_code == 200
        mix_ids = r_gen_mix.json()["task_ids"]
        assert len(mix_ids) == 2
        row_rep = asyncio.run(fetch_one("SELECT task_type, payload_json FROM tasks WHERE id = ?", (mix_ids[0],)))
        row_cine = asyncio.run(fetch_one("SELECT task_type, payload_json FROM tasks WHERE id = ?", (mix_ids[1],)))
        assert row_rep is not None and row_cine is not None
        p_rep = json.loads(row_rep["payload_json"])
        p_cine = json.loads(row_cine["payload_json"])
        assert p_rep["language"] == "zh_Hans" and p_rep["instructions"] == "中文简报要求"
        assert p_cine["language"] == "en" and p_cine["instructions"] == "请全程使用简体中文旁白与字幕。\nFocus on compiler pipeline visuals"
        for tid in mix_ids:
            asyncio.run(execute("UPDATE tasks SET status = 'canceled' WHERE id = ?", (tid,)))

        # Retry legacy failed tasks: audio zh-Hans -> zh_Hans; cinematic_video zh-Hans -> en
        failed_cine_tid = asyncio.run(
            execute(
                "INSERT INTO tasks (notebook_id, task_type, payload_json, preferred_account_id, status, error_msg) VALUES (?, 'cinematic_video', ?, ?, 'failed', 'The server rejected this request (invalid argument).')",
                (nb_id, json.dumps({"remote_notebook_id": "nb-rem-st", "language": "zh-Hans"}), aid),
            )
        )
        r_cine_retry = client.post(f"/api/tasks/{failed_cine_tid}/retry")
        assert r_cine_retry.status_code == 200
        assert json.loads(r_cine_retry.json()["task"]["payload_json"])["language"] == "en"
        asyncio.run(execute("UPDATE tasks SET status = 'canceled' WHERE id = ?", (failed_cine_tid,)))

        failed_tid = asyncio.run(
            execute(
                "INSERT INTO tasks (notebook_id, task_type, payload_json, preferred_account_id, status, error_msg) VALUES (?, 'audio', ?, ?, 'failed', 'The server rejected this request (invalid argument).')",
                (nb_id, json.dumps({"remote_notebook_id": "nb-rem-st", "language": "zh-Hans"}), aid),
            )
        )
        r_tasks = client.get("/api/tasks")
        assert r_tasks.status_code == 200
        hit = next(t for t in r_tasks.json()["tasks"] if t["id"] == failed_tid)
        assert hit["notebook_title"] == "Compiler Notes"

        r_retry = client.post(f"/api/tasks/{failed_tid}/retry")
        assert r_retry.status_code == 200
        assert r_retry.json()["task"]["status"] == "pending"
        assert json.loads(r_retry.json()["task"]["payload_json"])["language"] == "zh_Hans"

        # Invalid language rejected cleanly with HTTP 400
        r_bad_lang = client.post(
            f"/api/notebooks/{nb_id}/generate",
            json={"actions": ["audio"], "language": "bad_xx_999"},
        )
        assert r_bad_lang.status_code == 400

        # Non-blocking scheduler tick wait=True smoke with stub
        row_ok = asyncio.run(
            execute("UPDATE accounts SET nlm_auth_status = 'ok' WHERE id = ?", (aid,))
        )
        _ = row_ok
        async def _fake_dl(*_a: Any, **_kw: Any) -> dict[str, Any]:
            fp = isolated_env["hub"] / "03_Exports" / "Compiler Notes" / "audio_ok.m4a"
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(b"m4a")
            return {"status": "done", "remote_task_id": "rt-1", "local_drive_path": str(fp), "title": "audio_ok"}

        monkeypatch.setattr(nlm_py_adapter, "generate_and_download", _fake_dl)
        async def _fake_poll_usage(_prof: str) -> dict[str, Any]:
            return {"auth_status": "ok", "status": "ready", "five_hour_used_pct": 12.0, "five_hour_remaining_pct": 88.0, "weekly_used_pct": 4.0, "weekly_remaining_pct": 96.0, "actions": []}

        monkeypatch.setattr(nlm_py_adapter, "check_local_auth", lambda _p: {"exists": True, "status": "ok"})
        monkeypatch.setattr(nlm_py_adapter, "poll_account_usage", _fake_poll_usage)

        disp = asyncio.run(run_scheduler_tick(wait=True))
        assert disp == 1
        done_row = asyncio.run(fetch_one("SELECT status, result_artifact_path FROM tasks WHERE id = ?", (failed_tid,)))
        assert done_row is not None and done_row["status"] == "done"
        art_row = asyncio.run(fetch_one("SELECT notebook_id FROM artifacts WHERE task_id = ?", (failed_tid,)))
        assert art_row is not None and art_row["notebook_id"] == nb_id


def test_cloud_bridge_three_engines_retry_colab_and_openlist(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ast
    import httpx
    from app.adapters import baidupan_adapter as bpa
    from app.adapters.openlist_adapter import OpenListClient, normalize_mount_join, openlist_client
    from app.core.cloud_bridge import _win_long_path, cloud_bridge_engine
    from app.core.colab_bridge import generate_colab_notebook

    # 1. baidu_sign2 deterministic output & _win_long_path behavior
    sig = bpa.baidu_sign2("abc", "123")
    assert sig and sig == bpa.baidu_sign2("abc", "123")
    deep_path = isolated_env["lib"] / ("very_long_segment_" * 16) / "file.pdf"
    long_str = _win_long_path(deep_path)
    if sys.platform == "win32":
        assert long_str.startswith("\\\\?\\")

    # 2. _request_json retry recovery + pooled client reuse + iter_walk_files fault tolerance
    auth_mgr = bpa.BaiduAuthManager(auth_file=isolated_env["data"] / "baidupan_auth.json")
    auth_mgr.import_cookie_string("BDUSS=secret_bduss_should_never_leak; STOKEN=secret_stoken_999")
    client = bpa.BaiduPanClient(auth=auth_mgr, direct_connect=True)

    call_log: list[str] = []

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=httpx.Request("GET", "https://pan.baidu.com"), response=httpx.Response(self.status_code))

        def json(self) -> dict[str, Any]:
            return self._payload

    class _PooledFakeHttpClient:
        def __init__(self) -> None:
            self.is_closed = False
            self.requests = 0

        async def request(self, method: str, url: str, **kwargs: Any) -> _FakeResp:
            self.requests += 1
            call_log.append(f"{method} {url}")
            params = kwargs.get("params") or {}
            if self.requests == 1:
                raise httpx.ConnectError("transient TUN hiccup")
            if "gettemplatevariable" in url:
                return _FakeResp(200, {"errno": 0, "result": {"bdstoken": "bds_1", "username": "svip10_user"}})
            if "api/list" in url:
                d = params.get("dir")
                if d == "/":
                    return _FakeResp(200, {"errno": 0, "list": [{"fs_id": 1, "path": "/Course", "server_filename": "Course", "size": 0, "isdir": 1}]})
                if d == "/Course":
                    return _FakeResp(200, {"errno": 0, "list": [
                        {"fs_id": 2, "path": "/Course/ok_dir", "server_filename": "ok_dir", "size": 0, "isdir": 1},
                        {"fs_id": 3, "path": "/Course/bad_dir", "server_filename": "bad_dir", "size": 0, "isdir": 1},
                    ]})
                if d == "/Course/ok_dir":
                    return _FakeResp(200, {"errno": 0, "list": [{"fs_id": 4, "path": "/Course/ok_dir/notes.md", "server_filename": "notes.md", "size": 12, "isdir": 0}]})
                if d == "/Course/bad_dir":
                    raise httpx.ConnectError("subfolder unreachable")
            return _FakeResp(200, {"errno": 0})

    pooled = _PooledFakeHttpClient()
    monkeypatch.setattr(client, "_get_web_client", lambda: pooled)

    async def _test_async_ops() -> None:
        monkeypatch.setattr(bpa, "_RETRY_BACKOFFS", (0.01, 0.01))
        info = await client.get_user_info()
        assert info["baidu_name"] == "svip10_user"
        assert pooled.requests == 3  # 1st failed, 2nd tpl ok, 3rd loginStatus ok

        dir_errors: list[str] = []
        yielded: list[str] = []
        async for item in client.iter_walk_files("/Course", on_dir_error=lambda d, _e: dir_errors.append(d)):
            yielded.append(item.path)
        assert yielded == ["/Course/ok_dir/notes.md"]
        assert dir_errors == ["/Course/bad_dir"]

        # 3. Sliced upload (> threshold): rapid match & full 3-step precreate -> superfile2 -> create
        big_file = isolated_env["lib"] / "资料库" / "big_dummy.bin"
        big_file.write_bytes(b"A" * 128)
        monkeypatch.setattr(bpa, "SLICE_UPLOAD_THRESHOLD", 64)
        monkeypatch.setattr(bpa, "SLICE_SIZE", 64)

        steps_seen: list[str] = []

        async def _mock_req_json(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
            if "precreate" in url:
                steps_seen.append("precreate")
                return {"errno": 0, "return_type": 1, "uploadid": "uid_abc"}
            if "api/create" in url:
                steps_seen.append("create")
                return {"errno": 0, "path": "/up/big_dummy.bin"}
            return {"errno": 0}

        monkeypatch.setattr(client, "_request_json", _mock_req_json)

        class _FakeSuperResp:
            status_code = 200
            def raise_for_status(self) -> None:
                return None
            def json(self) -> dict[str, Any]:
                return {"md5": "abc"}

        class _FakeSuperClient:
            async def __aenter__(self) -> Any:
                return self
            async def __aexit__(self, *_a: Any) -> None:
                return None
            async def post(self, url: str, **kwargs: Any) -> _FakeSuperResp:
                steps_seen.append(f"part_{kwargs['params']['partseq']}")
                return _FakeSuperResp()

        monkeypatch.setattr(bpa.httpx, "AsyncClient", lambda **_kw: _FakeSuperClient())
        res_up = await client.upload_file(big_file, "/up/big_dummy.bin")
        assert res_up["errno"] == 0
        assert "precreate" in steps_seen and "part_0" in steps_seen and "part_1" in steps_seen and "create" in steps_seen

        # Rapid upload hit (秒传 return_type=2) skips superfile2 & create
        steps_seen.clear()
        async def _mock_rapid(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
            steps_seen.append("rapid_precreate")
            return {"errno": 0, "return_type": 2}
        monkeypatch.setattr(client, "_request_json", _mock_rapid)
        await client.upload_file(big_file, "/up/rapid.bin")
        assert steps_seen == ["rapid_precreate"]

    asyncio.run(_test_async_ops())

    # 4. Colab notebook generation: valid nbformat v4 + AST parses + zero plaintext secrets
    nb_res = generate_colab_notebook(
        direction="baidu_to_gdrive",
        source_paths=["/易·太极/课程"],
        target_dir="百度网盘同步",
    )
    assert nb_res["notebook"]["nbformat"] == 4
    ast.parse(nb_res["script_preview"])
    raw_nb_json = json.dumps(nb_res["notebook"], ensure_ascii=False)
    assert "secret_bduss_should_never_leak" not in raw_nb_json
    assert "BAIDU_COOKIE" in raw_nb_json

    # 5. API routes for Colab, OpenList & Bridge Status
    monkeypatch.setattr(bpa, "auth_manager", auth_mgr)
    monkeypatch.setattr(bpa.baidu_client, "auth", auth_mgr)

    async def _fake_probe() -> dict[str, Any]:
        return {"control_ok": True, "data_plane_ok": False, "fake_ip_detected": True, "hint": "TUN blocked"}

    monkeypatch.setattr(bpa.baidu_client, "probe_connectivity", _fake_probe)
    monkeypatch.setattr(bpa.baidu_client, "get_user_info", lambda: asyncio.sleep(0, result={"baidu_name": "vip"}))
    monkeypatch.setattr(bpa.baidu_client, "get_quota", lambda: asyncio.sleep(0, result={"total_gb": 5000, "used_gb": 100, "free_gb": 4900, "used_percent": 2.0}))

    called_copy: list[dict[str, Any]] = []
    async def _fake_ping(base_url: str, token: str = "") -> dict[str, Any]:
        return {"reachable": True, "base_url": base_url, "username": "admin", "mounts": ["/baidu", "/gdrive"]}
    async def _fake_copy(base_url: str, token: str, *, src_dir: str, dst_dir: str, names: list[str]) -> dict[str, Any]:
        called_copy.append({"base_url": base_url, "src_dir": src_dir, "dst_dir": dst_dir, "names": names})
        return {"code": 200, "message": "success"}

    monkeypatch.setattr(openlist_client, "ping_and_status", _fake_ping)
    monkeypatch.setattr(openlist_client, "copy_paths", _fake_copy)
    monkeypatch.setattr(openlist_client, "list_copy_tasks", lambda *_a, **_kw: asyncio.sleep(0, result={"undone": [], "done": []}))

    with TestClient(app) as api_client:
        r_st = api_client.get("/api/bridge/status?live_check=true")
        assert r_st.status_code == 200
        assert r_st.json()["baidu"]["connectivity"]["fake_ip_detected"] is True
        assert "colab" in r_st.json() and "openlist" in r_st.json()

        r_col = api_client.post(
            "/api/bridge/colab/generate",
            json={"direction": "baidu_to_gdrive", "source_paths": ["/Course/ok_dir"], "target_dir": "同步课程"},
        )
        assert r_col.status_code == 200
        fname = r_col.json()["filename"]
        assert fname.endswith(".ipynb")
        assert "secret_bduss_should_never_leak" not in r_col.json()["script_preview"]

        r_dl = api_client.get(f"/api/bridge/colab/download/{fname}")
        assert r_dl.status_code == 200
        assert r_dl.json()["nbformat"] == 4

        assert api_client.get("/api/bridge/colab/download/..%2Fevil.ipynb").status_code in (400, 404)

        r_ck = api_client.post("/api/bridge/colab/cookie-header")
        assert r_ck.status_code == 200
        assert "secret_bduss_should_never_leak" in r_ck.json()["cookie_header"]

        r_cfg = api_client.post(
            "/api/bridge/openlist/config",
            json={"base_url": "https://ol.example.com", "token": "tok-1", "baidu_mount": "/baidu", "gdrive_mount": "/gdrive"},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["ping"]["reachable"] is True

        r_cp = api_client.post(
            "/api/bridge/openlist/copy",
            json={"direction": "baidu_to_gdrive", "source_paths": ["/易·太极/课程/讲义.pdf"], "target_subdir": "百度同步"},
        )
        assert r_cp.status_code == 200
        assert called_copy[0]["src_dir"] == normalize_mount_join("/baidu", "/易·太极/课程")
        assert called_copy[0]["dst_dir"] == normalize_mount_join("/gdrive", "百度同步")
        assert called_copy[0]["names"] == ["讲义.pdf"]


def test_colab_standalone_module_lifecycle_and_receipt_reconcile(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ast
    from app.adapters import baidupan_adapter as bpa
    from app.api import colab as colab_api

    auth_mgr = bpa.BaiduAuthManager(auth_file=isolated_env["data"] / "baidupan_auth.json")
    auth_mgr.import_cookie_string("BDUSS=standalone_secret_bduss_val; STOKEN=standalone_secret_stoken_val")
    monkeypatch.setattr(bpa, "auth_manager", auth_mgr)
    monkeypatch.setattr(colab_api, "auth_manager", auth_mgr)
    monkeypatch.setattr(
        colab_api.baidu_client,
        "get_user_info",
        lambda: asyncio.sleep(0, result={"baidu_name": "svip10_ultra"}),
    )

    with TestClient(app) as client:
        # 1. Overview & Defaults update
        r_ov = client.get("/api/colab/overview?live_check=true")
        assert r_ov.status_code == 200
        ov = r_ov.json()
        assert ov["baidu"]["authenticated"] is True
        assert ov["baidu"]["has_stoken"] is True
        assert ov["defaults"]["daily_limit_gb"] == 700
        assert ov["gdrive"]["jobs_dir"].endswith("04_Colab_Jobs")

        r_def = client.put(
            "/api/colab/defaults",
            json={
                "workers": 6,
                "parallel_ranges": 8,
                "daily_limit_gb": 680,
                "secret_configured": True,
                "default_gdrive_subdir": "Colab专线同步",
            },
        )
        assert r_def.status_code == 200
        assert r_def.json()["defaults"]["workers"] == 6
        assert r_def.json()["defaults"]["daily_limit_gb"] == 680
        assert r_def.json()["defaults"]["secret_configured"] is True

        # 2. Generate standalone Colab job + verify .ipynb, AST, daily_limit_gb, zero secrets
        r_gen = client.post(
            "/api/colab/jobs/generate",
            json={
                "direction": "baidu_to_gdrive",
                "source_paths": ["/易·太极/离·学习课程"],
                "target_dir": "Colab专线同步",
                "title": "易太极离宫迁移",
                "exclude_patterns": ["*.tmp", "*.aria2"],
            },
        )
        assert r_gen.status_code == 200
        gen = r_gen.json()
        job_id = gen["job_id"]
        fname = gen["filename"]
        saved_path = Path(gen["saved_path"])
        assert job_id.startswith("CB-")
        assert fname.endswith(".ipynb") and saved_path.is_file()
        assert gen["notebook"]["nbformat"] == 4
        assert gen["job"]["workers"] == 6
        assert gen["job"]["daily_limit_gb"] == 680

        script_src = gen["script_preview"]
        ast.parse(script_src)
        assert "standalone_secret_bduss_val" not in json.dumps(gen["notebook"], ensure_ascii=False)
        assert "standalone_secret_stoken_val" not in json.dumps(gen["notebook"], ensure_ascii=False)
        from app.core.colab_bridge import _extract_config_from_notebook
        parsed_cfg = _extract_config_from_notebook(gen["notebook"])
        assert parsed_cfg["daily_limit_gb"] == 680
        assert parsed_cfg["exclude_patterns"] == ["*.tmp", "*.aria2"]
        assert parsed_cfg["receipt_drive_rel_path"].endswith(f"manifests/{job_id}.json")

        # 3. Download .ipynb & loopback cookie-header
        r_dl = client.get(f"/api/colab/files/{fname}/download")
        assert r_dl.status_code == 200
        assert r_dl.json()["nbformat"] == 4
        assert client.get("/api/colab/files/..%2Fbad.ipynb/download").status_code in (400, 404)

        r_ck = client.post("/api/colab/cookie-header")
        assert r_ck.status_code == 200
        assert "standalone_secret_bduss_val" in r_ck.json()["cookie_header"]

        # 4. Simulated Colab cloud execution receipt -> auto reconcile via /refresh & /jobs
        manifest_file = isolated_env["hub"] / "04_Colab_Jobs" / "manifests" / f"{job_id}.json"
        manifest_file.parent.mkdir(parents=True, exist_ok=True)
        manifest_file.write_text(
            json.dumps(
                {
                    "job_id": job_id,
                    "direction": "baidu_to_gdrive",
                    "target_dir": "Colab专线同步",
                    "completed": 14,
                    "skipped": 2,
                    "failed": 0,
                    "bytes": 1073741824,
                    "elapsed_sec": 42.5,
                    "paused_for_daily_limit": False,
                    "errors": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        r_ref = client.post(f"/api/colab/jobs/{job_id}/refresh")
        assert r_ref.status_code == 200
        ref_job = r_ref.json()["job"]
        assert ref_job["status"] == "completed"
        assert ref_job["completed_files"] == 14
        assert ref_job["skipped_files"] == 2
        assert ref_job["transferred_bytes"] == 1073741824

        r_list = client.get("/api/colab/jobs")
        assert r_list.status_code == 200
        assert any(j["job_id"] == job_id and j["status"] == "completed" for j in r_list.json()["jobs"])

        r_det = client.get(f"/api/colab/jobs/{job_id}")
        assert r_det.status_code == 200
        assert "run_colab_sync" in r_det.json()["script_preview"]

        # 5. Delete record + file
        r_del = client.delete(f"/api/colab/jobs/{job_id}?delete_file=true")
        assert r_del.status_code == 200
        assert r_del.json()["file_deleted"] is True
        assert not saved_path.exists()
        assert client.get(f"/api/colab/jobs/{job_id}").status_code == 404


def test_colab_cloud_relay_plugin_mounted_in_fleet(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay_cfg = isolated_env["data"] / "relay_config.json"
    monkeypatch.setenv("COLAB_RELAY_CONFIG_PATH", str(relay_cfg))

    with TestClient(app) as client:
        r_cfg = client.post(
            "/api/colab-relay/auto-configure",
            json={"drive_root": str(isolated_env["lib"])},
        )
        assert r_cfg.status_code == 200
        assert Path(r_cfg.json()["master_notebook_path"]).is_file()

        r_st = client.get("/api/colab-relay/status")
        assert r_st.status_code == 200
        assert r_st.json()["configured"] is True
        assert r_st.json()["github_repo"] == "wangsiyi7/Colab-Cloud-Relay"

        r_enq = client.post(
            "/api/colab-relay/jobs/enqueue",
            json={
                "kind": "baidu_to_gdrive",
                "source_paths": ["/Course/TB_Data"],
                "target_dir": "插件直传",
            },
        )
        assert r_enq.status_code == 200
        tid = r_enq.json()["ticket"]["job_id"]
        assert tid.startswith("CR-")

        r_jobs = client.get("/api/colab-relay/jobs")
        assert r_jobs.status_code == 200
        assert any(j["job_id"] == tid for j in r_jobs.json()["jobs"])


def test_pick_folder_isolated_desktop_and_gdrive_mkdir(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    from app.core import win_runtime

    # 1. Isolated desktop guard prevents WinForms FolderBrowserDialog hang
    def _boom_run(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("subprocess.run must not be called in isolated desktop")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(win_runtime, "is_interactive_desktop", lambda: False)
    monkeypatch.setattr(win_runtime, "get_current_desktop_name", lambda: "WinSta0\\exebox-TEST")
    monkeypatch.setattr(subprocess, "run", _boom_run)

    with pytest.raises(win_runtime.NonInteractiveDesktopError):
        win_runtime.pick_folder_native(initial_dir=str(isolated_env["lib"]), title="Test Pick")

    from app.api import system as system_api

    monkeypatch.setattr(system_api, "is_interactive_desktop", lambda: False)
    monkeypatch.setattr(system_api, "get_current_desktop_name", lambda: "WinSta0\\exebox-TEST")

    with TestClient(app) as client:
        r_pick = client.post(
            "/api/system/pick-folder",
            json={"initial_dir": str(isolated_env["lib"]), "title": "选择 Google 云盘接收目标文件夹"},
        )
        assert r_pick.status_code == 200
        p_data = r_pick.json()
        assert p_data["desktop_isolated"] is True
        assert p_data["fallback_web_picker"] is True
        assert p_data["canceled"] is True
        assert p_data["path"] is None

        # 2. POST /api/bridge/gdrive/mkdir creates directory safely & rejects traversal
        r_mk = client.post(
            "/api/bridge/gdrive/mkdir",
            json={"root": "drive_library", "subpath": "资料库", "name": "Colab新建目录"},
        )
        assert r_mk.status_code == 200
        mk_data = r_mk.json()
        assert mk_data["created"] is True
        assert mk_data["relative_path"] == "资料库/Colab新建目录"
        assert (isolated_env["lib"] / "资料库" / "Colab新建目录").is_dir()

        for bad_payload in (
            {"root": "drive_library", "subpath": "../outside", "name": "ok"},
            {"root": "drive_library", "subpath": "", "name": ".."},
            {"root": "drive_library", "subpath": "", "name": "a/b"},
        ):
            r_bad = client.post("/api/bridge/gdrive/mkdir", json=bad_payload)
            assert r_bad.status_code == 400

        # 3. GET /learn serves standalone interactive learning website cleanly
        r_learn = client.get("/learn")
        assert r_learn.status_code == 200
        for marker in ("#/scale", "#/protocol", "#/assembly", "CapabilityRouter", "CR-5e66fd0e12"):
            assert marker in r_learn.text


def test_security_export_settings_validation_pruning_and_diagnostics(
    isolated_env: dict[str, Path],
) -> None:
    from app.db import execute, prune_old_quota_snapshots

    with TestClient(app) as client:
        # 1. Settings normalization, clamping, and strict validation
        r_ok = client.put(
            "/api/settings",
            json={
                "updates": {
                    "default_language": "zh-Hans",
                    "colab_daily_limit_gb": "9999",
                    "openlist_token": "secret_openlist_token_abc",
                    "official_proxy_url": "http://alice:topsecret@127.0.0.1:7890",
                }
            },
        )
        assert r_ok.status_code == 200
        s_map = r_ok.json()["settings"]
        assert s_map["default_language"] == "zh_Hans"
        assert s_map["colab_daily_limit_gb"] == "740"

        assert client.put("/api/settings", json={"updates": {"default_language": "xx-invalid"}}).status_code == 400
        assert client.put("/api/settings", json={"updates": {"poll_interval_min": "not-an-int"}}).status_code == 400

        # 2. Backup JSON redacts tokens & strips proxy password
        r_exp = client.get("/api/export/json")
        assert r_exp.status_code == 200
        exp = r_exp.json()
        assert "exported_at" in exp
        assert exp["settings"]["openlist_token"] == "<REDACTED>"
        assert exp["settings"]["official_proxy_url"] == "http://127.0.0.1:7890"
        assert "secret_openlist_token_abc" not in r_exp.text
        assert "topsecret" not in r_exp.text

        # 3. Task creation validates task_type & language
        assert client.post("/api/tasks", json={"task_type": "evil_op", "payload": {}}).status_code == 400
        r_task = client.post(
            "/api/tasks",
            json={"task_type": "audio", "payload": {"language": "zh-Hans"}},
        )
        assert r_task.status_code == 200
        assert json.loads(r_task.json()["task"]["payload_json"])["language"] == "zh_Hans"

        # 4. Snapshot retention pruning keeps newest N per account
        async def _seed_and_prune() -> tuple[int, int]:
            aid = await execute(
                "INSERT INTO accounts (alias, email, tier, nlm_profile, chrome_profile_dir) VALUES ('prune-1', 'prune1@gmail.com', 'ultra', 'prune-1', 'prof-prune')"
            )
            for _ in range(5):
                await execute(
                    "INSERT INTO quota_snapshots (account_id, status, five_hour_remaining_pct) VALUES (?, 'ready', 80.0)",
                    (aid,),
                )
            deleted = await prune_old_quota_snapshots(keep_per_account=2)
            row = await fetch_all("SELECT id FROM quota_snapshots WHERE account_id = ?", (aid,))
            return deleted, len(row)

        deleted_cnt, remaining_cnt = asyncio.run(_seed_and_prune())
        assert deleted_cnt >= 3
        assert remaining_cnt == 2

        # 5. Read-only system diagnostics returns 10-table counts, DB size, and mounted plugin truth
        r_diag = client.get("/api/system/diagnostics")
        assert r_diag.status_code == 200
        diag = r_diag.json()
        assert diag["db_size_bytes"] > 0
        assert len(diag["table_counts"]) == 10
        from app.main import _create_colab_relay_router
        assert diag["colab_relay_mounted"] is (_create_colab_relay_router is not None)
        assert diag["legacy_colab_routes_deprecated"] is True
        assert "session_keepalive" in diag
        assert "expiring_soon_accounts" in diag


def test_session_keepalive_cookie_ranking_heartbeat_and_403_retry(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import date, timedelta
    from app.adapters import browser_takeover, nlm_py_adapter
    from app.core import quota_poller
    from app.db import execute

    # 1. Cookie session validator rejects login-wall / missing OSID cookies
    anon_cookies = [{"name": "NID", "value": "x", "domain": ".google.com"}]
    valid_cookies = [
        {"name": "SID", "value": "sid_val", "domain": ".google.com", "path": "/"},
        {"name": "__Secure-1PSID", "value": "psid_val", "domain": ".google.com", "path": "/"},
        {"name": "__Secure-1PSIDTS", "value": "ts_val", "domain": ".google.com", "path": "/"},
        {"name": "OSID", "value": "osid_val", "domain": "notebook.google.com", "path": "/"},
        {"name": "LSID", "value": "lsid_val", "domain": "accounts.google.com", "path": "/"},
    ]
    assert browser_takeover._cookies_have_valid_session(anon_cookies) is False
    assert (
        browser_takeover._cookies_have_valid_session(
            valid_cookies, final_url="https://accounts.google.com/v3/signin"
        )
        is False
    )
    assert (
        browser_takeover._cookies_have_valid_session(
            valid_cookies, final_url="https://notebook.google.com/"
        )
        is True
    )

    # 2. silent_refresh_cookies_from_profile prioritizes larger Cookie DB (e.g., 40KB Edge > 20KB empty Chrome)
    prof_base = isolated_env["data"] / "rank_prof"
    chrome_cookies = prof_base / "Default" / "Network" / "Cookies"
    edge_cookies = prof_base.parent / "rank_prof_edge" / "Default" / "Network" / "Cookies"
    chrome_cookies.parent.mkdir(parents=True, exist_ok=True)
    edge_cookies.parent.mkdir(parents=True, exist_ok=True)
    chrome_cookies.write_bytes(b"0" * 20480)
    edge_cookies.write_bytes(b"1" * 40960)

    probed_order: list[str] = []

    async def fake_probe(browser_name: str, active_profile: Path, clean_url: str, wait_seconds: float):
        probed_order.append(browser_name)
        if browser_name == "edge":
            return {"refreshed": True, "cookies": valid_cookies, "source": "headless_edge", "final_url": clean_url}
        return {"refreshed": False, "cookies": [], "reason": "not_signed_in_or_missing_osid"}

    monkeypatch.setattr(browser_takeover, "_probe_single_headless_profile", fake_probe)
    res_rank = asyncio.run(browser_takeover.silent_refresh_cookies_from_profile(prof_base))
    assert res_rank["refreshed"] is True
    assert probed_order == ["edge"]

    # 3. Proactive keepalive & authuser preservation & failure cooldown
    quota_poller._last_refresh_failure_ts.clear()
    imported_calls: list[dict[str, Any]] = []

    class FakeAdapter:
        def check_local_auth(self, prof: str):
            return {"exists": True, "status": "ok", "has_lsid": True, "has_osid": True}

        async def poll_account_usage(self, prof: str):
            return {"auth_status": "ok", "status": "ready", "five_hour_remaining_pct": 95.0, "actions": []}

        def get_storage_age_hours(self, prof: str):
            return 6.5  # Exceeds default proactive_refresh_hours=4

        def get_saved_authuser(self, prof: str):
            return 2

        def import_cookies_into_profile(self, prof: str, cookies: list[dict[str, Any]], **kwargs: Any):
            imported_calls.append({"prof": prof, "authuser": kwargs.get("authuser"), "count": len(cookies)})
            return {"saved": True, "cookie_count": len(cookies)}

    with TestClient(app) as client:
        soon_exp = (date.today() + timedelta(days=10)).isoformat()

        async def _prep() -> int:
            aid = await execute(
                """
                INSERT INTO accounts (alias, email, tier, nlm_profile, chrome_profile_dir, expire_date, nlm_auth_status)
                VALUES ('hb-ultra', 'hb@example.com', 'ultra', 'hb-ultra', ?, ?, 'expired')
                """,
                (str(prof_base), soon_exp),
            )
            return aid

        acct_id = asyncio.run(_prep())
        poll_res = asyncio.run(quota_poller.poll_one_account(acct_id, adapter=FakeAdapter()))
        assert poll_res["session_refreshed"] is True
        assert imported_calls and imported_calls[0]["authuser"] == 2

        # 4. Localhost MV3 heartbeat-config & cookie-heartbeat endpoint security + redaction
        r_cfg = client.get("/api/accounts/heartbeat-config")
        assert r_cfg.status_code == 200
        token = r_cfg.json()["token"]
        assert len(token) >= 24

        # Settings & Export must redact cookie_heartbeat_token and block overwriting it via PUT /api/settings
        assert client.get("/api/settings").json()["settings"]["cookie_heartbeat_token"] == "<REDACTED>"
        assert client.get("/api/export/json").json()["settings"]["cookie_heartbeat_token"] == "<REDACTED>"
        client.put("/api/settings", json={"updates": {"cookie_heartbeat_token": "evil", "proactive_refresh_hours": "99"}})
        assert client.get("/api/accounts/heartbeat-config").json()["token"] == token
        assert client.get("/api/settings").json()["settings"]["proactive_refresh_hours"] == "24"

        # Invalid token -> 401; missing OSID -> 422; valid payload -> 200
        assert (
            client.post(
                "/api/accounts/cookie-heartbeat",
                headers={"X-Fleet-Heartbeat-Token": "wrong"},
                json={"email": "hb@example.com", "cookies": valid_cookies},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/accounts/cookie-heartbeat",
                headers={"X-Fleet-Heartbeat-Token": token},
                json={"email": "hb@example.com", "cookies": anon_cookies},
            ).status_code
            == 422
        )

        saved_hb: list[dict[str, Any]] = []
        monkeypatch.setattr(
            nlm_py_adapter,
            "import_cookies_into_profile",
            lambda prof, cookies, **kw: (saved_hb.append(kw) or {"saved": True, "cookie_count": len(cookies), "has_lsid": True, "has_osid": True}),
        )
        r_hb = client.post(
            "/api/accounts/cookie-heartbeat",
            headers={"X-Fleet-Heartbeat-Token": token},
            json={"email": "hb@example.com", "authuser": 1, "cookies": valid_cookies},
        )
        assert r_hb.status_code == 200
        assert r_hb.json()["ok"] is True
        assert saved_hb and saved_hb[0]["authuser"] == 1

        # 5. Diagnostics early-warning radar catches accounts expiring within 30 days
        diag = client.get("/api/system/diagnostics").json()
        assert any(a["alias"] == "hb-ultra" and a["days_left"] <= 10 for a in diag["expiring_soon_accounts"])
        assert diag["session_keepalive"]["heartbeat_token_configured"] is True


def test_studio_resumable_task_skips_regeneration_and_retries_403_download(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from app.adapters import nlm_py_adapter

    calls = {"generate": 0, "wait": [], "download": 0, "healed": 0}

    class FakeArtifacts:
        async def generate_cinematic_video(self, *args: Any, **kwargs: Any):
            calls["generate"] += 1
            return SimpleNamespace(task_id="should-never-be-called", is_scheduled=False)

        async def wait_for_completion(self, nb_id: str, task_id: str, **kwargs: Any):
            calls["wait"].append((nb_id, task_id))
            return SimpleNamespace(is_failed=False, is_complete=True, status="complete", task_id=task_id)

        async def download_video(self, nb_id: str, target_path: str, artifact_id: str | None = None):
            calls["download"] += 1
            if calls["download"] == 1:
                raise RuntimeError("Authentication failed (HTTP 403) on lh3.googleusercontent.com")
            Path(target_path).write_bytes(b"MP4_OK")

    class FakeClientCM:
        def __init__(self) -> None:
            self.artifacts = FakeArtifacts()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: Any):
            return False

    monkeypatch.setattr(
        nlm_py_adapter.NotebookLMClient,
        "from_storage",
        classmethod(lambda cls, **kw: FakeClientCM()),
    )

    async def fake_heal() -> bool:
        calls["healed"] += 1
        return True

    res = asyncio.run(
        nlm_py_adapter.generate_and_download(
            "ultra-1",
            "nb-resume-1",
            "cinematic_video",
            tmp_path,
            language="zh_Hans",
            title_prefix="TestResume",
            on_download_auth_error=fake_heal,
            resume_task_id="remote-tid-999",
        )
    )
    assert res["status"] == "done"
    assert res["remote_task_id"] == "remote-tid-999"
    assert Path(res["local_drive_path"]).read_bytes() == b"MP4_OK"
    assert calls["generate"] == 0  # Zero duplicate Ultra quota burned!
    assert calls["wait"] == [("nb-resume-1", "remote-tid-999")]
    assert calls["healed"] == 1
    assert calls["download"] == 2


def test_modular_static_assets_and_storage_backend(
    isolated_env: dict[str, Path],
) -> None:
    from app.core.storage_backend import (
        LocalDriveFSBackend,
        StorageBackend,
        get_default_storage_backend,
    )

    # 1. StorageBackend Protocol conformance, path-traversal guard, atomic write & list
    backend = get_default_storage_backend(isolated_env["hub"])
    assert isinstance(backend, LocalDriveFSBackend)
    assert isinstance(backend, StorageBackend)
    assert backend.kind == "local_drivefs"
    assert backend.is_available() is True

    with pytest.raises(ValueError):
        backend.resolve_safe("../escape.txt")

    sub_dir = backend.ensure_dir("01_Inbox/unit_test")
    assert sub_dir.is_dir()
    written = backend.write_bytes_atomic("01_Inbox/unit_test/hello.txt", b"fleet-v0.5.1")
    assert written.exists()
    assert backend.read_bytes("01_Inbox/unit_test/hello.txt") == b"fleet-v0.5.1"
    entries = backend.list_entries("01_Inbox/unit_test")
    assert len(entries) == 1
    assert entries[0].name == "hello.txt"
    assert entries[0].size == len(b"fleet-v0.5.1")

    # 2. Modular zero-build static assets + Cache-Control: no-store + diagnostics storage_backend
    expected_static = [
        "/static/styles.css",
        "/static/js/00-core-workspace.js",
        "/static/js/10-dashboard-lab.js",
        "/static/js/20-tabs-ledger.js",
        "/static/js/30-notebooks-studio.js",
        "/static/js/40-bridge-desktop.js",
        "/static/js/50-colab-relay.js",
    ]
    with TestClient(app) as client:
        r_index = client.get("/")
        assert r_index.status_code == 200
        html = r_index.text
        for asset in expected_static:
            assert asset in html
            r_asset = client.get(asset)
            assert r_asset.status_code == 200, f"{asset} returned {r_asset.status_code}"
            assert len(r_asset.text) > 100
            assert "no-store" in (r_asset.headers.get("cache-control") or "").lower()

        diag = client.get("/api/system/diagnostics").json()
        assert diag["storage_backend"]["kind"] == "local_drivefs"
        assert diag["storage_backend"]["available"] is True
        assert diag["storage_backend"]["hub"]["available"] is True
        assert diag["storage_backend"]["library"]["available"] is True

        info = client.get("/api/system/info").json()
        assert info["app_version"] == app.version


def test_phase4_mv3_extension_autopair_gdrive_rest_backend_and_spec(
    isolated_env: dict[str, Path],
) -> None:
    import httpx
    from app.api.system import _is_allowed_reveal_path
    from app.core.storage_backend import (
        GDriveRestBackend,
        StorageBackend,
        create_storage_backend,
    )

    # 1. Mock Google Drive REST v3 server for GDriveRestBackend CRUD
    folders: dict[tuple[str, str], str] = {}
    files_db: dict[str, dict[str, Any]] = {}
    id_seq = {"n": 0}

    def _next_id(prefix: str) -> str:
        id_seq["n"] += 1
        return f"{prefix}_{id_seq['n']}"

    def _handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("authorization") == "Bearer fake-drive-token"
        url = str(req.url)
        if req.method == "GET" and "/drive/v3/files" in url and "alt=media" not in url:
            q = req.url.params.get("q", "")
            # List or find child under parent
            parent_id = q.split("'")[1]
            if "name = '" in q:
                name = q.split("name = '")[1].split("'")[0]
                if "application/vnd.google-apps.folder" in q:
                    fid = folders.get((parent_id, name))
                    out = [{"id": fid, "name": name, "mimeType": "application/vnd.google-apps.folder"}] if fid else []
                    return httpx.Response(200, json={"files": out})
                for f in files_db.values():
                    if f["parent"] == parent_id and f["name"] == name:
                        return httpx.Response(200, json={"files": [{k: v for k, v in f.items() if k != "content"}]})
                return httpx.Response(200, json={"files": []})
            out = [
                {"id": fid, "name": nm, "mimeType": "application/vnd.google-apps.folder"}
                for (pid, nm), fid in folders.items()
                if pid == parent_id
            ] + [{k: v for k, v in f.items() if k != "content"} for f in files_db.values() if f["parent"] == parent_id]
            return httpx.Response(200, json={"files": out})

        if req.method == "POST" and "/drive/v3/files" in url and "upload/drive/v3" not in url:
            body = json.loads(req.content.decode("utf-8"))
            fid = _next_id("fld")
            folders[(body["parents"][0], body["name"])] = fid
            return httpx.Response(200, json={"id": fid})

        if req.method == "POST" and "/upload/drive/v3/files" in url:
            raw = req.content
            parts = raw.split(b"\r\n\r\n")
            meta = json.loads(parts[1].split(b"\r\n--")[0].decode("utf-8"))
            payload = parts[2].split(b"\r\n--")[0]
            fid = _next_id("file")
            files_db[fid] = {
                "id": fid,
                "parent": meta["parents"][0],
                "name": meta["name"],
                "mimeType": "application/octet-stream",
                "size": str(len(payload)),
                "modifiedTime": "2026-12-01T14:30:00Z",
                "content": payload,
            }
            return httpx.Response(200, json={"id": fid})

        if req.method == "PATCH" and "/upload/drive/v3/files/" in url:
            fid = req.url.path.rsplit("/", 1)[-1]
            files_db[fid]["content"] = req.content
            files_db[fid]["size"] = str(len(req.content))
            return httpx.Response(200, json={"id": fid})

        if req.method == "GET" and "alt=media" in url:
            fid = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, content=files_db[fid]["content"])

        return httpx.Response(404, json={"error": "unhandled"})

    mock_client = httpx.Client(transport=httpx.MockTransport(_handler))
    remote = create_storage_backend(
        "gdrive_rest_v3",
        "gdrive://NLM_Hub",
        access_token_getter=lambda: "fake-drive-token",
        root_folder_id="hub_root_id",
        client=mock_client,
    )
    assert isinstance(remote, GDriveRestBackend)
    assert isinstance(remote, StorageBackend)
    assert remote.is_available() is True
    with pytest.raises(ValueError):
        remote.resolve_safe("../secret.json")

    remote.ensure_dir("02_Topics/Alpha")
    remote.write_bytes_atomic("02_Topics/Alpha/note.md", b"v1-bytes")
    assert remote.read_bytes("02_Topics/Alpha/note.md") == b"v1-bytes"
    # Atomic overwrite via PATCH
    remote.write_bytes_atomic("02_Topics/Alpha/note.md", b"v2-updated")
    assert remote.read_bytes("02_Topics/Alpha/note.md") == b"v2-updated"
    entries = remote.list_entries("02_Topics/Alpha")
    assert len(entries) == 1 and entries[0].name == "note.md" and entries[0].size == len(b"v2-updated")

    with pytest.raises(ValueError):
        create_storage_backend("invalid_backend_kind", isolated_env["hub"])

    # 2. Heartbeat config returns extension_dir, reveal-path allows browser_extension, diagnostics lists supported_backends
    with TestClient(app) as client:
        hb = client.get("/api/accounts/heartbeat-config").json()
        assert hb["extension_dir"] and Path(hb["extension_dir"]).name == "browser_extension"
        assert asyncio.run(_is_allowed_reveal_path(Path(hb["extension_dir"]))) is True

        diag = client.get("/api/system/diagnostics").json()
        assert diag["storage_backend"]["mode"] == "local_drivefs"
        assert "gdrive_rest_v3" in diag["storage_backend"]["supported_backends"]

    # 3. PyInstaller spec bundles converged ecosystem packages and browser_extension
    spec_text = Path("build/notebooklm_fleet.spec").read_text(encoding="utf-8")
    for required in ("notebooklm_unified_api", "colab_cloud_relay", "browser_extension", "docs"):
        assert required in spec_text









