"""Local control endpoints must not be callable by an unrelated web page."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

_LOOPBACK = {"127.0.0.1", "localhost", "::1", "testclient", "testserver"}


def require_local(request: Request, *, extension: bool = False) -> None:
    if not request.client or request.client.host not in _LOOPBACK or request.url.hostname not in _LOOPBACK:
        raise HTTPException(403, "此操作仅限本机使用")
    origin = request.headers.get("origin")
    if not origin:
        return
    if extension and re.fullmatch(r"chrome-extension://[a-p]{32}", origin):
        return
    try:
        parsed = urlsplit(origin)
        if (parsed.scheme == request.url.scheme and parsed.netloc == request.url.netloc
                and parsed.hostname in _LOOPBACK and not parsed.path):
            return
    except ValueError:
        pass
    raise HTTPException(403, "请求来源不属于当前 Fleet 实例")
