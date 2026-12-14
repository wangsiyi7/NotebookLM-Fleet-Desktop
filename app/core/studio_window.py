"""带本机辅助栏的独立 WebView2。远端控件不注册宿主对象或脚本桥。"""
from __future__ import annotations

import hashlib
import re
import subprocess
import threading
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from ..adapters import browser_takeover
from ..config import get_data_dir
from .browser_profiles import scan_profiles
from .win_runtime import sanitize_windows_filename

TRUSTED = frozenset({"notebook.google.com", "notebooklm.google.com", "accounts.google.com"})


def allowed_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and url.hostname in TRUSTED and url.port in (None, 443)
                and url.username is None and url.password is None
                and not any(c in value for c in "\\\r\n\t\0"))
    except (TypeError, ValueError):
        return False


def studio_url(remote: str, email: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", remote):
        raise ValueError("无法识别笔记本编号")
    return "https://notebook.google.com/notebook/" + quote(remote, safe="") + "?" + urlencode({"authuser": email})


def profile_dir(profile: str, *, embedded: bool = True) -> Path:
    if not profile or profile in {".", ".."} or re.search(r'[\\/:*?"<>|\x00-\x1f]', profile):
        raise ValueError("请先核对账号配置名")
    home = get_data_dir().resolve()
    root = (home / ("webview_profiles" if embedded else "studio_external")).resolve()
    label = sanitize_windows_filename(profile, 80)
    if label != profile or not re.fullmatch(r"[a-z0-9._@+-]+", profile):
        label = "profile-" + hashlib.sha256(profile.encode()).hexdigest()[:24]
    path = (root / label).resolve()
    if root.parent != home or path.parent != root or path.name != label:
        raise ValueError("账号目录不可用")
    path.mkdir(parents=True, exist_ok=True)
    return path


def external(account: dict, url: str, mode: str) -> str:
    if not allowed_url(url):
        raise ValueError("不受信任的网页地址")
    kind = "edge" if mode == "edge_profile" else account.get("preferred_browser") or "edge"
    browser, exe = browser_takeover.find_browser_executable(kind if kind in ("edge","chrome") else "edge")
    if mode == "edge_profile":
        if browser != "edge":
            raise ValueError("未找到 Microsoft Edge")
        profiles = next(b["profiles"] for b in scan_profiles() if b["browser_kind"] == "edge")
        match = next((p["directory"] for p in profiles if p["email"] == account["email"].lower()
                      and re.fullmatch(r"(?:Default|Profile [0-9]+)", p["directory"])), None)
        options = ["--profile-directory=" + match] if match else []
    else:
        options = ["--user-data-dir=" + str(profile_dir(account["nlm_profile"], embedded=False)),
                   "--no-first-run", "--no-default-browser-check"]
    subprocess.Popen([str(exe), *options, "--new-window", url])
    return browser


class StudioWindow:
    """PyWebView 承载受信任的本机面板，单独的 WebView2 仅用于指定账号。"""

    def __init__(self, controller, session_id: str, account: dict | None, url: str, on_closed):
        self.controller = controller
        self.session_id = session_id
        self.url = url
        self.diagnostic = account is None
        if self.diagnostic:
            from .maintenance import directory
            self.folder = directory("webview_check")
        else:
            self.folder = profile_dir(account["nlm_profile"])
        self.on_closed = on_closed
        self.alias = account["alias"] if account is not None else "内嵌 Edge 检查"
        self.window = None
        self.remote = None
        self.ready = threading.Event()
        self.initialized = False
        self.host = ""
        self.loaded = False
        self.last_error = None
        self.blocked = False

    def open(self) -> None:
        import webview
        from System import Action

        if not allowed_url(self.url):
            raise ValueError("不受信任的网页地址")
        panel = "webview-check.html" if self.diagnostic else f"studio.html?session={self.session_id}"
        address = f"{self.controller.base_url}/static/{panel}"
        self.window = webview.create_window(
            title=f"Studio · {self.alias} · NotebookLM Fleet", url=address,
            width=1420, height=920, min_size=(940, 620), text_select=True, zoomable=True,
        )
        if self.window is None:
            raise RuntimeError("无法创建工作区窗口")
        self.controller.child_windows.append(self.window)
        self.window.events.closed += self._closed
        try:
            if not self.window.events.shown.wait(90) or not self.window.native:
                raise RuntimeError("原生工作区窗口未就绪")
            if not self.window.events.loaded.wait(110):
                raise RuntimeError("工作区辅助栏加载超时")
            self.scale = max(1.0, min(4.0, float(self.window.evaluate_js("window.devicePixelRatio") or 1)))
            self.window.native.Invoke(Action(self._attach))
            if not self.ready.wait(110) or not self.initialized:
                raise RuntimeError(self.last_error or "独立 WebView2 初始化超时")
        except Exception:
            self.window.destroy()
            raise

    def _attach(self):
        from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2
        from System.Windows.Forms import DockStyle

        host = self.window.native
        side = host.browser.webview
        side.Dock = DockStyle.Left
        side.Width = int(324 * self.scale)
        view = WebView2()
        props = CoreWebView2CreationProperties()
        props.UserDataFolder = str(self.folder)
        props.set_IsInPrivateModeEnabled(self.diagnostic)
        view.CreationProperties = props
        view.Dock = DockStyle.Fill
        host.Controls.Add(view)
        view.BringToFront()
        self.remote = view
        view.CoreWebView2InitializationCompleted += self._ready
        view.EnsureCoreWebView2Async(None)

    def _ready(self, sender, event):
        try:
            if not event.IsSuccess:
                self.last_error = "无法初始化独立的 WebView2 用户目录"
                return
            core = sender.CoreWebView2
            core.Settings.AreHostObjectsAllowed = False
            core.Settings.IsWebMessageEnabled = False
            core.Settings.AreDevToolsEnabled = False
            core.NavigationStarting += self._navigating
            core.NavigationCompleted += self._navigated
            core.NewWindowRequested += self._popup
            core.DownloadStarting += self._download
            core.Navigate(self.url)
            self.initialized = True
        except Exception as exc:
            self.last_error = f"原生浏览器加载失败（{type(exc).__name__}）"
        finally:
            self.ready.set()

    def _navigating(self, sender, event):
        self.loaded = False
        if not allowed_url(str(event.Uri)):
            event.Cancel = True
            self.blocked = True
            return
        self.blocked = False
        self.host = urlsplit(str(event.Uri)).hostname or ""

    def _navigated(self, sender, event):
        if event.IsSuccess and allowed_url(str(sender.Source)):
            self.loaded = True
            self.host = urlsplit(str(sender.Source)).hostname or ""
            self.last_error = None
        elif not self.blocked:
            self.last_error = "页面尚未载入，请检查网络后重新打开"

    def _popup(self, sender, event):
        event.Handled = True
        if allowed_url(str(event.Uri)):
            sender.Navigate(str(event.Uri))
        else:
            self.blocked = True

    def _download(self, sender, event):
        if self.diagnostic:
            event.Cancel = True
            return
        from .maintenance import allocate
        suggested = Path(str(event.ResultFilePath))
        suffix = suggested.suffix.lower()
        if suffix not in {".pdf", ".mp4", ".mp3", ".m4a", ".wav", ".png", ".jpg", ".zip", ".pptx", ".csv", ".txt"}:
            event.Cancel = True
            self.last_error = "不支持该下载格式"
            return
        path = allocate("studio_downloads", sanitize_windows_filename(suggested.stem, 60), suffix)
        event.ResultFilePath = str(path)

    def reload(self) -> None:
        from System import Action

        if not self.initialized or self.remote is None:
            raise RuntimeError("工作区未就绪")
        self.window.native.Invoke(Action(lambda: self.remote.CoreWebView2.Navigate(self.url)))

    def _closed(self, *_):
        self.initialized = False
        self.ready.set()
        self.controller.studio_windows.pop(self.session_id, None)
        if self.window in self.controller.child_windows:
            self.controller.child_windows.remove(self.window)
        self.on_closed()
        self.remote = None
