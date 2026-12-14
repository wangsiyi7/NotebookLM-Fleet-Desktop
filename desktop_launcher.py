"""Windows x64 desktop entrypoint for NotebookLM-Fleet (PyWebView2 + System Tray + Embedded FastAPI)."""

from __future__ import annotations

import argparse
import ctypes
from contextlib import ExitStack, contextmanager
import hashlib
import http.client
import json
import logging
import multiprocessing
import os
import re
import socket
import stat
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from app import __version__
from app.core.win_runtime import (
    ensure_safe_stdio,
    get_default_data_dir,
    get_resource_path,
    is_frozen,
    reveal_in_explorer,
)

ERROR_ALREADY_EXISTS = 183
MUTEX_NAME = "Local\\NotebookLMFleetDesktopMutex"
logger = logging.getLogger("notebooklm_fleet.desktop")


def _checked(path: Path) -> Path:
    """先检查绝对路径和全部父目录，再让应用创建任何数据文件。"""
    if (not path.is_absolute() or path == Path(path.anchor) or ".." in path.parts
            or (os.name == "nt" and (path.drive.lower() != "d:" or ":" in str(path)[2:]))):
        raise ValueError("请指定 D 盘独立的绝对路径")
    for current in (*reversed(path.parents), path):
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("工作区不能经过链接或重解析点")
    return path


def _data_root() -> Path:
    from app.config import get_settings

    cfg = get_settings()
    if cfg.fleet_db_path:
        _checked(Path(cfg.fleet_db_path))
    return _checked(Path(cfg.fleet_data_dir) if cfg.fleet_data_dir else get_default_data_dir())


def _configure_runtime() -> None:
    root = _data_root()
    home = os.environ.get("NOTEBOOKLM_HOME", "").strip()
    if home and (os.name != "nt" or Path(home).drive.lower() == "d:"):
        sdk = _checked(Path(home))
    else:
        sdk = _checked(root / "notebooklm")
    if root == sdk or root.is_relative_to(sdk):
        raise ValueError("SDK 需要单独的数据目录")
    os.environ["NOTEBOOKLM_HOME"] = str(sdk)
    # 外部 CLI 的临时授权和默认账号不能凌驾于当前客户端选择的独立配置。
    os.environ.pop("NOTEBOOKLM_AUTH_JSON", None)
    os.environ.pop("NOTEBOOKLM_PROFILE", None)
    _desktop_mutex_name(root)
    if is_frozen():
        temp = _checked(root / "tmp")
        temp.mkdir(parents=True, exist_ok=True)
        os.environ["TEMP"] = os.environ["TMP"] = str(temp)


def _desktop_mutex_name(root: Path) -> str:
    """只有验收器创建的隔离子进程可使用专用锁。标记不完整时禁止退回生产锁。"""
    parent = os.environ.get("FLEET_ACCEPTANCE_ROOT")
    nonce = os.environ.get("FLEET_ACCEPTANCE_ID")
    if parent is None and nonce is None:
        return MUTEX_NAME
    if not (parent and re.fullmatch("[a-f0-9]{32}", nonce or "") and is_frozen()
            and os.environ.get("FLEET_DISABLE_WORKERS") == "1" and not os.environ.get("FLEET_DB_PATH")):
        raise ValueError("桌面验收环境无效")
    work = _checked(Path(parent))
    exe = _checked(Path(sys.executable))
    data = _checked(root)
    if (work == data or not data.is_relative_to(work) or not exe.is_relative_to(work)
            or os.environ.get("NOTEBOOKLM_HOME") != str(data / "notebooklm")):
        raise ValueError("验收数据和程序必须位于同一独立目录")
    marker = _checked(work / f"accept-{nonce}.json")
    if json.loads(marker.read_text("utf-8")) != {
        "parent": os.getppid(), "exe": str(exe), "data": str(data), "version": __version__,
    }:
        raise ValueError("验收标记与当前程序不符")
    identity = hashlib.sha256(os.path.normcase(str(data)).encode()).hexdigest()
    return f"{MUTEX_NAME}-Verification-{identity}"


def _landing(*, setup_browser: bool = False, knowledge: bool = False) -> str:
    if setup_browser:
        return "/?tab=panelLedger&connect=1"
    return "/?tab=panelKnowledge" if knowledge else "/"


def _configure_logging() -> None:
    ensure_safe_stdio()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def _runtime_port_file() -> Path:
    return _checked(_data_root() / "runtime_port.json")


def _write_runtime_port(port: int) -> Path:
    path = _runtime_port_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"port": int(port), "pid": os.getpid(), "url": f"http://127.0.0.1:{int(port)}/"}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _remove_runtime_port() -> None:
    try:
        p = _runtime_port_file()
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if int(data.get("pid") or 0) == os.getpid():
                p.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def _activate_running_instance(setup_browser: bool = False, knowledge: bool = False) -> bool:
    """向当前数据目录的桌面进程请求恢复。端口文件不能指定外部主机或跳转目标。"""
    try:
        state = json.loads(_runtime_port_file().read_text(encoding="utf-8"))
        port, pid = state["port"], state["pid"]
        if (type(port) is not int or not 1 <= port <= 65535 or type(pid) is not int or pid <= 0
                or state.get("url") != f"http://127.0.0.1:{port}/"):
            return False
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=12)
        try:
            connection.request("POST", "/api/system/activate",
                               json.dumps({"pid": pid, "setup_browser": setup_browser, "knowledge": knowledge}),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status == 200 and json.loads(response.read(256)).get("activated") is True
        finally:
            connection.close()
    except (OSError, KeyError, TypeError, AttributeError, ValueError, http.client.HTTPException):
        return False


def _acquire_single_instance_mutex(setup_browser: bool = False, knowledge: bool = False) -> Any:
    if sys.platform != "win32":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    name = _desktop_mutex_name(_data_root())
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    last_err = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(last_err)
    if last_err == ERROR_ALREADY_EXISTS:
        _release_mutex(handle)
        if not _activate_running_instance(setup_browser, knowledge):
            logger.warning("另一个桌面实例正在运行或启动中，可从托盘恢复主窗")
        return False
    return handle


def _release_mutex(handle: Any) -> None:
    if handle and sys.platform == "win32":
        try:
            ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(ctypes.c_void_p(handle))
        except Exception:  # noqa: BLE001
            pass


def _bind_loopback(port: int | None, host: str = "127.0.0.1") -> socket.socket:
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("桌面服务仅监听 127.0.0.1")
    if port is not None and (type(port) is not int or not 0 <= port <= 65535):
        raise ValueError("无效的本地端口")
    for number in range(8765, 8776) if port is None else (port,):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", number))
            return sock
        except OSError:
            sock.close()
            if port is not None:
                raise RuntimeError(f"本机端口 {port} 已占用或不可用") from None
    raise RuntimeError("8765 至 8775 没有可用的本机端口")


def _lock_file(stack: ExitStack, path: Path) -> None:
    stream = stack.enter_context(_checked(path).open("a+b"))
    stream.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise RuntimeError("此工作区或台账已有服务运行，请从原实例打开") from None


@contextmanager
def _workspace_lock():
    """桌面与无窗口模式共用进程锁。进程关闭后自动释放，保留锁文件避免抢锁竞态。"""
    from app.config import get_db_path, get_settings

    root = _data_root()
    root.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        _lock_file(stack, root / ".fleet-runtime.lock")
        cfg = get_settings()
        paths = {_checked(get_db_path(cfg))}
        if cfg.fleet_db_path:
            paths.add(_checked(Path(cfg.fleet_db_path)))
        for db in sorted(paths):
            db.parent.mkdir(parents=True, exist_ok=True)
            _lock_file(stack, db.with_name(db.name + ".runtime.lock"))
        # 正在运行的旧版没有文件锁，避免覆盖同一数据目录的活跃端口记录。
        marker = _checked(root / "runtime_port.json")
        if marker.is_file():
            try:
                state = json.loads(marker.read_text("utf-8"))
                port = state["port"]
                if (type(port) is int and 1 <= port <= 65535
                        and state.get("url") == f"http://127.0.0.1:{port}/"):
                    with socket.create_connection(("127.0.0.1", port), timeout=1):
                        raise RuntimeError("当前数据目录的原服务仍在监听，请先核对已运行的客户端")
            except (OSError, KeyError, TypeError, ValueError):
                pass
        yield


def _wait_for_health(port: int, server: Any, thread: threading.Thread, timeout_sec: float = 75) -> bool:
    deadline = time.monotonic() + timeout_sec
    while thread.is_alive() and time.monotonic() < deadline:
        if server.started:
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            try:
                connection.request("GET", "/api/health")
                response = connection.getresponse()
                if (response.status == 200 and json.loads(response.read(256)) ==
                        {"service": "notebooklm-fleet", "status": "ok"} and thread.is_alive()):
                    return True
            except (OSError, ValueError, http.client.HTTPException):
                pass
            finally:
                connection.close()
        time.sleep(0.15)
    return False


def _load_tray_image() -> Any:
    from PIL import Image, ImageDraw

    for rel in ("build/assets/app.png", "build/assets/app.ico"):
        p = get_resource_path(rel)
        if p.exists():
            try:
                return Image.open(p).convert("RGBA")
            except Exception:  # noqa: BLE001
                pass

    img = Image.new("RGBA", (64, 64), (19, 111, 99, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([14, 12, 50, 52], radius=6, fill=(246, 244, 238, 255))
    return img


class DesktopController:
    """Bridges FastAPI `/api/system/*` actions with the live PyWebView window manager."""

    def __init__(self, base_url: str, server: Any) -> None:
        self.base_url = base_url.rstrip("/")
        self.server = server
        self.main_window: Any = None
        self.child_windows: list[Any] = []
        self.tray_icon: Any = None
        self.tray_active = False
        self.shutdown_requested = False
        self._tray_hint_shown = False
        self.studio_windows: dict[str, Any] = {}
        self.close_to_tray = True
        self.tray_notifications = True

    def apply_settings(self, settings: dict[str, str]) -> None:
        self.close_to_tray = settings.get("window_close_action", "tray") == "tray"
        self.tray_notifications = settings.get("tray_notifications", "true") == "true"

    def open_studio_window(self, session_id: str, account: dict | None, url: str, on_closed: Any) -> None:
        from app.core.studio_window import StudioWindow

        if not self.main_window or self.shutdown_requested:
            raise RuntimeError("桌面主窗未就绪")
        studio = StudioWindow(self, session_id, account, url, on_closed)
        self.studio_windows[session_id] = studio
        try:
            studio.open()
        except Exception:
            self.studio_windows.pop(session_id, None)
            raise

    def show_main_window(self, path: str | None = None) -> None:
        if self.main_window is None:
            url = f"{self.base_url}{path or '/'}"
            webbrowser.open(url)
            return
        try:
            if path:
                self.main_window.load_url(f"{self.base_url}{path}")
            self.main_window.restore()
            self.main_window.show()
        except Exception:  # noqa: BLE001
            try:
                self.main_window.show()
            except Exception:  # noqa: BLE001
                pass

    def open_child_window(self, path: str, title: str, width: int = 1280, height: int = 840) -> bool:
        try:
            import webview

            target_url = f"{self.base_url}{path}"
            win = webview.create_window(
                title=title,
                url=target_url,
                width=width,
                height=height,
                min_size=(820, 560),
                text_select=True,
                zoomable=True,
            )
            if win is not None:
                self.child_windows.append(win)
                try:
                    def _on_child_closed(_win: Any = win) -> None:
                        try:
                            self.child_windows.remove(_win)
                        except ValueError:
                            pass

                    win.events.closed += _on_child_closed
                except Exception:  # noqa: BLE001
                    pass
                return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to open child window %s: %s", path, exc)
        return False

    def pick_folder(self, initial_dir: str | None = None, title: str = "选择文件夹") -> str | None | bool:
        if self.main_window is None:
            return False
        try:
            import webview

            dlg_type = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
            directory = str(initial_dir or "")
            if directory and not Path(directory).exists():
                directory = ""
            res = self.main_window.create_file_dialog(dlg_type, directory=directory)
            if isinstance(res, (list, tuple)):
                return str(res[0]) if res else None
            return str(res) if res else None
        except Exception:  # noqa: BLE001
            return False

    def notify_minimized_once(self) -> None:
        if self.tray_notifications and not self._tray_hint_shown and self.tray_icon is not None:
            self._tray_hint_shown = True
            try:
                self.tray_icon.notify(
                    "后台继续运行额度轮询与跨云传输，右键托盘图标可重新打开或退出。",
                    "NotebookLM-Fleet 已最小化至系统托盘",
                )
            except Exception:  # noqa: BLE001
                pass

    def shutdown_all(self) -> None:
        if self.shutdown_requested:
            return
        self.shutdown_requested = True
        try:
            if self.tray_icon is not None:
                self.tray_icon.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            import webview

            for w in list(getattr(webview, "windows", []) or []):
                try:
                    w.destroy()
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
        # 服务在 WebView2 窗口循环退出后统一收尾，避免与仍在提交的本地请求竞争。


@contextmanager
def _backend(port: int | None, host: str = "127.0.0.1"):
    # Uvicorn 默认先运行 lifespan 再绑定端口。预先独占套接字，避免启动冲突时恢复或派发任务。
    with _bind_loopback(port, host) as listener, _workspace_lock():
        import uvicorn
        from app.main import app as fastapi_app

        chosen = listener.getsockname()[1]
        fastapi_app.state.bound_port = chosen
        config = uvicorn.Config(fastapi_app, host="127.0.0.1", port=chosen, workers=1,
                                proxy_headers=False, log_config=None, access_log=False,
                                timeout_graceful_shutdown=10)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]},
                                  name="uvicorn-server", daemon=True)
        thread.start()
        try:
            if not _wait_for_health(chosen, server, thread):
                raise RuntimeError("本次启动的本机服务未就绪")
            _write_runtime_port(chosen)
            yield f"http://127.0.0.1:{chosen}", server, thread, fastapi_app
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            _remove_runtime_port()


def _open_hub_folder_sync() -> None:
    try:
        from app.config import get_data_dir, get_db_path
        import sqlite3

        db_p = get_db_path()
        target: Path = get_data_dir()
        if db_p.exists():
            conn = sqlite3.connect(str(db_p), timeout=5.0)
            try:
                cur = conn.execute("SELECT value FROM app_settings WHERE key = 'drive_hub_root'")
                row = cur.fetchone()
                if row and row[0]:
                    candidate = Path(str(row[0]))
                    if candidate.exists():
                        target = candidate
            finally:
                conn.close()
        reveal_in_explorer(target)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Open hub folder failed: %s", exc)


def _start_tray_background(controller: DesktopController) -> bool:
    try:
        import pystray

        from app.config import get_data_dir

        menu = pystray.Menu(
            pystray.MenuItem(
                "打开主控台窗口",
                lambda _icon, _item: controller.show_main_window(),
                default=True,
            ),
            pystray.MenuItem(
                "知识工作区",
                lambda _icon, _item: controller.show_main_window(_landing(knowledge=True)),
            ),
            pystray.MenuItem(
                "网盘互通 (百度 ⇄ Google)",
                lambda _icon, _item: controller.show_main_window("/?tab=panelBridge"),
            ),
            pystray.MenuItem(
                "笔记本全景与 Studio 占比",
                lambda _icon, _item: controller.show_main_window("/?tab=panelNotebooks"),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "在系统浏览器中打开",
                lambda _icon, _item: webbrowser.open(controller.base_url + "/"),
            ),
            pystray.MenuItem(
                "打开数据目录",
                lambda _icon, _item: reveal_in_explorer(get_data_dir()),
            ),
            pystray.MenuItem(
                "打开 Google Drive Hub (NLM_Hub)",
                lambda _icon, _item: _open_hub_folder_sync(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "退出 NotebookLM-Fleet",
                lambda _icon, _item: controller.shutdown_all(),
            ),
        )
        icon = pystray.Icon(
            "NotebookLM-Fleet",
            _load_tray_image(),
            f"NotebookLM-Fleet v{__version__}",
            menu,
        )
        controller.tray_icon = icon
        icon.run_detached()
        controller.tray_active = True
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("System tray unavailable: %s", exc)
        controller.tray_active = False
        return False


def _launch_browser_app_fallback(target: str, controller: DesktopController) -> None:
    from app.adapters.browser_takeover import find_chrome_executable, find_edge_executable
    import subprocess

    exe = find_edge_executable() or find_chrome_executable()
    if exe is not None:
        from app.core.maintenance import directory
        flags = [f"--app={target}", "--window-size=1400,900", "--no-first-run", "--no-default-browser-check",
                 f"--user-data-dir={directory('desktop_fallback')}"]
        subprocess.Popen([str(exe), *flags])
    else:
        webbrowser.open(target)

    while not controller.shutdown_requested and controller.server.started:
        time.sleep(0.5)


def _run_server_only(port: int | None, no_browser: bool, host: str = "127.0.0.1",
                     *, knowledge: bool = False) -> int:
    _configure_logging()
    try:
        with _backend(port, host) as (base_url, _server, thread, _app):
            target = base_url + _landing(knowledge=knowledge)
            logger.info("本机工作区已就绪 %s", target)
            if not no_browser:
                webbrowser.open(target)
            try:
                while thread.is_alive():
                    thread.join(timeout=0.5)
            except KeyboardInterrupt:
                pass
    except (OSError, RuntimeError, ValueError) as exc:
        logger.error("本机服务启动失败 %s", exc)
        return 1
    return 0


def _run_desktop_gui(port: int | None, *, setup_browser: bool = False, knowledge: bool = False) -> int:
    _configure_logging()
    handle = None
    try:
        handle = _acquire_single_instance_mutex(setup_browser, knowledge)
        if handle is False:
            return 0
        with _backend(port) as (base_url, server, _thread, fastapi_app):
            path = _landing(setup_browser=setup_browser, knowledge=knowledge)
            return _show_desktop(base_url, path, server, fastapi_app)
    except (OSError, RuntimeError, ValueError) as exc:
        logger.error("桌面实例启动失败 %s", exc)
        return 1
    finally:
        _release_mutex(handle)


def _show_desktop(base_url: str, path: str, server: Any, fastapi_app: Any) -> int:
    controller = DesktopController(base_url=base_url, server=server)
    fastapi_app.state.desktop_controller = controller
    import asyncio
    from app.db import get_settings_map
    controller.apply_settings(asyncio.run(get_settings_map()))
    _start_tray_background(controller)

    from app.config import get_data_dir

    # 环境覆盖会令所有原生控件使用同一用户目录。只在本进程中移除覆盖。
    os.environ.pop("WEBVIEW2_USER_DATA_FOLDER", None)
    storage_dir = get_data_dir() / "webview_cache"
    storage_dir.mkdir(parents=True, exist_ok=True)
    icon_path = get_resource_path("build/assets/app.ico")

    try:
        import webview

        webview.settings["ALLOW_FILE_URLS"] = False
        main_win = webview.create_window(
            title=f"NotebookLM-Fleet v{__version__} · 桌面工作区",
            url=base_url + path,
            width=1440,
            height=900,
            min_size=(1100, 720),
            text_select=True,
            zoomable=True,
        )
        controller.main_window = main_win

        def _on_closing() -> bool:
            if controller.close_to_tray and controller.tray_active and not controller.shutdown_requested:
                try:
                    main_win.hide()
                    controller.notify_minimized_once()
                except Exception:  # noqa: BLE001
                    pass
                return False
            controller.shutdown_all()
            return True

        main_win.events.closing += _on_closing
        webview.start(
            gui="edgechromium" if sys.platform == "win32" else None,
            private_mode=False,
            storage_path=str(storage_dir),
            icon=str(icon_path) if icon_path.exists() else None,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("WebView2 初始化失败（%s）", type(exc).__name__)
        controller.main_window = None
        if os.environ.get("FLEET_NO_BROWSER_FALLBACK") == "1":
            return 1
        if not controller.shutdown_requested:
            _launch_browser_app_fallback(base_url + path, controller)
    finally:
        controller.shutdown_all()
        fastapi_app.state.desktop_controller = None
    return 0


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    from app.core.net_env import configure_network

    try:
        _configure_runtime()
    except (OSError, ValueError) as exc:
        logger.error("本机环境不可用 %s", exc)
        return 1
    configure_network()
    args_list = list(sys.argv[1:] if argv is None else argv)

    if args_list and args_list[0] == "--mcp":
        from app.mcp_server import mcp

        mcp.run()
        return 0

    if args_list and args_list[0] in {"--nlm-login", "--nlm-cli"}:
        # notebooklm-py 0.8.6 exposes a zero-argument main(). Use the public
        # Click command's argument interface rather than passing a list to main.
        from notebooklm.notebooklm_cli import cli as nlm_cli

        if args_list[0] == "--nlm-login":
            if len(args_list) != 3 or args_list[2] not in {"chrome", "msedge", "edge"}:
                raise SystemExit("请指定本机配置名和浏览器")
            channel = "msedge" if args_list[2] == "edge" else args_list[2]
            cli_args = ["-p", args_list[1], "login", "--browser", channel, "--browser-timeout", "900"]
        else:
            cli_args = args_list[1:]
        return int(nlm_cli.main(args=cli_args, prog_name="notebooklm", standalone_mode=False) or 0)

    parser = argparse.ArgumentParser(description="NotebookLM-Fleet Desktop Launcher")
    parser.add_argument("--server-only", action="store_true", help="Run headless FastAPI backend without desktop window")
    parser.add_argument("--host", type=str, default="127.0.0.1", choices=("127.0.0.1", "localhost"), help="仅支持本机回环地址")
    parser.add_argument("--port", type=int, default=None, help="默认查找 8765 至 8775，0 由系统分配临时端口")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser in --server-only mode")
    launch = parser.add_mutually_exclusive_group()
    launch.add_argument("--knowledge", action="store_true", help="直接进入知识工作区")
    launch.add_argument("--setup-browser", action="store_true", help="打开 Edge 和 Chrome 扩展配置向导")
    parser.add_argument("--version", action="version", version=f"NotebookLM-Fleet v{__version__}")
    parsed, _unknown = parser.parse_known_args(args_list)

    if parsed.server_only:
        return _run_server_only(parsed.port, parsed.no_browser, host=parsed.host, knowledge=parsed.knowledge)
    return _run_desktop_gui(parsed.port, setup_browser=parsed.setup_browser, knowledge=parsed.knowledge)


if __name__ == "__main__":
    raise SystemExit(main())
