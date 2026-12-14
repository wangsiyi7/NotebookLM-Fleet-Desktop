"""校验本机刚构建的 Windows 客户端。只运行自行构建并信任的安装器。"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib
import urllib.request
import uuid
import zipfile
from contextlib import closing
from pathlib import Path

import package_release as bundle
from package_release import d_path, digest, require

ROOT = bundle.ROOT
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
NAME = f"{bundle.PROGRAM}-v{VERSION}"
CREATE_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def report(message: str) -> None:
    print(message, flush=True)


def below(parent: Path, name: str) -> Path:
    path = d_path(parent / name)
    require(path != parent and path.is_relative_to(parent), "目录越界")
    return path


def environment(work: Path) -> dict[str, str]:
    temp = below(work, "tmp")
    temp.mkdir()
    env = dict(os.environ)
    for key in ("PYTHONPATH", "PYTHONHOME", "FLEET_DATA_DIR", "FLEET_DB_PATH", "WEBVIEW2_USER_DATA_FOLDER"):
        env.pop(key, None)
    env.update(TEMP=str(temp), TMP=str(temp), PYTHONUTF8="1", DEFAULT_MASTER_EMAIL="",
               FLEET_NO_BROWSER_FALLBACK="1",
               WORKSPACE_ROOT=str(work), DRIVE_HUB_ROOT=str(below(work, "hub")),
               DRIVE_LIBRARY_ROOT=str(below(work, "library")), FLEET_DISABLE_WORKERS="1",
               NOTEBOOKLM_HOME=str(below(work, "sdk")),
               COLAB_RELAY_CONFIG_PATH=str(below(work, "relay.json")))
    return env


def acceptance_environment(work: Path, folder: Path, data: Path, env: dict[str, str]) -> dict[str, str]:
    """验收器使用独立标记和数据目录。第二次启动需继承相同标记才能唤回测试实例。"""
    exe = below(folder, bundle.EXE)
    require(work == d_path(work) and data == d_path(data) and data != work
            and data.is_relative_to(work) and exe.is_relative_to(work) and exe.is_file()
            and not data.exists() and env.get("FLEET_DISABLE_WORKERS") == "1"
            and not env.get("FLEET_DB_PATH"), "验收程序和数据必须独立")
    nonce = uuid.uuid4().hex
    marker = below(work, f"accept-{nonce}.json")
    with marker.open("x", encoding="utf-8") as stream:
        json.dump({"parent": os.getpid(), "exe": str(exe), "data": str(data), "version": VERSION}, stream)
    return {**env, "FLEET_ACCEPTANCE_ROOT": str(work), "FLEET_ACCEPTANCE_ID": nonce,
            "NOTEBOOKLM_HOME": str(below(data, "notebooklm"))}


def require_extension_ports(own: int | None = None) -> None:
    """扩展会扫描整个范围，不能让测试浏览器自动配对日常客户端。"""
    for port in range(8765, 8776):
        if port == own:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("127.0.0.1", port))
            except OSError as exc:
                raise RuntimeError("扩展验收需要独立的 8765 至 8775 端口范围。"
                                   "保留现有服务，可去掉 --extensions 先验收桌面。") from exc


def inventory(folder: Path) -> dict[str, str]:
    result = {}
    for item in folder.rglob("*"):
        rel = item.relative_to(folder)
        bundle.check_member(rel)
        if item.is_file():
            result[rel.as_posix()] = digest(below(folder, str(rel)))
    return result


def unpack(release: Path, payload: Path, work: Path, env: dict[str, str]) -> tuple[Path, Path]:
    """验证成品与干净的 PyInstaller 输出一致。测试模式不创建卸载项和快捷方式。"""
    exe = below(release, f"{NAME}-Setup-win64.exe")
    portable = below(release, f"{NAME}-portable-win64.zip")
    expected = [f"{digest(p)}  {p.name}" for p in (exe, portable)]
    actual = below(release, "SHA256SUMS.txt").read_text("ascii").splitlines()
    require(sorted(actual) == sorted(expected), "SHA256SUMS.txt 与成品不一致")
    for path, line in zip((exe, portable), expected):
        report(f"{path.stat().st_size} 字节　{line}")
    source = {item.relative_to(payload).as_posix(): digest(item) for item in bundle.payload_files(payload)}
    extra = {"portable.flag", "启动桌面应用.cmd", "启动本地Web服务器.cmd", "配置浏览器扩展.cmd", "使用说明.txt"}
    dest = below(work, "便携 客户端")
    dest.mkdir()
    prefix = NAME + "-win64"
    app = below(dest, prefix)
    with zipfile.ZipFile(portable) as archive:
        wanted = {prefix + "/" + rel for rel in set(source) | extra}
        names = archive.namelist()
        require(wanted == set(names) and len(names) == len(wanted), "便携目录清单有误")
        for name in names:
            below(dest, name)
        archive.extractall(dest)
    portable_files = inventory(app)
    require(portable_files == {**source, **{rel: portable_files[rel] for rel in extra}},
            "便携程序与构建目录内容不同")
    require(portable_files["使用说明.txt"] == source["_internal/docs/WINDOWS_CLIENT.md"], "说明文件版本不一致")
    report("便携版已解压，文件与构建目录一致")
    installed = below(work, "安装 客户端")
    require(not installed.exists(), "安装测试目录必须不存在")
    command = [str(exe), "/FLEETEXTRACT=1", "/VERYSILENT", "/SP-", "/SUPPRESSMSGBOXES", "/NORESTART",
               "/NOICONS", "/NOCLOSEAPPLICATIONS", "/LANG=chinesesimplified", "/DIR=" + str(installed),
               "/LOG=" + str(below(work, "安装.log"))]
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    subprocess.run(command, cwd=work, env=env, startupinfo=startup, creationflags=CREATE_HIDDEN,
                   timeout=1200, check=True)
    require(inventory(installed) == source, "安装器解包结果与构建目录不一致")
    report(f"两个包均完整保留 {len(source)} 个相同文件，便携版另含 {len(extra)} 个启动和说明文件")
    report(f"主程序 SHA-256 为 {source[bundle.EXE]}")
    return app, installed


class Desktop:
    """仅操作本次启动的进程及其窗口，避免向其他客户端发送操作。"""

    def __init__(self, folder: Path, work: Path, env: dict[str, str], *, portable: bool, extensions=False):
        args = [str(below(folder, bundle.EXE))]
        self.folder = folder
        self.url = ""
        self.data = below(folder, "data") if portable else below(work, "安装版 数据")
        require(not self.data.exists(), "请在新的空目录测试")
        if not portable:
            env = {**env, "FLEET_DATA_DIR": str(self.data)}
            args += ["--setup-browser"]
        else:
            args += ["--knowledge"]
        if not extensions:
            args += ["--port", "0"]
        self.port_file = below(self.data, "runtime_port.json")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.env = acceptance_environment(work, folder, self.data, env)
        self.proc = subprocess.Popen(args, cwd=folder, env=self.env, creationflags=CREATE_HIDDEN)
        report(f"已启动 {folder.name}，进程号 {self.proc.pid}")

    def wait(self, test, label: str, timeout: int = 200):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            require(self.proc.poll() is None, f"{label} 前客户端意外退出，退出码 {self.proc.returncode}")
            try:
                value = test()
                if value:
                    return value
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            time.sleep(0.6)
        raise TimeoutError(label)

    def windows(self):
        import win32gui
        import win32process
        result = []

        def collect(handle, _):
            if win32process.GetWindowThreadProcessId(handle)[1] == self.proc.pid:
                result.append((handle, win32gui.GetWindowText(handle), win32gui.GetClassName(handle)))
            return True

        win32gui.EnumWindows(collect, 0)
        return result

    def named(self, text: str):
        import win32gui
        return next((h for h, title, _ in self.windows() if text in title and win32gui.IsWindowVisible(h)), None)

    def post(self, hwnd, *, tray=False) -> None:
        import win32con
        import win32gui
        import win32process
        require(self.proc.poll() is None and win32process.GetWindowThreadProcessId(hwnd)[1] == self.proc.pid,
                "目标窗口不属于当前验收进程")
        if tray:
            # pystray 的 Windows 托盘默认动作，由本进程持有的隐藏窗口接收。
            from pystray._util.win32 import WM_NOTIFY
            win32gui.PostMessage(hwnd, WM_NOTIFY, 0, win32con.WM_LBUTTONUP)
        else:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)

    def api(self, path: str, method="GET", payload=None):
        state = json.loads(self.port_file.read_text("utf-8"))
        require(self.url and self.proc.poll() is None and state["pid"] == self.proc.pid
                and state["url"] == self.url + "/", "当前服务与验收进程不符")
        req = urllib.request.Request(self.url + "/api/" + path, method=method,
                                     data=None if payload is None else json.dumps(payload).encode("utf-8"),
                                     headers={"Origin": self.url, "Content-Type": "application/json",
                                              "X-Fleet-Workspace": "1"})
        with self.opener.open(req, timeout=420) as response:
            require(response.status == 200 and response.geturl() == req.full_url, f"{path} 返回异常")
            return json.load(response)

    def policy(self, action):
        updates = {"tray_notifications": "false", "window_close_action": action}
        self.api("settings", "PUT", {"updates": updates})
        settings = self.api("settings")["settings"]
        require(all(settings[k] == v for k, v in updates.items()), "关闭设置回读失败")

    def knowledge(self):
        for path, mime in (("/knowledge", "text/html"), ("/knowledge-ui/workspace.js", "javascript")):
            req = urllib.request.Request(self.url + path, headers={"Origin": self.url})
            with self.opener.open(req, timeout=60) as response:
                require(response.status == 200 and response.geturl() == req.full_url
                        and mime in response.headers.get("Content-Type", "") and response.read(1),
                        f"知识工作区资源异常 {path}")
        summary = self.api("knowledge/v1/library.summary", "POST", {})
        require(summary == {"accounts": 0, "notebooks": 0, "documents": 0, "collections": 0},
                "知识工作区不是空白台账")
        report("知识工作区页面、脚本和真实空台账均已核对")

    def local_data(self):
        require(self.api("system/diagnostics")["colab_relay_mounted"], "Colab Cloud Relay 路由未挂载")
        require(self.api("official/status")["accounts"] == [], "统一 API 组件状态异常")
        report("统一 API 与 Colab Cloud Relay 路由已挂载")
        status = self.api("system/storage")
        require(status["quick_check"] and status["foreign_keys_ok"] and not status["pending_restore"]
                and status["tables"]["accounts"] == status["tables"]["tasks"] == 0,
                "新台账初始状态有误")
        backup = self.api("system/backup", "POST", {})
        path = below(self.data, "backups/" + backup["name"])
        require(path == d_path(Path(backup["path"])) and digest(path) == backup["sha256"], "备份不一致")
        vault = self.api("system/vault/export", "POST", {"passphrase": uuid.uuid4().hex})
        secured = below(self.data, vault["path"])
        require(not vault["credentials_included"] and digest(secured) == vault["sha256"]
                and secured.read_bytes().startswith(b"FLEETVAULT\x01"), "迁移包格式或校验值有误")
        diagnostics = self.api("system/diagnostics/export", "POST", {})
        with zipfile.ZipFile(below(self.data, diagnostics["path"])) as archive:
            require(archive.testzip() is None and archive.namelist(), "诊断包无效")
            for name in archive.namelist():
                bundle.check_member(Path(name))
        report("空台账一致性备份、加密迁移包与诊断导出已验证")
        startup = self.api("system/autostart")
        if not startup["available"]:
            startup = self.api("system/autostart")
        require(startup["available"] and type(startup.get("enabled")) is bool, "无法回读 Windows 自启状态")
        report("已只读核对 Windows 登录自启状态")

    def webview(self):
        endpoint = "system/webview-test"
        state = self.api(endpoint, "POST", {})
        require(state["ready"] and state["opened"], "内嵌 Edge 初始化失败")
        hwnd = self.wait(lambda: self.named("Studio · 内嵌 Edge 检查"), "原生分屏")
        try:
            def loaded():
                status = self.api(endpoint)
                require(not status["blocked"], "导航地址未通过检查")
                return status["host"] if status["loaded"] else None

            host = self.wait(loaded, "载入 Google 页面")
            require(host in {"notebook.google.com", "notebooklm.google.com", "accounts.google.com"},
                    "未到达预期主机")
            require(below(self.data, "webview_check").is_dir(), "未使用独立用户目录")
            self.api(endpoint, "POST", {})
            require(self.api("system/info")["studio_window_count"] == 1
                    and self.named("Studio · 内嵌 Edge 检查") == hwnd, "诊断窗口重复打开")
            report(f"内嵌 Edge 已加载 {host}，第二次检查复用了同一窗口")
        finally:
            self.post(hwnd)
            self.wait(lambda: not self.api(endpoint)["opened"], "关闭分屏")

    def extensions(self, info, work: Path):
        from playwright.sync_api import sync_playwright

        endpoint = "system/browser-discovery"
        ext = below(self.folder, "_internal/browser_extension")
        require(Path(self.api(endpoint)["extension_dir"]).resolve() == ext, "扩展向导未指向成品目录")
        with sync_playwright() as pw:
            chromium = d_path(Path(pw.chromium.executable_path))
            for browser, exe in (("edge", info["browsers"]["edge"]), ("chrome", chromium)):
                require(bool(exe) and Path(exe).is_file(), f"未安装 {browser} 测试浏览器")
                require_extension_ports(int(self.url.rsplit(":", 1)[-1]))
                report(f"正在使用 {browser} 的空白测试配置")
                profile = below(work, f"独立浏览器 {browser}")
                require(not profile.exists(), "临时配置目录已被占用")
                context = pw.chromium.launch_persistent_context(
                    str(profile), executable_path=str(exe), headless=True,
                    args=["--no-first-run", "--no-default-browser-check", "--disable-background-networking",
                          "--disable-crash-reporter", "--disable-breakpad", "--disable-sync",
                          "--disable-extensions-except=" + str(ext), "--load-extension=" + str(ext)],
                    ignore_default_args=["--disable-extensions"], timeout=180_000,
                )
                try:
                    errors = []
                    worker = (context.service_workers or [None])[0] or context.wait_for_event(
                        "serviceworker", timeout=150_000)
                    require(worker.url.startswith("chrome-extension://") and worker.url.endswith("/background.js"),
                            "未找到成品扩展后台")
                    page = context.pages[0]
                    page.on("pageerror", lambda e: errors.append(e))
                    page.goto(worker.url.rsplit("/", 1)[0] + "/popup.html?autosync=1",
                              wait_until="domcontentloaded", timeout=150_000)
                    page.locator("#statusBox").filter(has_text="已连接。").wait_for(timeout=360_000)
                    require(page.locator("#endpoint").inner_text() == f"桌面客户端 · {self.url}", "扩展连接了其他服务")
                    status = self.api(endpoint)["browsers"]
                    require(any(b["browser_kind"] == browser and b["connected"] for b in status),
                            "本机服务没有对应的握手记录")
                    page.locator("#automatic").uncheck()
                    page.locator("#statusBox").filter(has_text="已暂停").wait_for(timeout=60_000)
                    require(not errors, "扩展页面出现脚本错误")
                    report(f"{browser} 已完成握手、弹窗自动同步和暂停验证")
                finally:
                    context.close()
        require(self.api("dashboard")["kpis"]["accounts_total"] == 0, "空白浏览器出现了意外账号")

    def exercise(self, work: Path, webview: bool, extensions: bool):
        import win32gui

        state = self.wait(lambda: json.loads(self.port_file.read_text("utf-8")), "端口文件", 480)
        require(state["pid"] == self.proc.pid and 1 <= state["port"] <= 65535, "端口文件有误")
        require((8765 <= state["port"] <= 8775) == extensions, "桌面验收端口未按预期隔离")
        self.url = "http://127.0.0.1:" + str(state["port"])
        require(self.api("health") == {"service": "notebooklm-fleet", "status": "ok"}, "健康检查失败")
        main = self.wait(lambda: self.named(f"NotebookLM-Fleet v{VERSION}"), "桌面主窗", 360)
        info = self.api("system/info")
        require(info["is_frozen"] and info["desktop_mode"] and info["tray_active"]
                and info["arch"].lower() in ("amd64", "x86_64") and info["app_version"] == VERSION,
                "桌面版本、架构或原生托盘状态有误")
        require(d_path(Path(info["data_dir"])) == self.data and below(self.data, "fleet.db").is_file(),
                "未使用指定的验收数据目录")
        require(self.api("dashboard")["kpis"]["accounts_total"] == 0, "初始账号应为空")
        self.wait(lambda: any(below(self.data, "webview_cache").iterdir()), "主窗缓存")
        report(f"{self.url} 已启动 Windows {info['arch']} 桌面版 v{VERSION}，已确认独立台账")
        self.knowledge()
        self.local_data()
        if webview:
            self.webview()
        self.policy("tray")
        self.post(main)
        self.wait(lambda: not win32gui.IsWindowVisible(main), "隐藏至托盘")
        require(self.api("health")["status"] == "ok", "隐藏后服务中断")
        for hwnd, _, name in self.windows():
            if name.endswith("SystemTrayIcon"):
                self.post(hwnd, tray=True)
        self.wait(lambda: win32gui.IsWindowVisible(main), "托盘恢复")
        report("托盘隐藏、后台健康检查和托盘恢复通过")
        self.post(main)
        self.wait(lambda: not win32gui.IsWindowVisible(main), "再次隐藏")
        subprocess.run([str(below(self.folder, bundle.EXE)), "--knowledge"], cwd=self.folder, env=self.env,
                       timeout=180, check=True, creationflags=CREATE_HIDDEN)
        self.wait(lambda: win32gui.IsWindowVisible(main), "单实例唤回")
        require(self.api("health")["status"] == "ok" and self.named(f"NotebookLM-Fleet v{VERSION}") == main
                and json.loads(self.port_file.read_text("utf-8")) == state, "重复启动后未保留原进程、窗口和端口")
        report("重复启动已唤回原窗口，服务进程保持不变")
        if extensions:
            self.extensions(info, work)
        self.policy("exit")
        self.post(main)
        require(self.proc.wait(timeout=240) == 0 and not self.port_file.exists(), "主进程退出异常")
        db = below(self.data, "fleet.db")
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            require(conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                    and not conn.execute("PRAGMA foreign_key_check").fetchall(), "台账校验失败")
        report("进程和端口状态已清理，SQLite 完整性和外键检查均通过")

    def cleanup(self):
        if self.proc.poll() is not None:
            return
        try:
            self.policy("exit")
            for hwnd, title, _ in self.windows():
                if title.startswith(("Studio · 内嵌 Edge 检查", f"NotebookLM-Fleet v{VERSION}")):
                    self.post(hwnd)
            self.proc.wait(timeout=60)
        except Exception:
            if self.proc.poll() is None:
                report(f"异常清理，仅结束本次验收启动的进程 {self.proc.pid}")
                self.proc.terminate()
                self.proc.wait(timeout=90)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True, help="本机构建输出的发布目录")
    parser.add_argument("--payload", type=Path, required=True, help="同次构建的 PyInstaller 主程序目录")
    parser.add_argument("--work", type=Path, help="全新的 D 盘测试目录，默认自动分配")
    parser.add_argument("--desktop", action="store_true", help="依次启动两个真实桌面程序")
    parser.add_argument("--webview", action="store_true", help="访问真实的 Google 登录页，不进行登录")
    parser.add_argument("--extensions", action="store_true", help="在独立的 Edge 和 Chrome 测试配置加载便携包扩展")
    args = parser.parse_args()
    if (args.webview or args.extensions) and not args.desktop:
        parser.error("浏览器测试需要 --desktop")
    bundle.check(VERSION)
    d_path(Path(os.environ["TMP"]))
    release, payload = d_path(args.release), d_path(args.payload)
    work = d_path(args.work or ROOT / "build/work" / ("verify-" + uuid.uuid4().hex))
    require(not work.exists() and not any(work.is_relative_to(p) for p in (payload, release)),
            "请指定与成品分开的新目录")
    if args.extensions:
        require("PLAYWRIGHT_BROWSERS_PATH" in os.environ, "请设置 D 盘的 PLAYWRIGHT_BROWSERS_PATH")
        d_path(Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]))
        require_extension_ports()
    work.mkdir(parents=True)
    report(f"本次验收目录为 {work}")
    env = environment(work)
    portable, installed = unpack(release, payload, work, env)
    if args.desktop:
        for app in (portable, installed):
            client = Desktop(app, work, env, portable=(app == portable),
                             extensions=args.extensions and app == portable)
            try:
                client.exercise(work, args.webview, args.extensions and app == portable)
            finally:
                client.cleanup()


if __name__ == "__main__":
    main()
