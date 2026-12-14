"""Fleet network policy. Only process-local environment values are changed."""

from __future__ import annotations

import asyncio
import os
import ssl
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import certifi
import httpx

_LOCK = threading.RLock()
_CLEANED: set[str] = set()
_TARGETS = ("www.google.com", "notebook.google.com")
_ENV_PROXIES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
_MODE = "system"
_MANUAL = ""


def proxy_url(raw: str) -> str:
    """Validate a single proxy without allowing credentials, PAC or URLs with paths."""
    raw = raw.strip()
    if not raw:
        raise ValueError("代理地址不能为空")
    if "://" not in raw:
        raw = "http://" + raw
    try:
        parsed = urlsplit(raw)
        if (parsed.scheme not in {"http", "https", "socks5", "socks5h"} or not parsed.hostname
                or not parsed.port or parsed.username is not None or parsed.password is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
                or any(ch.isspace() or ch in "\\?#" for ch in raw)):
            raise ValueError
    except ValueError as exc:
        raise ValueError("请输入完整的 HTTP、HTTPS 或 SOCKS5 代理地址和端口，不含账号密码") from exc
    return f"{parsed.scheme}://{parsed.netloc}"


def parse_system_proxy(value: str) -> dict[str, str]:
    routes: dict[str, str] = {}
    for entry in value.split(";"):
        entry = entry.strip()
        if not entry:
            continue
        key, sep, address = entry.partition("=")
        key = key.strip().lower()
        try:
            if not sep:
                routes.update(dict.fromkeys(("http", "https"), proxy_url(entry)))
            elif key in ("http", "https"):
                routes[key] = proxy_url(address)
            elif key == "socks":
                routes["socks"] = proxy_url(address if "://" in address else "socks5://" + address.strip())
        except ValueError:
            continue
    socks = routes.pop("socks", None)
    if socks:
        for scheme in ("http", "https"):
            routes.setdefault(scheme, socks)
    return routes


def system_proxies() -> dict[str, str]:
    if sys.platform != "win32":
        return {}
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            if winreg.QueryValueEx(key, "ProxyEnable")[0]:
                return parse_system_proxy(str(winreg.QueryValueEx(key, "ProxyServer")[0]))
    except OSError:
        pass
    return {}


def _unusable_bundle(raw: str) -> bool:
    # Retain deliberately configured, valid enterprise CA files outside temp directories.
    path = Path(raw).expanduser()
    if any(part.lower() in {"tmp", "temp", ".tmp", "sandbox", "codex-sandbox"} for part in path.parts):
        return True
    if not path.is_file():
        return True
    try:
        ssl.create_default_context(cafile=str(path))
        return False
    except (OSError, ValueError):
        return True


def configure_network(settings: dict[str, str] | None = None) -> dict[str, Any]:
    """Refresh in-process settings for HTTPX, requests and notebooklm-py."""
    global _MODE, _MANUAL
    with _LOCK:
        if settings is not None:
            mode = settings.get("network_mode", "system")
            manual = settings.get("network_proxy_url", "").strip()
            if mode not in {"system", "manual", "direct"}:
                raise ValueError("未知代理模式")
            if mode == "manual":
                manual = proxy_url(manual)
            _MODE, _MANUAL = mode, manual
        routes = system_proxies() if _MODE == "system" else {}
        if _MODE == "manual":
            routes = dict.fromkeys(("http", "https"), _MANUAL)
        elif _MODE == "system" and sys.platform != "win32":
            for protocol in ("http", "https"):
                key = protocol + "_proxy"
                route = os.getenv(key) or os.getenv(key.upper())
                if route:
                    routes[protocol] = route
        for key in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_DIR"):
            val = os.environ.get(key)
            if val and (not Path(val).is_dir() if key == "SSL_CERT_DIR" else _unusable_bundle(val)):
                del os.environ[key]
                _CLEANED.add(key)
        for key in _ENV_PROXIES:
            for name in (key, key.lower()):
                os.environ.pop(name, None)
        for scheme, route in routes.items():
            os.environ[scheme.upper() + "_PROXY"] = route
        # urllib's Windows registry fallback is suppressed by NO_PROXY, even for direct mode.
        os.environ.pop("no_proxy", None)
        os.environ["NO_PROXY"] = "127.0.0.1,localhost,::1"
        return {
            "mode": _MODE,
            "proxy": routes.get("https"),
            "no_proxy": os.environ["NO_PROXY"],
            "cleaned": sorted(_CLEANED),
            "ca": "custom" if os.environ.get("SSL_CERT_FILE") else "certifi",
        }


def tls_context() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or certifi.where())


async def network_test(settings: dict[str, str]) -> dict[str, Any]:
    """Fixed destinations, no cookies, no redirects, no arbitrary user-supplied targets."""
    policy = configure_network(settings)
    context = await asyncio.to_thread(tls_context)

    async def probe(host: str) -> dict[str, Any]:
        started = time.perf_counter()
        result: dict[str, Any] = {"host": host, "ok": False, "tls_verified": False}
        # 只重试固定站点的只读超时。证书校验错误与其他错误直接报告。
        for attempt, timeout in enumerate((8, 20), start=1):
            result["attempts"] = attempt
            try:
                async with asyncio.timeout(timeout + 4), httpx.AsyncClient(
                    verify=context, proxy=policy["proxy"], trust_env=False, timeout=timeout,
                ) as client:
                    async with client.stream("GET", f"https://{host}/") as response:
                        stream = response.extensions.get("network_stream")
                        tls = stream.get_extra_info("ssl_object") if stream else None
                        result.update(status=response.status_code, ok=200 <= response.status_code < 400,
                                      tls_verified=True, tls_version=tls.version() if tls else None)
                        if tls:
                            cert = tls.getpeercert() or {}
                            result["issuer"] = dict(kv for group in cert.get("issuer", ()) for kv in group).get("commonName")
                            result["expires"] = cert.get("notAfter")
                break
            except (TimeoutError, httpx.TimeoutException):
                if attempt == 1:
                    continue
                result["error"] = "两次连接均超时，请检查网络与代理"
            except (httpx.HTTPError, OSError, ImportError, ValueError) as exc:
                result["error"] = ("TLS 证书校验失败" if "CERTIFICATE_VERIFY_FAILED" in str(exc)
                                   else f"连接失败（{type(exc).__name__}）")
                break
        result["latency_ms"] = round((time.perf_counter() - started) * 1000)
        return result

    results = await asyncio.gather(*(probe(host) for host in _TARGETS))
    return {**policy, "ok": all(row["ok"] for row in results), "results": results}
