"""Pluggable StorageBackend abstraction for NotebookLM-Fleet Hub & Cloud Bridge.

Decouples business logic from Windows-only Google Drive for Desktop (`G:\\My Drive`)
so Linux/macOS/VPS deployments can swap in Google Drive REST v3 or rclone mounts
without rewriting callers.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import httpx

SUPPORTED_STORAGE_BACKENDS: tuple[str, ...] = ("local_drivefs", "gdrive_rest_v3")
_GDRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"


@dataclass(frozen=True)
class StorageEntry:
    name: str
    relative_path: str
    is_dir: bool
    size: int
    mtime: float


@runtime_checkable
class StorageBackend(Protocol):
    """Minimal safe storage contract shared by local DriveFS and remote backends."""

    @property
    def kind(self) -> str: ...

    @property
    def root_label(self) -> str: ...

    def is_available(self) -> bool: ...

    def resolve_safe(self, subpath: str = "") -> Path: ...

    def ensure_dir(self, subpath: str = "") -> Path: ...

    def list_entries(self, subpath: str = "") -> list[StorageEntry]: ...

    def write_bytes_atomic(self, subpath: str, data: bytes) -> Path: ...

    def read_bytes(self, subpath: str) -> bytes: ...


def _normalize_relative_subpath(subpath: str = "") -> list[str]:
    """Validate and split a relative subpath, strictly blocking path traversal."""
    raw = (subpath or "").strip().replace("\\", "/")
    if not raw or raw == "/":
        return []
    parts = [p for p in raw.split("/") if p and p != "."]
    for part in parts:
        if part == ".." or ":" in part or "\x00" in part:
            raise ValueError(f"非法路径穿越，禁止越出存储根目录: {subpath!r}")
    return parts


class LocalDriveFSBackend:
    """Default local filesystem / Google Drive for Desktop (DriveFS) backend."""

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root)

    @property
    def kind(self) -> str:
        return "local_drivefs"

    @property
    def root_label(self) -> str:
        return str(self._root)

    def is_available(self) -> bool:
        try:
            return self._root.exists() and self._root.is_dir()
        except OSError:
            return False

    def resolve_safe(self, subpath: str = "") -> Path:
        base = self._root.resolve()
        clean = (subpath or "").strip().replace("\\", "/").lstrip("/")
        target = (base / clean).resolve() if clean else base
        if target != base and not target.is_relative_to(base):
            raise ValueError(f"非法路径穿越，禁止越出存储根目录: {subpath!r}")
        return target

    def ensure_dir(self, subpath: str = "") -> Path:
        target = self.resolve_safe(subpath)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def list_entries(self, subpath: str = "") -> list[StorageEntry]:
        target = self.resolve_safe(subpath)
        if not target.is_dir():
            return []
        base = self._root.resolve()
        out: list[StorageEntry] = []
        with os.scandir(target) as it:
            for entry in it:
                try:
                    st = entry.stat(follow_symlinks=False)
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                rel = Path(entry.path).resolve().relative_to(base).as_posix()
                out.append(
                    StorageEntry(
                        name=entry.name,
                        relative_path=rel,
                        is_dir=is_dir,
                        size=0 if is_dir else int(st.st_size),
                        mtime=float(st.st_mtime),
                    )
                )
        out.sort(key=lambda e: (not e.is_dir, e.name.lower()))
        return out

    def write_bytes_atomic(self, subpath: str, data: bytes) -> Path:
        target = self.resolve_safe(subpath)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return target

    def read_bytes(self, subpath: str) -> bytes:
        target = self.resolve_safe(subpath)
        return target.read_bytes()

    def status_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "root": self.root_label,
            "available": self.is_available(),
        }


class GDriveRestBackend:
    """Headless Google Drive REST API v3 backend for Linux / macOS / VPS deployments."""

    def __init__(
        self,
        root_folder_id: str = "root",
        *,
        access_token_getter: Callable[[], str | None] | None = None,
        root_label: str = "gdrive://NLM_Hub",
        api_base: str = "https://www.googleapis.com/drive/v3",
        upload_base: str = "https://www.googleapis.com/upload/drive/v3",
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._root_folder_id = (root_folder_id or "root").strip() or "root"
        self._token_getter = access_token_getter
        self._root_label = root_label
        self._api_base = api_base.rstrip("/")
        self._upload_base = upload_base.rstrip("/")
        self._client = client
        self._timeout = timeout
        self._folder_cache: dict[str, str] = {"": self._root_folder_id}

    @property
    def kind(self) -> str:
        return "gdrive_rest_v3"

    @property
    def root_label(self) -> str:
        return self._root_label

    def _get_token(self) -> str | None:
        if self._token_getter is None:
            return None
        tok = self._token_getter()
        return tok.strip() if isinstance(tok, str) and tok.strip() else None

    def _auth_headers(self) -> dict[str, str]:
        tok = self._get_token()
        if not tok:
            raise RuntimeError("GDriveRestBackend 缺少有效的 Google Drive OAuth Access Token")
        return {"Authorization": f"Bearer {tok}"}

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        headers = {**self._auth_headers(), **kwargs.pop("headers", {})}
        if self._client is not None:
            resp = self._client.request(method, url, headers=headers, **kwargs)
        else:
            with httpx.Client(timeout=self._timeout) as c:
                resp = c.request(method, url, headers=headers, **kwargs)
        resp.raise_for_status()
        return resp

    def is_available(self) -> bool:
        return bool(self._get_token())

    def resolve_safe(self, subpath: str = "") -> Path:
        parts = _normalize_relative_subpath(subpath)
        base = Path(self._root_label)
        return base.joinpath(*parts) if parts else base

    @staticmethod
    def _escape_q(val: str) -> str:
        return val.replace("\\", "\\\\").replace("'", "\\'")

    def _find_child(self, parent_id: str, name: str, *, folders_only: bool = False) -> dict[str, Any] | None:
        q = f"'{self._escape_q(parent_id)}' in parents and name = '{self._escape_q(name)}' and trashed = false"
        if folders_only:
            q += f" and mimeType = '{_GDRIVE_FOLDER_MIME}'"
        resp = self._request(
            "GET",
            f"{self._api_base}/files",
            params={"q": q, "fields": "files(id,name,mimeType,size,modifiedTime)", "pageSize": 1},
        )
        files = resp.json().get("files") or []
        return files[0] if files else None

    def _resolve_folder_id(self, parts: list[str], *, create: bool = False) -> str | None:
        key = "/".join(parts)
        if key in self._folder_cache:
            return self._folder_cache[key]
        parent_id = self._root_folder_id
        acc: list[str] = []
        for seg in parts:
            acc.append(seg)
            seg_key = "/".join(acc)
            if seg_key in self._folder_cache:
                parent_id = self._folder_cache[seg_key]
                continue
            found = self._find_child(parent_id, seg, folders_only=True)
            if found:
                parent_id = str(found["id"])
            elif create:
                resp = self._request(
                    "POST",
                    f"{self._api_base}/files",
                    params={"fields": "id"},
                    json={"name": seg, "mimeType": _GDRIVE_FOLDER_MIME, "parents": [parent_id]},
                )
                parent_id = str(resp.json()["id"])
            else:
                return None
            self._folder_cache[seg_key] = parent_id
        return parent_id

    def ensure_dir(self, subpath: str = "") -> Path:
        parts = _normalize_relative_subpath(subpath)
        self._resolve_folder_id(parts, create=True)
        return self.resolve_safe(subpath)

    def list_entries(self, subpath: str = "") -> list[StorageEntry]:
        parts = _normalize_relative_subpath(subpath)
        folder_id = self._resolve_folder_id(parts, create=False)
        if not folder_id:
            return []
        resp = self._request(
            "GET",
            f"{self._api_base}/files",
            params={
                "q": f"'{self._escape_q(folder_id)}' in parents and trashed = false",
                "fields": "files(id,name,mimeType,size,modifiedTime)",
                "pageSize": 1000,
            },
        )
        prefix = "/".join(parts)
        out: list[StorageEntry] = []
        for item in resp.json().get("files") or []:
            name = str(item.get("name") or "")
            is_dir = item.get("mimeType") == _GDRIVE_FOLDER_MIME
            rel = f"{prefix}/{name}".lstrip("/")
            raw_mtime = str(item.get("modifiedTime") or "")
            mtime = 0.0
            if raw_mtime:
                try:
                    mtime = datetime.fromisoformat(raw_mtime.replace("Z", "+00:00")).timestamp()
                except ValueError:
                    mtime = 0.0
            out.append(
                StorageEntry(
                    name=name,
                    relative_path=rel,
                    is_dir=is_dir,
                    size=0 if is_dir else int(item.get("size") or 0),
                    mtime=mtime,
                )
            )
        out.sort(key=lambda e: (not e.is_dir, e.name.lower()))
        return out

    def write_bytes_atomic(self, subpath: str, data: bytes) -> Path:
        parts = _normalize_relative_subpath(subpath)
        if not parts:
            raise ValueError("write_bytes_atomic 需要具体的文件相对路径")
        parent_id = self._resolve_folder_id(parts[:-1], create=True)
        assert parent_id is not None
        filename = parts[-1]
        existing = self._find_child(parent_id, filename, folders_only=False)
        if existing and existing.get("mimeType") != _GDRIVE_FOLDER_MIME:
            self._request(
                "PATCH",
                f"{self._upload_base}/files/{existing['id']}",
                params={"uploadType": "media"},
                headers={"Content-Type": "application/octet-stream"},
                content=data,
            )
        else:
            boundary = "fleet_gdrive_multipart_boundary"
            meta = json.dumps({"name": filename, "parents": [parent_id]}).encode("utf-8")
            body = (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
            ).encode("utf-8") + meta + (
                f"\r\n--{boundary}\r\n"
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
            self._request(
                "POST",
                f"{self._upload_base}/files",
                params={"uploadType": "multipart", "fields": "id"},
                headers={"Content-Type": f"multipart/related; boundary={boundary}"},
                content=body,
            )
        return self.resolve_safe(subpath)

    def read_bytes(self, subpath: str) -> bytes:
        parts = _normalize_relative_subpath(subpath)
        if not parts:
            raise FileNotFoundError("空文件路径")
        parent_id = self._resolve_folder_id(parts[:-1], create=False)
        if not parent_id:
            raise FileNotFoundError(f"云端目录不存在: {subpath}")
        found = self._find_child(parent_id, parts[-1], folders_only=False)
        if not found:
            raise FileNotFoundError(f"云端文件不存在: {subpath}")
        resp = self._request("GET", f"{self._api_base}/files/{found['id']}", params={"alt": "media"})
        return resp.content

    def status_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "root": self.root_label,
            "root_folder_id": self._root_folder_id,
            "available": self.is_available(),
        }


def get_default_storage_backend(root: str | Path) -> LocalDriveFSBackend:
    """Return the active default LocalDriveFSBackend instance for a Hub or Drive library root."""
    return LocalDriveFSBackend(root)


def create_storage_backend(
    mode: str = "local_drivefs",
    root: str | Path = "",
    *,
    access_token_getter: Callable[[], str | None] | None = None,
    root_folder_id: str = "root",
    client: httpx.Client | None = None,
) -> StorageBackend:
    """Factory creating either local DriveFS or headless Google Drive REST v3 backend."""
    clean_mode = (mode or "local_drivefs").strip().lower()
    if clean_mode == "local_drivefs":
        return LocalDriveFSBackend(root)
    if clean_mode == "gdrive_rest_v3":
        return GDriveRestBackend(
            root_folder_id=root_folder_id,
            access_token_getter=access_token_getter,
            root_label=str(root) if root else "gdrive://NLM_Hub",
            client=client,
        )
    raise ValueError(
        f"不支持的存储后端模式: {mode!r}，可选值: {', '.join(SUPPORTED_STORAGE_BACKENDS)}"
    )
