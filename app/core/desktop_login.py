"""Interactive, account-scoped SDK sign-in. No browser databases are opened here."""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..adapters import nlm_py_adapter
from ..config import get_settings
from ..db import fetch_one
from .quota_poller import record_usage
from .win_runtime import get_default_data_dir, is_frozen

_active: dict[int, asyncio.Task[None]] = {}
_status: dict[int, dict[str, Any]] = {}


def _inside(root: Path, path: Path) -> Path:
    raw = path.absolute()
    if (raw.drive.casefold() != "d:" or raw != raw.resolve()
            or not raw.is_relative_to(root) or any(
                p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())
                for p in (raw, *raw.parents))):
        raise HTTPException(422, "请使用 D 盘上的独立常规目录")
    return raw


def login_command(profile: str, browser: str) -> list[str]:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", profile):
        raise HTTPException(422, "请使用有效的独立账号配置名")
    channel = {"edge": "msedge", "chrome": "chrome"}.get(browser)
    if not channel:
        raise HTTPException(422, "请选择 Edge 或 Chrome")
    if is_frozen():
        return [sys.executable, "--nlm-login", profile, channel]
    return [sys.executable, "-m", "notebooklm", "-p", profile, "login",
            "--browser", channel, "--browser-timeout", "900"]


def _login_context(profile: str) -> tuple[Path, dict[str, str]]:
    root = get_settings().fleet_data_dir
    data = (Path(root) if root else get_default_data_dir()).absolute()
    _inside(data, data)
    if data == Path(data.anchor):
        raise HTTPException(422, "请提供有效的 D 盘客户端数据目录")
    home = _inside(data, data / "notebooklm")
    configured = Path(os.environ.get("NOTEBOOKLM_HOME") or home)
    if configured.absolute() != home:
        raise HTTPException(409, "请在独立的 D 盘桌面客户端完成登录")
    if not is_frozen() and not os.environ.get("NOTEBOOKLM_HOME"):
        raise HTTPException(409, "请在 D 盘桌面客户端内登录")
    temp = _inside(data, data / "tmp" / "interactive-login" / profile)
    for directory in (home, _inside(data, home / "profiles" / profile), temp):
        directory.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.pop("NOTEBOOKLM_AUTH_JSON", None)
    env.pop("NOTEBOOKLM_PROFILE", None)
    env.update(NOTEBOOKLM_HOME=str(home), TEMP=str(temp), TMP=str(temp),
               PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYINSTALLER_RESET_ENVIRONMENT="1")
    return temp, env


def status(account_id: int) -> dict[str, Any]:
    return dict(_status.get(account_id, {"state": "idle", "message": "等待本人登录"}))


async def _login(aid: int, email: str, profile: str, process: subprocess.Popen) -> None:
    try:
        deadline = asyncio.get_running_loop().time() + 960
        while process.poll() is None:
            if asyncio.get_running_loop().time() >= deadline:
                process.terminate()
                _status[aid] = {"state": "error", "message": "本次独立登录已超时，请重新打开。"}
                return
            await asyncio.sleep(1)
        code = process.returncode
        if code:
            _status[aid] = {"state": "error", "message": "登录窗口已退出或超时，请重新打开。"}
            return
        _status[aid] = {"state": "checking", "message": "正在核对已登录邮箱和真实额度…"}
        account = await fetch_one("SELECT email, nlm_profile, enabled FROM accounts WHERE id=?", (aid,))
        if not account or not account["enabled"] or (account["email"].strip().casefold(), account["nlm_profile"]) != (email, profile):
            _status[aid] = {"state": "error", "message": "台账已变动，请核对当前账号。"}
            return
        async with asyncio.timeout(90):
            data = await nlm_py_adapter.poll_account_usage(profile)
        if data.get("auth_status") != "ok" or str(data.get("email") or "").strip().casefold() != email:
            _status[aid] = {"state": "error", "message": "无法确认目标账号，请在独立窗口核对登录邮箱。"}
            return
        current = await fetch_one("SELECT email, nlm_profile, enabled FROM accounts WHERE id=?", (aid,))
        if not current or not current["enabled"] or (current["email"].strip().casefold(), current["nlm_profile"]) != (email, profile):
            _status[aid] = {"state": "error", "message": "登录期间台账已变动，已停止关联。"}
            return
        result = await record_usage(aid, data)
        if result.get("nlm_auth_status") != "ok":
            _status[aid] = {"state": "error", "message": "授权未通过核验，请在台账中复测。"}
            return
        _status[aid] = {"state": "ready", "message": "已通过邮箱和用量核验，可继续下一个账号。"}
    except Exception as exc:
        _status[aid] = {"state": "error", "message": "本机登录检查失败，请检查网络并重试。", "kind": type(exc).__name__}
    finally:
        _active.pop(aid, None)


async def start(account_id: int, browser: str) -> dict[str, Any]:
    account = await fetch_one("SELECT email, nlm_profile, enabled FROM accounts WHERE id=?", (account_id,))
    if not account or not account["enabled"]:
        raise HTTPException(404, "未找到启用的账号")
    profile, email = account["nlm_profile"], account["email"].strip().casefold()
    if not email or "@" not in email:
        raise HTTPException(422, "请先登记目标邮箱")
    command = login_command(profile, browser)
    temp, env = _login_context(profile)
    if account_id in _active:
        return status(account_id)
    if _active:
        raise HTTPException(409, "另一个账号正在登录，请先完成或关闭该窗口。")
    try:
        p = subprocess.Popen(command, cwd=temp, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        raise HTTPException(503, "无法启动 SDK 登录窗口") from exc
    _status[account_id] = {"state":"waiting", "message":"请本人在新窗口登录该邮箱。最多等待 15 分钟。"}
    _active[account_id] = asyncio.create_task(_login(account_id, email, profile, p))
    return status(account_id)
