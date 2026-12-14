# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for NotebookLM-Fleet Windows x64 Desktop Application."""

import importlib.util
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent

# uv 的可编辑安装会用 finder 解析包，模块图分析仍需显式提供包根目录。
search_paths = [str(ROOT)]
for module in ("notebooklm_unified_api", "colab_cloud_relay"):
    package = importlib.util.find_spec(module)
    if not package or not package.origin:
        raise RuntimeError(f"请先安装桌面生态依赖 {module}")
    source_root = Path(package.origin).resolve().parents[1]
    if not (source_root / module / "__init__.py").is_file():
        raise RuntimeError(f"无法确定包位置 {module}")
    if str(source_root) not in search_paths:
        search_paths.append(str(source_root))

# 与启动器及本地服务共用版本，并写入 Windows 文件属性。
import json
import runpy
import tomllib
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

version = runpy.run_path(str(ROOT / "app" / "__init__.py"))["__version__"]
assert version == tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
assert json.loads((ROOT / "browser_extension/manifest.json").read_text("utf-8"))["version"] == "2.1.0"
parts = tuple(int(n) for n in version.split(".")) + (0,)
win_version = VSVersionInfo(
    ffi=FixedFileInfo(filevers=parts, prodvers=parts, mask=0x3F, flags=0x0, OS=0x40004,
                      fileType=0x1, subtype=0x0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable("080404B0", [
            StringStruct("CompanyName", "NotebookLM-Fleet Open Source"),
            StringStruct("FileDescription", "NotebookLM-Fleet 桌面客户端"),
            StringStruct("FileVersion", version),
            StringStruct("InternalName", "NotebookLM-Fleet"),
            StringStruct("OriginalFilename", "NotebookLM-Fleet.exe"),
            StringStruct("ProductName", "NotebookLM-Fleet"),
            StringStruct("ProductVersion", version),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0804, 1200])]),
    ],
)

# 一份离线锁决定需要封装的模块和原生 Web 资源。内容漂移时在构建前停止。
core_assets, core_modules = runpy.run_path(str(ROOT / "scripts/vendor_fleet_core.py"))["bundle"](ROOT)
datas = [(str(ROOT / name), Path(name).parent.as_posix()) for name in core_assets] + [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "docs" / "learn"), "docs/learn"),
    (str(ROOT / "browser_extension"), "browser_extension"),
    (str(ROOT / "scripts" / "install_autostart_task.ps1"), "scripts"),
    (str(ROOT / "docs" / "WINDOWS_CLIENT.md"), "docs"),
    (str(ROOT / "app" / "schema.sql"), "app"),
    (str(ROOT / "build" / "assets" / "app.ico"), "build/assets"),
    (str(ROOT / "build" / "assets" / "app.png"), "build/assets"),
]
binaries = []
hiddenimports = [
    *core_modules,
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "aiosqlite",
    "httpx",
    "httpcore",
    "websockets",
    "pydantic_settings",
    "multipart",
    "python_multipart",
    "socks",
    "socksio",
    "cryptography.hazmat.primitives.ciphers.aead",
    "cryptography.hazmat.primitives.kdf.scrypt",
    "playwright.async_api",
    "playwright.sync_api",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "pystray",
    "pystray._win32",
    "PIL",
    "PIL.Image",
    "win32api",
    "win32con",
    "win32gui",
    "win32event",
    "winerror",
]

_SKIP_PREFIXES = (
    "mcp.cli",
    "playwright",
    "webview.platforms.cocoa",
    "webview.platforms.gtk",
    "webview.platforms.qt",
    "webview.platforms.android",
    "webview.platforms.cef",
)


def _keep_submod(name: str) -> bool:
    if name == "tests" or name.endswith(".tests") or ".tests." in name:
        return False
    return not any(name == p or name.startswith(p + ".") for p in _SKIP_PREFIXES)


for pkg in (
    "notebooklm",
    "notebooklm_unified_api",
    "colab_cloud_relay",
    "fastmcp",
    "mcp",
    "webview",
    "clr_loader",
    "pythonnet",
    "certifi",
    "truststore",
):
    try:
        pkg_datas, pkg_bins, pkg_mods = collect_all(pkg, filter_submodules=_keep_submod, on_error="ignore")
        datas.extend(pkg_datas)
        binaries.extend(pkg_bins)
        hiddenimports.extend(pkg_mods)
    except Exception:
        hiddenimports.extend(collect_submodules(pkg, filter=_keep_submod, on_error="ignore"))

# Deduplicate hiddenimports preserving order
hiddenimports = list(dict.fromkeys(hiddenimports))

a = Analysis(
    [str(ROOT / "desktop_launcher.py")],
    pathex=search_paths,
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "_pytest",
        "mcp.cli",
        "webview.platforms.cocoa",
        "webview.platforms.gtk",
        "webview.platforms.qt",
        "webview.platforms.android",
    ],
    noarchive=False,
)

# 分发元数据可能按整个目录收集。展开后再剔除开发机安装来源和 uv 缓存位置。
a.datas = [entry for entry in a.datas if Path(entry[0]).name.lower() not in {"direct_url.json", "uv_cache.json"}]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="NotebookLM-Fleet",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    version=win_version,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "build" / "assets" / "app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="NotebookLM-Fleet",
)
