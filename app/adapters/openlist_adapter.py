"""OpenList (AList v3 compatible) remote server-to-server cloud relay adapter."""

from __future__ import annotations

import posixpath
import shlex
from typing import Any

import httpx


class OpenListError(RuntimeError):
    """Raised when an OpenList / AList server returns an API or HTTP error."""


def normalize_mount_join(mount_prefix: str, rel_or_abs_path: str) -> str:
    """Join a configured OpenList mount root (e.g. `/baidu`) with a storage path safely."""
    mp = "/" + (mount_prefix or "").strip().strip("/")
    sub = (rel_or_abs_path or "").strip().replace("\\", "/").lstrip("/")
    if not sub:
        return mp if mp != "/" else "/"
    joined = posixpath.normpath(posixpath.join(mp, sub))
    return joined if joined.startswith("/") else "/" + joined


class OpenListClient:
    """Async REST client for OpenList / AList v3 (`/api/fs/copy`, `/api/admin/task/copy/*`)."""

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout

    @staticmethod
    def _clean_base(base_url: str) -> str:
        url = (base_url or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ValueError("OpenList 服务地址必须以 http:// 或 https:// 开头")
        return url

    @staticmethod
    def _headers(token: str = "") -> dict[str, str]:
        hdrs = {"Content-Type": "application/json"}
        if token.strip():
            hdrs["Authorization"] = token.strip()
        return hdrs

    async def _call(
        self,
        method: str,
        base_url: str,
        endpoint: str,
        *,
        token: str = "",
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = self._clean_base(base_url) + endpoint
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            resp = await client.request(
                method,
                url,
                headers=self._headers(token),
                json=json_body,
            )
            resp.raise_for_status()
            payload = resp.json()
        code = int(payload.get("code") or 0)
        if code != 200:
            raise OpenListError(f"OpenList API 错误 (code={code}): {payload.get('message') or payload}")
        return payload

    async def ping_and_status(self, base_url: str, token: str = "") -> dict[str, Any]:
        """Check OpenList reachability, current user, and top-level storage mounts."""
        clean_url = self._clean_base(base_url)
        me_data: dict[str, Any] = {}
        try:
            me = await self._call("GET", clean_url, "/api/me", token=token)
            me_data = me.get("data") or {}
        except Exception:  # noqa: BLE001
            me_data = {}

        fs = await self._call(
            "POST",
            clean_url,
            "/api/fs/list",
            token=token,
            json_body={"path": "/", "password": "", "page": 1, "per_page": 100, "refresh": False},
        )
        entries = ((fs.get("data") or {}).get("content")) or []
        mounts = [
            f"/{e.get('name')}"
            for e in entries
            if e.get("is_dir") and e.get("name")
        ]
        return {
            "reachable": True,
            "base_url": clean_url,
            "username": me_data.get("username") or "",
            "mounts": mounts,
        }

    async def copy_paths(
        self,
        base_url: str,
        token: str,
        *,
        src_dir: str,
        dst_dir: str,
        names: list[str],
    ) -> dict[str, Any]:
        """Trigger server-side `/api/fs/copy` inside remote OpenList."""
        clean_names = [n.strip() for n in names if n and n.strip()]
        if not clean_names:
            raise ValueError("待复制文件名列表不能为空")
        payload = await self._call(
            "POST",
            base_url,
            "/api/fs/copy",
            token=token,
            json_body={
                "src_dir": normalize_mount_join("/", src_dir),
                "dst_dir": normalize_mount_join("/", dst_dir),
                "names": clean_names,
                "overwrite": False,
            },
        )
        return payload

    async def list_copy_tasks(self, base_url: str, token: str) -> dict[str, list[dict[str, Any]]]:
        """Fetch running (`undone`) and finished (`done`) copy tasks from OpenList."""
        undone: list[dict[str, Any]] = []
        done: list[dict[str, Any]] = []
        for endpoint, bucket in (
            ("/api/admin/task/copy/undone", undone),
            ("/api/admin/task/copy/done", done),
        ):
            try:
                res = await self._call("GET", base_url, endpoint, token=token)
                items = res.get("data") or []
                if isinstance(items, list):
                    bucket.extend(items[:30])
            except Exception:  # noqa: BLE001
                pass
        return {"undone": undone, "done": done}

    @staticmethod
    def build_rclone_command(base_url: str, src_mount_path: str, dst_mount_path: str) -> str:
        """Build a copyable `rclone copy` command targeting OpenList WebDAV (`/dav`)."""
        clean = base_url.strip().rstrip("/")
        dav_url = f"{clean}/dav"
        src = shlex.quote(f":webdav:{src_mount_path}")
        dst = shlex.quote(f":webdav:{dst_mount_path}")
        return (
            f"rclone copy {src} {dst} "
            f"--webdav-url={shlex.quote(dav_url)} "
            f"--webdav-vendor=other --transfers=4 --progress"
        )


openlist_client = OpenListClient()
