"""桌面设置共用的配置约束与登录自启入口。"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from fastapi import HTTPException

from .net_env import proxy_url
from .studio_rules import POLICIES
from .win_runtime import get_resource_path, detect_google_drive_mounts

BOOLEAN_KEYS = {"browser_usage_enabled", "browser_auto_register", "tray_notifications", "borrow_auto_grant", "cinematic_chinese"}
OPTIONS = {
    "theme_mode": {"atelier", "obsidian", "system"},
    "quota_reference_port": {""} | {str(port) for port in range(8765, 8776)},
    "window_close_action": {"tray", "exit"},
    "network_mode": {"system", "direct", "manual"},
    "borrow_strategy": set(POLICIES),
}
STORAGE_KEYS = {"workspace_root", "drive_library_root", "drive_hub_root"}
MIGRATABLE_KEYS = frozenset({
    "theme_mode", "font_scale", "tray_notifications", "window_close_action",
    "browser_auto_register", "browser_max_slots", "browser_sync_minutes",
    "borrow_strategy", "borrow_auto_grant", "borrow_safety_buffer_pct", "max_studio_slots",
    "poll_interval_min", "safety_buffer_pct", "default_language", "cinematic_chinese",
})


def validate_changes(changes: dict[str, str], current: dict[str, str]) -> dict[str, str]:
    for key, value in list(changes.items()):
        if key in OPTIONS and value not in OPTIONS[key]:
            raise HTTPException(422, f"设置值无效，请核对 {key}")
        if key == "quota_reference_account_ids" and value:
            if any(not part.isascii() or not part.isdecimal() for part in value.split(",")):
                raise HTTPException(422, "额度参考账号列表无效")
        if key == "browser_usage_request" and value and (len(value) > 48 or not value.isascii() or not value.isdecimal()):
            raise HTTPException(422, "用量刷新请求无效")
        if key in BOOLEAN_KEYS:
            if value.lower() not in {"true", "false"}:
                raise HTTPException(422, f"开关值无效，请核对 {key}")
            changes[key] = value.lower()
        if key in STORAGE_KEYS and value != current.get(key):
            folder = Path(value.strip())
            if not folder.is_absolute() or not folder.is_dir():
                raise HTTPException(422, "请选取现有文件夹的绝对路径")
            resolved = folder.resolve()
            if os.name == "nt" and resolved.drive.casefold() != "d:" and not any(
                    resolved.is_relative_to(Path(m["path"]).resolve()) for m in detect_google_drive_mounts()):
                raise HTTPException(422, "工作与归档目录请选择 D 盘或已挂载的云盘")
            changes[key] = str(resolved)
    if "network_proxy_url" in changes or "network_mode" in changes:
        merged = {**current, **changes}
        value = merged.get("network_proxy_url", "").strip()
        try:
            if value or merged["network_mode"] == "manual":
                changes["network_proxy_url"] = proxy_url(value)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if "safety_buffer_pct" in changes:
        changes.setdefault("borrow_safety_buffer_pct", changes["safety_buffer_pct"])
    return changes


def _run_startup_script(enable: bool | None) -> dict:
    if sys.platform != "win32":
        return {"available": False, "enabled": False, "note": "仅 Windows 支持登录自启"}
    script = get_resource_path("scripts/install_autostart_task.ps1")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not script.is_file() or not powershell.is_file():
        raise RuntimeError("缺少登录自启脚本或 Windows PowerShell")
    argv = [str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(script), "-Desktop"]
    if enable is None:
        argv.append("-Status")
    elif not enable:
        argv.append("-Uninstall")
    result = subprocess.run(argv, cwd=str(script.parent), stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=80, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("未能访问 Windows 计划任务，请检查当前用户权限")
    try:
        response = json.loads(result.stdout.decode("utf-8-sig").strip().splitlines()[-1])
        if type(response["enabled"]) is not bool:
            raise ValueError
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise RuntimeError("无法确认自启状态") from exc
    if enable is not None and response["enabled"] != enable:
        raise RuntimeError("Windows 计划任务回读结果与请求不符")
    return {"available": True, "enabled": response["enabled"], "name": "NotebookLM-Fleet-Desktop"}


async def startup_status(enable: bool | None = None) -> dict:
    try:
        return await asyncio.to_thread(_run_startup_script, enable)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            note = "Windows 未及时响应，请重试查询登录自启状态"
        elif isinstance(exc, RuntimeError):
            note = str(exc)
        else:
            note = f"Windows 计划任务服务不可用（{getattr(exc, 'winerror', None) or 'IO'}）"
        if enable is not None:
            raise HTTPException(409, note) from exc
        return {"available": False, "enabled": None, "note": note}
