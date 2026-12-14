"""验证并组装 Windows x64 交付物。所有输出均要求为 D 盘新文件。"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import runpy
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = "NotebookLM-Fleet"
EXTENSION_VERSION = "2.1.0"
EXE = PROGRAM + ".exe"
# 与 PyInstaller 共用已验证的资源和模块清单，避免源码正常但安装包遗漏核心。
core_assets, core_modules = runpy.run_path(str(ROOT / "scripts/vendor_fleet_core.py"))["bundle"](ROOT)
ASSETS = ["build/assets/app.ico", "build/assets/app.png", "app/schema.sql",
          "scripts/install_autostart_task.ps1", "docs/WINDOWS_CLIENT.md", *core_assets]
FOLDERS = ["web", "docs/learn", "browser_extension"]
CORE_MODULES = {
    *core_modules,
    "app.api.knowledge", "app.core.knowledge", "app.core.knowledge_handoff",
    "app.core.knowledge_studio", "app.adapters.knowledge_chat",
    "app.main", "app.mcp_server", "app.core.discovery", "app.core.collaboration",
    "app.core.studio_window", "app.core.vault", "app.core.maintenance", "app.core.net_env",
    "notebooklm_unified_api.channels.official_mcp", "notebooklm_unified_api.channels.official_rest",
    "notebooklm_unified_api.config", "colab_cloud_relay.fastapi_plugin",
    "colab_cloud_relay.notebook_builder", "colab_cloud_relay.queue_engine",
    "webview.platforms.edgechromium", "webview.platforms.winforms", "pystray._win32",
}
SENSITIVE = {".env", "storage_state.json", "client_secret.json", "baidupan_auth.json",
             "runtime_port.json", "restore.active.json", "restore.pending.json",
             "direct_url.json", "uv_cache.json"}
CACHES = {"__pycache__", "chrome_profiles", "webview_cache", "webview_profiles", "oauth_tokens",
          "webview_check", "studio_external", "studio_downloads", "desktop_fallback", ".git"}
PRIVATE_SUFFIXES = (".fleetvault", ".pfx", ".p12", ".key", ".sqlite", ".sqlite3",
                    ".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite-wal", ".sqlite-shm",
                    ".sqlite3-wal", ".sqlite3-shm", "storage_state.json", "baidupan_auth.json")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def d_path(raw: Path) -> Path:
    path = raw.resolve()
    require(path.drive.lower() == "d:" and path == raw.absolute(), f"路径必须在 D 盘且不能经过链接 {raw}")
    return path


def digest(path: Path) -> str:
    with path.open("rb") as reader:
        return hashlib.file_digest(reader, "sha256").hexdigest()


def machine(path: Path) -> int:
    with path.open("rb") as stream:
        require(stream.read(2) == b"MZ", f"无效的 Windows 程序 {path.name}")
        stream.seek(60)
        offset = int.from_bytes(stream.read(4), "little")
        stream.seek(offset)
        require(stream.read(4) == b"PE\x00\x00", f"无效的 PE 文件 {path.name}")
        return int.from_bytes(stream.read(2), "little")


def resources():
    for item in ASSETS:
        yield ROOT / item
    for name in FOLDERS:
        for item in (ROOT / name).rglob("*"):
            if item.is_file():
                yield item


def check_member(relative: Path) -> None:
    name = relative.name.lower()
    require(not relative.anchor and ".." not in relative.parts and ":" not in str(relative),
            f"不安全的归档路径 {relative}")
    require(not (CACHES & {p.lower() for p in relative.parts}) and name not in SENSITIVE
            and not name.startswith(".env.") and not name.endswith(PRIVATE_SUFFIXES)
            and not (name.startswith("client_secret") and name.endswith(".json")),
            f"发现运行数据或本机配置，停止发布 {relative}")


def check(version: str) -> None:
    d_path(ROOT)
    require(sys.platform == "win32" and struct.calcsize("P") == 8 and
            platform.machine().lower() in {"amd64", "x86_64"}, "请使用 Windows x64 Python")
    require(sys.flags.utf8_mode == 1, "请设置 PYTHONUTF8=1")
    d_path(Path(os.environ["TEMP"]))
    for item in ("PyInstaller", "webview", "pystray", "pythonnet", "notebooklm", "httpx",
                 "cryptography", "socksio", "socks", "PIL", "playwright", "fastmcp", "mcp",
                 "notebooklm_unified_api", "colab_cloud_relay"):
        require(importlib.util.find_spec(item) is not None, f"缺少依赖 {item}")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    packages = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))["package"]
    locked = next(p["version"] for p in packages if p["name"] == project["name"])
    require(version == runpy.run_path(str(ROOT / "app/__init__.py"))["__version__"]
            == project["version"] == locked, "版本信息不一致，请核对 pyproject、uv.lock、应用和构建参数")
    manifest = json.loads((ROOT / "browser_extension/manifest.json").read_text("utf-8"))
    require(manifest["manifest_version"] == 3 and manifest["version"] == EXTENSION_VERSION
            and "*://*.google.com/*" in manifest["host_permissions"], "扩展版本或权限不符合交付要求")
    for asset in resources():
        require(d_path(asset).is_file(), f"缺少发布文件 {asset}")
        check_member(asset.relative_to(ROOT))


def verify_modules(executable: Path) -> None:
    # 对照编译后的 PYZ 目录，防止可编辑安装在源码模式可用、成品内缺失。
    from PyInstaller.archive.readers import CArchiveReader

    exe = CArchiveReader(str(executable))
    archives = [name for name in exe.toc if name.lower().endswith(".pyz")]
    require(len(archives) == 1, "无法识别主程序的 Python 模块归档")
    modules = set(exe.open_embedded_archive(archives[0]).toc)
    missing = CORE_MODULES - modules
    require(not missing, "主程序缺少必需模块 " + ", ".join(sorted(missing)))
    print(f"已核对 {len(CORE_MODULES)} 个必需模块，程序归档共 {len(modules)} 项")


def payload_files(root: Path) -> list[Path]:
    require(machine(root / EXE) == 0x8664, "主程序必须为 AMD64")
    verify_modules(root / EXE)
    internal = root / "_internal"
    for source in resources():
        copied = internal / source.relative_to(ROOT)
        require(copied.is_file() and digest(source) == digest(copied), f"发布资源不同步 {source.name}")
    for name in ("webview/lib/Microsoft.Web.WebView2.Core.dll",
                 "webview/lib/Microsoft.Web.WebView2.WinForms.dll",
                 "webview/lib/runtimes/win-x64/native/WebView2Loader.dll",
                 "certifi/cacert.pem", "playwright/driver/node.exe"):
        require((internal / name).is_file(), f"缺少运行依赖 {name}")
    all_files = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            check_member(path.relative_to(root))
            require(not path.is_symlink() and path.resolve().is_relative_to(root), f"非法资源路径 {path}")
            all_files.append(path)
    return all_files


def portable(version: str, root: Path, output: Path, files: list[Path]) -> None:
    prefix = f"{PROGRAM}-v{version}-win64/"
    cmd = '@echo off\r\nchcp 65001 >nul\r\nset PYTHONUTF8=1\r\ncd /d "%~dp0"\r\n'
    start = 'start "" "%~dp0NotebookLM-Fleet.exe"'
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in files:
            archive.write(path, prefix + path.relative_to(root).as_posix())
        archive.writestr(prefix + "portable.flag", "portable=1\r\n")
        for label, option in (("启动桌面应用", ""), ("启动本地Web服务器", " --server-only --knowledge"),
                              ("配置浏览器扩展", " --setup-browser")):
            archive.writestr(prefix + label + ".cmd", cmd + start + option + "\r\n")
        archive.writestr(prefix + "使用说明.txt", (ROOT / "docs/WINDOWS_CLIENT.md").read_bytes())


def verify(version: str, setup: Path, portable_zip: Path, root: Path, files: list[Path]) -> None:
    require(machine(setup) in {0x14C, 0x8664}, "安装器 PE 文件无效")
    prefix = f"{PROGRAM}-v{version}-win64/"
    with zipfile.ZipFile(portable_zip, "r") as archive:
        require(archive.testzip() is None, "压缩包校验失败")
        expected = {prefix + f.relative_to(root).as_posix() for f in files}
        expected.update(prefix + f for f in ("portable.flag", "使用说明.txt", "启动桌面应用.cmd",
                                              "启动本地Web服务器.cmd", "配置浏览器扩展.cmd"))
        require(expected == set(archive.namelist()) and len(expected) == len(archive.namelist()),
                "便携版清单不一致")
        for file in files:
            rel = file.relative_to(root).as_posix()
            with archive.open(prefix + rel) as entry:
                require(hashlib.file_digest(entry, "sha256").hexdigest() == digest(file),
                        f"便携包内文件内容不一致 {rel}")
    checksum = d_path(setup.parent / "SHA256SUMS.txt")
    with checksum.open("x", encoding="ascii", newline="\n") as out:
        for path in (setup, portable_zip):
            out.write(digest(path) + "  " + path.name + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("check", "portable", "verify"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--payload", type=Path)
    args = parser.parse_args()
    check(args.version)
    if args.command == "check":
        return
    if not args.output or not args.payload:
        parser.error("请指定 --output 和 --payload")
    root, dest = d_path(args.payload), d_path(args.output)
    require(root.is_dir() and dest.is_dir() and root != dest and not dest.is_relative_to(root), "发布目录无效")
    files = payload_files(root)
    prefix = f"{PROGRAM}-v{args.version}-"
    portable_zip = d_path(dest / (prefix + "portable-win64.zip"))
    if args.command == "portable":
        portable(args.version, root, portable_zip, files)
    else:
        verify(args.version, d_path(dest / (prefix + "Setup-win64.exe")), portable_zip, root, files)


if __name__ == "__main__":
    main()
