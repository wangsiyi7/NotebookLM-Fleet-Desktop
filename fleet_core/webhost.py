"""Fleet Core 本地试用服务。仅处理本地工作区，不挂载任何桌面或云通道。"""

from __future__ import annotations

import asyncio
from http import HTTPStatus
import io
import json
from pathlib import Path
import re
import socket
from socketserver import ThreadingMixIn
import threading
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from . import __version__
from .contracts import Problem, canonical
from .engine import OPERATIONS, Workspace

_WEB = Path(__file__).with_name("web")
_API = "/api/knowledge/v1/"
_MAX_BODY = 9_000_000
_HEALTH = {"status": "ok", "service": "fleet-core", "version": __version__}
_FILES = {
    "/": ("index.html", "text/html"),
    "/knowledge": ("index.html", "text/html"),
    "/knowledge-ui/workspace.js": ("workspace.js", "text/javascript"),
    "/knowledge-ui/model.js": ("model.js", "text/javascript"),
    "/knowledge-ui/workspace.css": ("workspace.css", "text/css"),
    "/knowledge-ui/shell.css": ("shell.css", "text/css"),
}
# 即使宿主将来扩充命令表，试用服务仍需逐项审核才开放。
_LOCAL = frozenset({
    "library.summary", "workspace.state", "capabilities.list", "document.add",
    "document.get", "document.impact", "document.remove", "collection.save", "collection.remove",
    "prompt.save", "prompt.draft", "prompt.render", "source.list", "research.plan", "research.run",
    "run.get", "run.brief",
})
_HEADERS = (
    ("Cache-Control", "no-store"),
    ("Referrer-Policy", "same-origin"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Content-Security-Policy", "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
     "form-action 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'"),
)


def _origin(env: dict) -> None:
    """只认实际 Host 与 WSGI 请求协议，绝不使用转发头还原来源。"""
    host = env.get("HTTP_HOST", "")
    match = re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::([1-9][0-9]{0,4}))?", host)
    scheme = env.get("wsgi.url_scheme")
    if not match or scheme not in {"http", "https"}:
        raise Problem("host", "请使用本机地址访问", 403)
    port = int(match[1]) if match[1] else (443 if scheme == "https" else 80)
    if port > 65535 or port != env.get("fleet.bound_port", port):
        raise Problem("host", "请使用本机服务的实际端口", 403)
    if env.get("HTTP_SEC_FETCH_SITE") not in {None, "same-origin", "none"}:
        raise Problem("origin", "拒绝跨站请求", 403)
    if env["REQUEST_METHOD"] == "POST" or "HTTP_ORIGIN" in env:
        if env.get("HTTP_ORIGIN") != f"{scheme}://{host}":
            raise Problem("origin", "仅接受同源请求", 403)


def _unique(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("重复字段")
    return result


def _invalid_constant(_):
    raise ValueError("无效数字")


def _arguments(env: dict) -> dict:
    if env.get("HTTP_X_FLEET_WORKSPACE") != "1":
        raise Problem("header", "缺少工作区请求标识", 403)
    if env.get("HTTP_TRANSFER_ENCODING") or env.get("HTTP_CONTENT_ENCODING"):
        raise Problem("encoding", "只接受未经压缩且长度明确的请求", 415)
    if not re.fullmatch(r'application/json(?:\s*;\s*charset=(?:utf-8|"utf-8"))?',
                        env.get("CONTENT_TYPE", ""), re.I):
        raise Problem("media", "请提交 UTF-8 JSON", 415)
    raw_size = env.get("CONTENT_LENGTH", "")
    if not re.fullmatch(r"0|[1-9][0-9]{0,17}", raw_size):
        raise Problem("length", "需要明确的请求长度", 411)
    size = int(raw_size)
    if size > _MAX_BODY:
        raise Problem("size", "请求不能超过 9000000 字节", 413)
    try:
        raw = env["wsgi.input"].read(size)
        if len(raw) != size:
            raise ValueError("消息不完整")
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_constant)
        if not isinstance(value, dict):
            raise ValueError("需要对象")
        return value
    except (ValueError, RecursionError, TimeoutError) as exc:
        raise Problem("json", "需要完整的 UTF-8 JSON 对象", 400) from exc


def _route(env, workspace, slots):
    _origin(env)
    method, path = env["REQUEST_METHOD"], env["PATH_INFO"]
    if method == "GET":
        if path == "/healthz":
            return "application/json", canonical(_HEALTH).encode()
        if path == "/favicon.ico":
            return "", b""
        if path in _FILES:
            name, mime = _FILES[path]
            asset = _WEB / name
            if asset.resolve() != asset.absolute() or not asset.is_file():
                raise Problem("assets", "缺少网页资源，请检查安装包", 503)
            return mime, asset.read_bytes()
    elif method == "POST" and path.startswith(_API):
        op = path[len(_API):]
        if op not in _LOCAL or op not in OPERATIONS or workspace.provider is not None:
            raise Problem("operation", "试用模式不支持此操作", 404)
        if not slots.acquire(blocking=False):
            raise Problem("busy", "工作区繁忙，请稍后重试", 503)
        try:
            args = _arguments(env)
            result = asyncio.run(workspace.command(op, args))
            return "application/json", canonical(result).encode()
        finally:
            slots.release()
    if method not in {"GET", "POST"} or path.startswith(_API) or path in _FILES or path == "/healthz":
        raise Problem("method", "不支持此请求方法", 405)
    raise Problem("route", "页面不存在", 404)


def create_app(workspace: Workspace):
    """创建供 WSGI 服务器使用的单用户入口。宿主也必须仅向回环地址发布端口。"""
    if workspace.provider is not None:
        raise ValueError("试用服务只能使用独立的本地工作区")
    slots = threading.BoundedSemaphore(4)

    def app(environ, start_response):
        try:
            mime, body = _route(environ, workspace, slots)
            status = 200 if mime else 204
        except Problem as exc:
            status, mime = exc.status, "application/json"
            body = canonical({"error": exc.code, "detail": str(exc)}).encode()
        except Exception:
            status, mime = 500, "application/json"
            body = canonical({"error": "internal", "detail": "无法完成请求，请检查本地工作区"}).encode()
        headers = list(_HEADERS)
        if mime:
            headers.extend([("Content-Type", mime + "; charset=utf-8"), ("Content-Length", str(len(body)))])
        start_response(f"{status} {HTTPStatus(status).phrase}", headers)
        return [body]

    return app


class _Handler(WSGIRequestHandler):
    def parse_request(self):
        if not super().parse_request():
            return False
        # wsgiref 默认仅取首个 Content-Length，故在转换至 WSGI 之前拒绝歧义。
        if (any("_" in key for key in self.headers)
                or len(self.headers.get_all("Host", [])) != 1
                or any(len(self.headers.get_all(key, [])) > 1 for key in ("Content-Length", "Content-Type"))):
            self.send_error(400)
            return False
        return True

    def get_environ(self):
        env = super().get_environ()
        env["fleet.bound_port"] = self.server.server_port
        return env

    def log_message(self, *args):
        pass  # 路径和原始请求可能包含用户输入。

    def get_stderr(self):
        return io.StringIO()

    def send_error(self, code, message=None, explain=None):
        self.close_connection = True
        self.send_response_only(code)
        self.send_header("Content-Length", "0")
        self.end_headers()


class _Server(ThreadingMixIn, WSGIServer):
    request_queue_size = 8
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def server_bind(self):
        # Windows 上同地址复用可能把请求交给另一个本机进程。
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        request.settimeout(10)
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass  # 客户端中断时不写入含环境信息的异常栈。


def serve(workspace: Workspace, port: int = 8788, open_browser: bool = False) -> None:
    """启动回环监听。端口 0 交由系统分配，首行 JSON 输出最终地址。"""
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("端口需要在 0 到 65535 之间")
    with make_server("127.0.0.1", port, create_app(workspace), _Server, _Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(canonical({**_HEALTH, "url": url}), flush=True)
        if open_browser:
            import webbrowser

            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
