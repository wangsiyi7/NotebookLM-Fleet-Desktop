"""离线核心完整性、更新保护与 Windows 发布资源。测试不拉取依赖。"""
from __future__ import annotations

import ast
import importlib.util
import json
import runpy
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("vendor_fleet_core", ROOT / "scripts" / "vendor_fleet_core.py")
vendor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vendor)


@pytest.fixture
def local_copy(tmp_path):
    pinned = vendor.check(ROOT)
    files = vendor.existing(ROOT)
    assert vendor.install(tmp_path, files, pinned["commit"]) == pinned
    return tmp_path, files, pinned


def test_release_modules_and_assets_are_verified(monkeypatch):
    monkeypatch.setattr(vendor.subprocess, "run", lambda *a, **kw: pytest.fail("校验不应启动 Git"))
    info = vendor.check()
    assert info["source"] == "https://github.com/wangsiyi7/NotebookLM-Fleet-Core"
    assert info["protocol"] == 1 and len(info["snapshot_sha256"]) == 64
    assets, modules = vendor.bundle()
    assert {vendor.LOCK, vendor.LICENSE} <= set(assets)
    assert {"fleet_core", "fleet_core.engine", "fleet_core.device", "fleet_core.agent"} <= set(modules)
    release = runpy.run_path(str(ROOT / "build" / "package_release.py"))
    assert set(assets) <= set(release["ASSETS"])
    assert set(modules) <= release["CORE_MODULES"]
    spec = (ROOT / "build" / "notebooklm_fleet.spec").read_text("utf-8")
    ast.parse(spec)
    assert "vendor_fleet_core.py" in spec and "*core_modules," in spec
    assert "for name in core_assets" in spec


def test_repin_add_remove_and_replay(local_copy):
    root, files, pinned = local_copy
    web = "fleet_core/web/vendor-test.html"
    upgraded = {**files, web: b"<main></main>\n"}
    new_commit = "a" * 40
    info = vendor.install(root, upgraded, new_commit)
    assert vendor.install(root, upgraded, new_commit) == info
    assert (root / web).read_bytes() == upgraded[web] and web in vendor.bundle(root)[0]
    assert info["snapshot_sha256"] != pinned["snapshot_sha256"]
    assert vendor.install(root, files, pinned["commit"]) == pinned
    assert not (root / web).exists()


@pytest.mark.parametrize("name", [
    "fleet_core/device.py", "fleet_core/extra.py", "fleet_core/.env", vendor.LICENSE, vendor.LOCK,
])
def test_local_changes_are_not_overwritten(local_copy, name):
    root, files, pinned = local_copy
    path = vendor.safe(root / name, write=True)
    path.write_bytes((path.read_bytes() if path.exists() else b"") + b"\n")
    edited = path.read_bytes()
    with pytest.raises(ValueError):
        vendor.check(root)
    with pytest.raises(ValueError):
        vendor.install(root, files, pinned["commit"])
    assert path.read_bytes() == edited


def test_unlocked_core_and_changed_commit_fail_closed(local_copy):
    root, files, pinned = local_copy
    path = vendor.safe(root / vendor.LOCK, write=True)
    path.write_text(json.dumps({**pinned, "commit": "e" * 40}), encoding="utf-8")
    with pytest.raises(ValueError):
        vendor.check(root)
    path.unlink()
    with pytest.raises(ValueError):
        vendor.install(root, files, pinned["commit"])


def test_partial_update_rolls_back(local_copy, monkeypatch):
    root, files, pinned = local_copy
    replace = vendor.replace

    def interrupt(path, before, after):
        if path.name == vendor.LOCK:
            raise PermissionError("测试锁文件被占用")
        replace(path, before, after)

    monkeypatch.setattr(vendor, "replace", interrupt)
    with pytest.raises(PermissionError):
        vendor.install(root, {**files, "fleet_core/web/additional.js": b""}, "c" * 40)
    assert vendor.check(root) == pinned


@pytest.mark.parametrize("unsafe", [
    "../outside.py", "fleet_core/../outside.py", "fleet_core/credentials.json",
    "fleet_core/web/extra/panel.js", "fleet_core/web/app.js:stream", "fleet_core/web/NUL.js",
    "fleet_core/web/app.py", "fleet_core/web/.env", "fleet_core/web/logo.svg",
    r"fleet_core\test.py", "third_party/other.py", "fleet_core/aux.py",
])
def test_snapshot_path_whitelist(unsafe):
    with pytest.raises(ValueError):
        vendor.allowed(unsafe)


def test_reject_directory_reparse_point(local_copy, monkeypatch):
    root, _, _ = local_copy
    actual = Path.lstat

    def link_status(path):
        if path == root / "fleet_core":
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return actual(path)

    monkeypatch.setattr(Path, "lstat", link_status)
    with pytest.raises(ValueError, match="重解析点"):
        vendor.check(root)


def test_require_full_revision_and_compatible_protocol():
    files = vendor.existing(ROOT)
    with pytest.raises(ValueError):
        vendor.snapshot(ROOT, "HEAD")
    changed = {**files, "fleet_core/__init__.py": b'__version__ = "1.0.0"\nPROTOCOL = 2\n'}
    with pytest.raises(ValueError, match="协议"):
        vendor.manifest(changed, "b" * 40)
