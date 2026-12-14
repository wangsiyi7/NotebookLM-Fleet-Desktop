"""Channel 2 adapter: notebooklm-py (>=0.8.6) multi-profile async wrapper."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..core.net_env import configure_network
from notebooklm import NotebookLMClient
from notebooklm._app.language import SUPPORTED_LANGUAGES
from notebooklm._env import ENTERPRISE_APP_HOSTS, PERSONAL_APP_HOSTS, get_base_host
from notebooklm.auth import (
    MINIMUM_REQUIRED_COOKIES,
    _has_valid_secondary_binding,
    _is_allowed_auth_domain,
    replace_profile_from_login,
)
from notebooklm.exceptions import AuthError, NotebookLMError, RPCError
from notebooklm.paths import get_storage_path, list_profiles
from notebooklm.options import ClientConfig, WebBackendConfig, WebSessionOptions
from notebooklm.types import (
    DriveMimeType,
    ReportFormat,
    SharePermission,
    UsageSummaryStatus,
    UsageWindowKind,
)

logger = logging.getLogger(__name__)

_CLIENT_CONFIG = ClientConfig(
    backend=WebBackendConfig(session=WebSessionOptions(keepalive_interval=600.0)),
)

_TIER_CODE_MAP: dict[int, str] = {
    1: "free",
    2: "pro",
    3: "ultra",
    4: "plus",
    6: "ultra",
}

_DRIVE_MIME_ALIASES: dict[str, str] = {
    "google-doc": DriveMimeType.GOOGLE_DOC.value,
    "google_doc": DriveMimeType.GOOGLE_DOC.value,
    "doc": DriveMimeType.GOOGLE_DOC.value,
    "google-slides": DriveMimeType.GOOGLE_SLIDES.value,
    "google_slides": DriveMimeType.GOOGLE_SLIDES.value,
    "slides": DriveMimeType.GOOGLE_SLIDES.value,
    "google-sheets": DriveMimeType.GOOGLE_SHEETS.value,
    "google_sheets": DriveMimeType.GOOGLE_SHEETS.value,
    "sheets": DriveMimeType.GOOGLE_SHEETS.value,
    "pdf": DriveMimeType.PDF.value,
}

STUDIO_KIND_META: dict[str, dict[str, str]] = {
    "video": {"label": "视频概览", "icon": "🎬", "color": "#136f63"},
    "audio": {"label": "音频播客", "icon": "🎙️", "color": "#c47d2b"},
    "slide_deck": {"label": "幻灯片", "icon": "📊", "color": "#26547c"},
    "infographic": {"label": "信息图", "icon": "🖼️", "color": "#7b4b94"},
    "mind_map": {"label": "思维导图", "icon": "🧠", "color": "#2b8a57"},
    "report": {"label": "简报 / 指南", "icon": "📄", "color": "#b43c32"},
    "quiz": {"label": "测验题库", "icon": "📝", "color": "#556b2f"},
    "flashcards": {"label": "学习闪卡", "icon": "🗂️", "color": "#a8577e"},
    "data_table": {"label": "对比数据表", "icon": "📈", "color": "#1e6f8f"},
    "file": {"label": "交互微应用 / 文件", "icon": "🌐", "color": "#5b5ea6"},
    "fantasy_map": {"label": "奇幻地图", "icon": "🗺️", "color": "#8f5f2c"},
    "unknown": {"label": "其他 Studio", "icon": "✨", "color": "#6b716b"},
}

# Key locks by (loop_id, profile_name) so tests across event loops never collide.
_profile_locks: dict[tuple[int, str], asyncio.Lock] = {}


def _get_lock(profile_name: str) -> asyncio.Lock:
    configure_network()
    loop_id = id(asyncio.get_running_loop())
    key = (loop_id, profile_name)
    lock = _profile_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _profile_locks[key] = lock
    return lock


def get_storage_age_hours(profile_name: str) -> float | None:
    """Return hours elapsed since storage_state.json was last written, or None if missing."""
    storage_path = get_storage_path(profile=profile_name)
    if not storage_path.exists():
        return None
    try:
        mtime = storage_path.stat().st_mtime
        return max(0.0, (datetime.now().timestamp() - mtime) / 3600.0)
    except OSError:
        return None


def get_saved_authuser(profile_name: str) -> int:
    """Read the persisted Google authuser slot from storage_state.json (defaults to 0)."""
    storage_path = get_storage_path(profile=profile_name)
    if not storage_path.exists():
        return 0
    try:
        data = json.loads(storage_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            nb_meta = data.get("notebooklm")
            if isinstance(nb_meta, dict) and isinstance(nb_meta.get("account"), dict):
                raw = nb_meta["account"].get("authuser")
                if type(raw) is int and raw >= 0:
                    return raw
    except (OSError, ValueError):
        pass
    return 0


def discover_existing_profiles() -> list[dict[str, Any]]:
    """Return existing ~/.notebooklm/profiles/* entries with local cookie health."""
    profiles = []
    for name in list_profiles():
        auth = check_local_auth(name)
        profiles.append({"profile": name, **auth})
    return profiles


def check_local_auth(profile_name: str) -> dict[str, Any]:
    """Inspect on-disk storage_state.json without making network requests."""
    storage_path = get_storage_path(profile=profile_name)
    if not storage_path.exists():
        return {
            "exists": False,
            "valid_json": False,
            "cookies_ok": False,
            "has_lsid": False,
            "has_osid": False,
            "persistence_level": "none",
            "status": "unauthenticated",
            "storage_path": str(storage_path),
        }
    try:
        data = json.loads(storage_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            "exists": True,
            "valid_json": False,
            "cookies_ok": False,
            "has_lsid": False,
            "has_osid": False,
            "persistence_level": "none",
            "status": "error",
            "storage_path": str(storage_path),
        }

    cookies = data.get("cookies") if isinstance(data, dict) else None
    names: set[str] = set()
    has_lsid = False
    has_osid = False
    lsid_domains = {"accounts.google.com", ".accounts.google.com"}
    osid_domains = {
        "notebook.google.com",
        ".notebook.google.com",
        "notebooklm.google.com",
        ".notebooklm.google.com",
    }
    if isinstance(cookies, list):
        for item in cookies:
            if not isinstance(item, dict):
                continue
            cname = item.get("name")
            cval = item.get("value")
            cdomain = str(item.get("domain") or "").strip().lower()
            if isinstance(cname, str) and cname.strip() and isinstance(cval, str) and cval.strip():
                clean_name = cname.strip()
                names.add(clean_name)
                if clean_name == "LSID" and cdomain in lsid_domains:
                    has_lsid = True
                if clean_name in {"OSID", "__Secure-OSID"} and cdomain in osid_domains:
                    has_osid = True
    has_session_cookie = bool(names & {"SID", "__Secure-1PSID", "__Secure-3PSID"}) and bool(
        names & {"__Secure-1PSIDTS", "__Secure-1PSID", "__Secure-3PSID", "OSID", "__Secure-OSID"}
    )
    persistence_level = (
        "none" if not has_session_cookie else ("long_term" if has_lsid else "short_term")
    )
    return {
        "exists": True,
        "valid_json": True,
        "cookies_ok": has_session_cookie,
        "has_lsid": has_lsid,
        "has_osid": has_osid,
        "persistence_level": persistence_level,
        "status": "ok" if has_session_cookie else "expired",
        "storage_path": str(storage_path),
    }


async def poll_account_usage(profile_name: str) -> dict[str, Any]:
    """Fetch live 5-hour & weekly compute usage plus account limits."""
    async with _get_lock(profile_name):
        try:
            async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
                summary = await client.settings.get_usage()
                user_settings = await client.settings.get_user_settings()
                email = await client.get_account_email(live_fallback=True)
        except AuthError as exc:
            return {
                "auth_status": "expired",
                "status": "error",
                "error_msg": f"Authentication expired: {exc}",
                "actions": [],
            }
        except NotebookLMError as exc:
            return {
                "auth_status": "error",
                "status": "error",
                "error_msg": str(exc),
                "actions": [],
            }

        five_hour = summary.window(UsageWindowKind.FIVE_HOUR)
        weekly = summary.window(UsageWindowKind.WEEKLY)
        active = summary.active_window
        actions = [
            {
                "code": action.code,
                "kind": action.kind.name.lower() if action.kind is not None else None,
                "has_sufficient_quota": bool(action.has_sufficient_quota),
                "cost_tier": action.cost_tier.name.lower() if action.cost_tier is not None else None,
                "remaining_deferred_artifact_generations": action.remaining_deferred_artifact_generations,
                "estimated_cost_percent": action.estimated_cost_percent,
            }
            for action in summary.actions
        ]
        limits = user_settings.limits
        detected_tier = _TIER_CODE_MAP.get(limits.tier) if limits.tier is not None else None
        status_str = summary.status.value if isinstance(summary.status, UsageSummaryStatus) else str(summary.status)

        return {
            "auth_status": "ok",
            "status": status_str,
            "five_hour_used_pct": five_hour.used_percent if five_hour else None,
            "five_hour_remaining_pct": five_hour.remaining_percent if five_hour else None,
            "five_hour_resets_at": five_hour.resets_at.isoformat() if five_hour else None,
            "weekly_used_pct": weekly.used_percent if weekly else None,
            "weekly_remaining_pct": weekly.remaining_percent if weekly else None,
            "weekly_resets_at": weekly.resets_at.isoformat() if weekly else None,
            "is_exhausted": bool(summary.is_exhausted),
            "active_window": active.kind.name.lower() if active else None,
            "actions": actions,
            "email": email,
            "notebook_limit": limits.notebook_limit,
            "source_limit": limits.source_limit,
            "detected_tier": detected_tier,
            "output_language": user_settings.output_language,
            "error_msg": None,
        }


async def refresh_web_session(profile_name: str) -> None:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name) as client:
            await client.refresh_auth()


async def discover_web_sources(profile_name: str, notebook_id: str, query: str) -> Any:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name) as client:
            return await client.research.discover(notebook_id, query)


async def list_notebooks(profile_name: str) -> list[dict[str, Any]]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            nbs = await client.notebooks.list()
            return [
                {
                    "id": nb.id,
                    "title": nb.title,
                    "sources_count": int(getattr(nb, "sources_count", 0) or 0),
                    "is_owner": bool(getattr(nb, "is_owner", True)),
                    "role": nb.role.name.lower() if getattr(nb, "role", None) is not None else None,
                }
                for nb in nbs
            ]


async def create_notebook(profile_name: str, title: str) -> dict[str, Any]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            nb = await client.notebooks.create(title)
            return {"id": nb.id, "title": nb.title, "sources_count": int(getattr(nb, "sources_count", 0) or 0)}


async def list_sources(profile_name: str, notebook_id: str) -> list[dict[str, Any]]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            sources = await client.sources.list(notebook_id)
            return [_serialize_source(src) for src in sources]


def _enum_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    raw = getattr(val, "value", getattr(val, "name", val))
    s = str(raw).strip()
    if "." in s and s.upper() != s.lower():
        s = s.split(".")[-1]
    return s.lower() if s else default


def _dt_iso(val: Any) -> str | None:
    if val is None:
        return None
    if hasattr(val, "isoformat"):
        return str(val.isoformat())
    return str(val)


def _serialize_source(src: Any) -> dict[str, Any]:
    kind_raw = _enum_str(getattr(src, "kind", None), "unknown")
    status_raw = _enum_str(getattr(src, "status", None), "ready")
    return {
        "id": str(getattr(src, "id", "")),
        "title": str(getattr(src, "title", None) or "(未命名来源)"),
        "kind": kind_raw,
        "status": status_raw,
        "url": getattr(src, "url", None) or getattr(src, "viewer_url", None),
        "word_count": int(getattr(src, "word_count", 0) or 0) or None,
        "content_mime": getattr(src, "content_mime", None),
        "created_at": _dt_iso(getattr(src, "created_at", None)),
    }


def _serialize_artifact(art: Any) -> dict[str, Any]:
    kind = _enum_str(getattr(art, "kind", None), "unknown")
    if kind not in STUDIO_KIND_META:
        kind = "unknown"
    meta = STUDIO_KIND_META[kind]
    status_str = str(
        getattr(art, "status_str", None) or _enum_str(getattr(art, "status", None), "unknown")
    ).lower()
    slides = getattr(art, "slides", None) or ()
    infographics = getattr(art, "infographics", None) or ()
    source_ids = getattr(art, "source_ids", None) or ()
    dur = getattr(art, "duration_seconds", None)
    return {
        "id": str(getattr(art, "id", "")),
        "title": str(getattr(art, "title", None) or meta["label"]),
        "kind": kind,
        "label": meta["label"],
        "icon": meta["icon"],
        "color": meta["color"],
        "status": status_str,
        "created_at": _dt_iso(getattr(art, "created_at", None)),
        "url": getattr(art, "url", None),
        "duration_seconds": round(float(dur), 1) if dur is not None else None,
        "report_kind": getattr(art, "report_kind", None),
        "source_ids_count": len(source_ids),
        "slides_count": len(slides),
        "infographics_count": len(infographics),
        "downloadable": kind in DOWNLOADABLE_STUDIO_KINDS and status_str == "completed",
    }


def _serialize_note(note: Any) -> dict[str, Any]:
    return {
        "id": str(getattr(note, "id", "")),
        "title": str(getattr(note, "title", None) or "(未命名笔记)"),
        "content": str(getattr(note, "content", "") or ""),
        "created_at": _dt_iso(getattr(note, "created_at", None)),
    }


DOWNLOADABLE_STUDIO_KINDS: dict[str, tuple[str, str]] = {
    "audio": ("download_audio", ".m4a"),
    "video": ("download_video", ".mp4"),
    "slide_deck": ("download_slide_deck", ".pdf"),
    "quiz": ("download_quiz", ".md"),
    "flashcards": ("download_flashcards", ".md"),
    "infographic": ("download_infographic", ".png"),
    "report": ("download_report", ".md"),
    "data_table": ("download_data_table", ".csv"),
    "mind_map": ("download_mind_map", ".json"),
}


def compute_studio_breakdown(
    artifacts: list[dict[str, Any]],
    *,
    notes_count: int = 0,
    synced_at: str | None = None,
) -> dict[str, Any]:
    """Compute exact per-kind Studio counts and percentages sorted descending by count."""
    total = len(artifacts)
    counts: dict[str, int] = {}
    completed = 0
    in_progress = 0
    failed = 0
    for item in artifacts:
        kind = str(item.get("kind") or "unknown").lower()
        if kind not in STUDIO_KIND_META:
            kind = "unknown"
        counts[kind] = counts.get(kind, 0) + 1
        st = str(item.get("status") or "").lower()
        if st in ("completed", "done", "ready"):
            completed += 1
        elif st in ("in_progress", "processing", "pending", "generating"):
            in_progress += 1
        elif st in ("failed", "error"):
            failed += 1

    by_kind: list[dict[str, Any]] = []
    for kind, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        meta = STUDIO_KIND_META.get(kind, STUDIO_KIND_META["unknown"])
        pct = round((cnt / total) * 100.0, 1) if total > 0 else 0.0
        by_kind.append(
            {
                "kind": kind,
                "label": meta["label"],
                "icon": meta["icon"],
                "color": meta["color"],
                "count": cnt,
                "pct": pct,
            }
        )

    return {
        "total": total,
        "completed": completed,
        "in_progress": in_progress,
        "failed": failed,
        "notes_count": int(notes_count or 0),
        "by_kind": by_kind,
        "synced_at": synced_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


async def list_notebook_studio_detail(profile_name: str, notebook_id: str) -> dict[str, Any]:
    """Fetch sources, Studio artifacts, notes, and computed proportion breakdown for one notebook."""
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            sources_raw = await client.sources.list(notebook_id)
            arts_raw = await client.artifacts.list(notebook_id)
            notes_raw: list[Any] = []
            if hasattr(client, "notes") and hasattr(client.notes, "list"):
                try:
                    notes_raw = await client.notes.list(notebook_id)
                except Exception:  # noqa: BLE001
                    notes_raw = []
            sources = [_serialize_source(s) for s in sources_raw]
            artifacts = [_serialize_artifact(a) for a in arts_raw]
            notes = [_serialize_note(n) for n in notes_raw]
            stats = compute_studio_breakdown(artifacts, notes_count=len(notes))
            return {
                "sources": sources,
                "artifacts": artifacts,
                "notes": notes,
                "studio_stats": stats,
            }


async def batch_scan_studio_stats(
    profile_name: str,
    notebook_ids: list[str],
    *,
    concurrency: int = 4,
) -> dict[str, dict[str, Any]]:
    """Scan Studio artifact breakdowns for a batch of notebook IDs using one shared client session."""
    if not notebook_ids:
        return {}
    sem = asyncio.Semaphore(max(1, min(concurrency, 8)))
    results: dict[str, dict[str, Any]] = {}

    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:

            async def _one(nb_id: str) -> None:
                async with sem:
                    try:
                        arts_raw = await client.artifacts.list(nb_id)
                        arts = [_serialize_artifact(a) for a in arts_raw]
                        results[nb_id] = {
                            "artifacts": arts,
                            "studio_stats": compute_studio_breakdown(arts),
                        }
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Skipping Studio scan for %s (%s): %s", nb_id, profile_name, exc)

            await asyncio.gather(*(_one(nid) for nid in notebook_ids))
    return results


async def download_remote_artifact(
    profile_name: str,
    notebook_id: str,
    artifact_id: str,
    kind: str,
    output_dir: str | Path,
    *,
    title: str = "",
) -> dict[str, Any]:
    """Download an existing remote Studio artifact by artifact_id and kind to output_dir."""
    spec = DOWNLOADABLE_STUDIO_KINDS.get(kind)
    if spec is None:
        raise ValueError(f"暂不支持自动下载类型为 {kind!r} 的 Studio 产物（交互微应用/网页类型请在 notebook.google.com 打开）。")
    method_name, ext = spec
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (title or kind).strip()).strip(". ")[:60] or kind
    stamp = _safe_stamp()
    target = out_dir / f"{safe_title}_{stamp}{ext}"

    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            fn = getattr(client.artifacts, method_name)
            kwargs: dict[str, Any] = {"artifact_id": artifact_id}
            if kind == "slide_deck":
                kwargs["output_format"] = "pdf"
            elif kind in ("quiz", "flashcards"):
                kwargs["output_format"] = "markdown"
            await fn(notebook_id, str(target), **kwargs)
    return {
        "saved": True,
        "kind": kind,
        "artifact_id": artifact_id,
        "local_drive_path": str(target),
        "title": target.stem,
    }


async def add_url(
    profile_name: str, notebook_id: str, url: str, *, title: str | None = None, wait: bool = True
) -> dict[str, Any]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            src = await client.sources.add_url(notebook_id, url, wait=wait, title=title)
            return {"id": src.id, "title": getattr(src, "title", title or url)}


async def add_file(
    profile_name: str, notebook_id: str, file_path: str | Path, *, title: str | None = None, wait: bool = True
) -> dict[str, Any]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            src = await client.sources.add_file(notebook_id, str(file_path), wait=wait, title=title)
            return {"id": src.id, "title": getattr(src, "title", Path(file_path).name)}


async def add_text(
    profile_name: str, notebook_id: str, title: str, content: str, *, wait: bool = True
) -> dict[str, Any]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            src = await client.sources.add_text(notebook_id, title, content, wait=wait)
            return {"id": src.id, "title": getattr(src, "title", title)}


async def add_drive(
    profile_name: str,
    notebook_id: str,
    file_id: str,
    title: str,
    *,
    mime_type: str = "google-doc",
    wait: bool = True,
) -> dict[str, Any]:
    resolved_mime = _DRIVE_MIME_ALIASES.get(mime_type, mime_type)
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            src = await client.sources.add_drive(notebook_id, file_id, title, mime_type=resolved_mime, wait=wait)
            return {"id": src.id, "title": getattr(src, "title", title)}


async def add_drive_file(
    profile_name: str, notebook_id: str, document_id: str, *, title: str | None = None, wait: bool = True
) -> dict[str, Any]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            src = await client.sources.add_drive_file(notebook_id, document_id, title=title, wait=wait)
            return {"id": src.id, "title": getattr(src, "title", title or document_id)}


async def sharing_status(profile_name: str, notebook_id: str) -> dict[str, Any]:
    """只读取真实共享列表。区分所有者、编辑者和只读用户。"""
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            state = await client.sharing.get_status(notebook_id)
    return {
        "is_public": state.is_public,
        "share_url": state.share_url if state.is_public else None,
        "can_publish": getattr(state, "is_public_sharing_allowed", None),
        "members": [
            {"email": u.email.strip().lower(), "role": u.permission.name.lower()}
            for u in state.shared_users if u.email
        ],
    }


async def publish_notebook(profile_name: str, notebook_id: str) -> str | None:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            result = await client.sharing.set_public(notebook_id, True)
            if not result.is_public:
                raise RuntimeError("未能确认公开链接已开启，请刷新共享状态")
            return result.share_url


async def list_cloud_artifacts(profile_name: str, notebook_id: str) -> list[dict[str, Any]]:
    """只读核对云端产物，绝不在同步或恢复路径中启动生成。"""
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            return [_serialize_artifact(a) for a in await client.artifacts.list(notebook_id)]


async def share_editor(
    profile_name: str, notebook_id: str, email: str, *, notify: bool = False
) -> dict[str, Any]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            status = await client.sharing.add_user(
                notebook_id,
                email,
                permission=SharePermission.EDITOR,
                notify=notify,
            )
            return {
                "shared_email": email,
                "permission": "editor",
                "users_count": len(getattr(status, "shared_users", []) or []),
            }


async def ask_question(
    profile_name: str,
    notebook_id: str,
    question: str,
    *,
    source_ids: list[str] | None = None,
    save_as_note: bool = False,
    note_title: str | None = None,
) -> dict[str, Any]:
    async with _get_lock(profile_name):
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
            res = await client.chat.ask(notebook_id, question, source_ids=source_ids)
            saved_note_id = None
            if save_as_note:
                note = await client.chat.save_answer_as_note(notebook_id, res, title=note_title)
                saved_note_id = getattr(note, "id", None)
            return {
                "answer": res.answer,
                "conversation_id": res.conversation_id,
                "turn_number": res.turn_number,
                "references_count": len(res.references or []),
                "saved_note_id": saved_note_id,
            }


def _safe_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


_LANG_ALIASES: dict[str, str] = {
    "zh-hans": "zh_Hans",
    "zh_hans": "zh_Hans",
    "zh-cn": "zh_Hans",
    "zh_cn": "zh_Hans",
    "zh": "zh_Hans",
    "cn": "zh_Hans",
    "chinese": "zh_Hans",
    "简体中文": "zh_Hans",
    "中文": "zh_Hans",
    "zh-hant": "zh_Hant",
    "zh_hant": "zh_Hant",
    "zh-tw": "zh_Hant",
    "zh_tw": "zh_Hant",
    "zh-hk": "zh_Hant",
    "zh_hk": "zh_Hant",
    "繁體中文": "zh_Hant",
    "繁体中文": "zh_Hant",
    "en-us": "en",
    "en_us": "en",
    "en-gb": "en",
    "en_gb": "en",
    "english": "en",
    "英文": "en",
    "英语": "en",
}

_SUPPORTED_LANG_CI: dict[str, str] = {k.lower(): k for k in SUPPORTED_LANGUAGES}

ENGLISH_ONLY_STUDIO_KINDS: frozenset[str] = frozenset({"cinematic_video"})


def normalize_studio_language(language: str | None) -> str:
    """Normalize BCP-47/UI language codes (e.g. ``zh-Hans``, ``zh-CN``) to Google's wire code (``zh_Hans``)."""
    raw = (language or "").strip()
    if not raw:
        return "zh_Hans"
    low = raw.lower()
    if low in _LANG_ALIASES:
        return _LANG_ALIASES[low]
    underscored = raw.replace("-", "_")
    u_low = underscored.lower()
    if u_low in _LANG_ALIASES:
        return _LANG_ALIASES[u_low]
    if u_low in _SUPPORTED_LANG_CI:
        return _SUPPORTED_LANG_CI[u_low]
    primary = u_low.split("_", 1)[0]
    if primary in _SUPPORTED_LANG_CI:
        return _SUPPORTED_LANG_CI[primary]
    raise ValueError(
        f"不支持的输出语言代码 {language!r}，请使用 Google 支持的代码（如 zh_Hans / zh_Hant / en / ja / ko）"
    )


def resolve_studio_language_for_kind(kind: str, language: str | None) -> tuple[str, str | None]:
    """Resolve wire language and force ``en`` up front for English-only Studio kinds."""
    normalized = normalize_studio_language(language)
    if (kind or "").strip() in ENGLISH_ONLY_STUDIO_KINDS:
        if normalized != "en":
            return "en", f"电影级视频固定使用英文输出（已自动由 {normalized} 锁定为 en）"
        return "en", None
    return normalized, None


_STUDIO_EXT_MAP: dict[str, str] = {
    "audio": ".m4a",
    "video": ".mp4",
    "cinematic_video": ".mp4",
    "slide_deck": ".pdf",
    "quiz": ".md",
    "flashcards": ".md",
    "infographic": ".png",
    "report": ".md",
    "study_guide": ".md",
    "data_table": ".csv",
    "mind_map": ".json",
}


async def generate_and_download(
    profile_name: str,
    notebook_id: str,
    kind: str,
    output_dir: str | Path,
    *,
    instructions: str | None = None,
    language: str = "zh_Hans",
    later: bool = False,
    source_ids: list[str] | None = None,
    title_prefix: str = "",
    on_started: Callable[[str, str | None], Any] | None = None,
    on_download_auth_error: Callable[[], Any] | None = None,
    resume_task_id: str | None = None,
    submit_only: bool = False,
) -> dict[str, Any]:
    """Generate (or resume an already-submitted) Studio artifact and download it locally."""
    if not (resume_task_id or "").strip() and kind == "data_table":
        raise ValueError("上游已停用新建数据表，仍可下载已有数据表")
    resolved_lang, language_note = resolve_studio_language_for_kind(kind, language)
    out_dir = Path(output_dir)
    if not submit_only:
        out_dir.mkdir(parents=True, exist_ok=True)
    stamp = _safe_stamp()
    safe_prefix = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (title_prefix or "").strip()).strip(". ")[:60]
    prefix = f"{safe_prefix}_" if safe_prefix else ""

    ext = _STUDIO_EXT_MAP.get(kind, ".bin")
    task_id = (resume_task_id or "").strip()
    is_scheduled = False
    if task_id and kind == "mind_map" and submit_only:
        return {"status": "submitted_timeout", "remote_task_id": task_id,
                "local_drive_path": None, "note": "已记录云端思维导图 ID"}

    if task_id and kind != "mind_map":
        # Two-phase resume: skip Phase 1 submission so server restarts never burn double Ultra quota.
        logger.info("Resuming existing remote Studio task_id=%s for %s (%s)", task_id, profile_name, kind)
        resume_note = f"已从断点续接云端任务 (task_id={task_id}，零重复耗额)"
        language_note = f"{language_note} · {resume_note}" if language_note else resume_note
    else:
        # Phase 1 (locked): submit creation RPC and immediately capture task_id.
        async with _get_lock(profile_name):
            async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as client:
                if kind == "mind_map":
                    mm = await client.artifacts.generate_mind_map(
                        notebook_id, source_ids=source_ids, language=resolved_lang, instructions=instructions
                    )
                    if submit_only:
                        if not mm.note_id:
                            raise RuntimeError("NotebookLM 未返回思维导图 ID")
                        if on_started:
                            maybe = on_started(mm.note_id, language_note)
                            if hasattr(maybe, "__await__"):
                                await maybe
                        return {"status": "submitted_timeout", "remote_task_id": mm.note_id,
                                "local_drive_path": None, "note": "已生成云端思维导图"}
                    target = out_dir / f"{prefix}mind_map_{stamp}.json"
                    if mm.mind_map is not None:
                        target.write_text(json.dumps(mm.mind_map, ensure_ascii=False, indent=2), encoding="utf-8")
                    else:
                        await client.artifacts.download_mind_map(notebook_id, str(target))
                    return {
                        "status": "done",
                        "remote_task_id": mm.note_id or "",
                        "local_drive_path": str(target),
                        "title": f"{prefix}mind_map_{stamp}",
                        "note": None,
                    }

                if kind == "audio":
                    gen = await client.artifacts.generate_audio(
                        notebook_id, source_ids=source_ids, language=resolved_lang, instructions=instructions, later=later
                    )
                elif kind == "video":
                    gen = await client.artifacts.generate_video(
                        notebook_id, source_ids=source_ids, language=resolved_lang, instructions=instructions, later=later
                    )
                elif kind == "cinematic_video":
                    gen = await client.artifacts.generate_cinematic_video(
                        notebook_id, source_ids=source_ids, language="en", instructions=instructions
                    )
                elif kind == "slide_deck":
                    gen = await client.artifacts.generate_slide_deck(
                        notebook_id, source_ids=source_ids, language=resolved_lang, instructions=instructions, later=later
                    )
                elif kind == "quiz":
                    gen = await client.artifacts.generate_quiz(
                        notebook_id, source_ids=source_ids, instructions=instructions, later=later
                    )
                elif kind == "flashcards":
                    gen = await client.artifacts.generate_flashcards(
                        notebook_id, source_ids=source_ids, instructions=instructions, later=later
                    )
                elif kind == "infographic":
                    gen = await client.artifacts.generate_infographic(
                        notebook_id, source_ids=source_ids, language=resolved_lang, instructions=instructions, later=later
                    )
                elif kind == "report":
                    gen = await client.artifacts.generate_report(
                        notebook_id,
                        report_format=ReportFormat.BRIEFING_DOC,
                        source_ids=source_ids,
                        language=resolved_lang,
                        extra_instructions=instructions,
                        later=later,
                    )
                elif kind == "study_guide":
                    gen = await client.artifacts.generate_study_guide(
                        notebook_id,
                        source_ids=source_ids,
                        language=resolved_lang,
                        extra_instructions=instructions,
                        later=later,
                    )
                elif kind == "data_table":
                    gen = await client.artifacts.generate_data_table(
                        notebook_id, source_ids=source_ids, language=resolved_lang, instructions=instructions
                    )
                else:
                    raise ValueError(f"Unsupported Studio artifact kind: {kind}")

                task_id = gen.task_id
                is_scheduled = bool(later or gen.is_scheduled)

        if on_started and task_id:
            maybe = on_started(task_id, language_note)
            if hasattr(maybe, "__await__"):
                await maybe

    if is_scheduled:
        return {
            "status": "deferred_later",
            "remote_task_id": task_id,
            "local_drive_path": None,
            "title": f"{prefix}{kind}_{stamp}",
            "note": language_note,
        }

    if submit_only:
        if not task_id:
            raise RuntimeError("NotebookLM 未返回生成任务 ID")
        return {"status": "submitted_timeout", "remote_task_id": task_id, "local_drive_path": None,
                "note": "已提交云端 Studio，完成后可在 Fleet 同步成品"}

    # Phase 2 (unlocked): poll long-running cloud generation without starving UI/other calls on this profile.
    wait_timeout = 2700.0 if kind == "cinematic_video" else (900.0 if kind in ("video", "audio", "slide_deck") else 600.0)
    try:
        async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as poll_client:
            final_status = await poll_client.artifacts.wait_for_completion(
                notebook_id,
                task_id,
                initial_interval=5.0,
                max_interval=15.0,
                timeout=wait_timeout,
            )
    except TimeoutError:
        msg_prefix = f"{language_note}；" if language_note else ""
        return {
            "status": "submitted_timeout",
            "remote_task_id": task_id,
            "local_drive_path": None,
            "title": f"{prefix}{kind}_{stamp}",
            "note": f"{msg_prefix}云端渲染耗时较长仍在后台生成 (task_id={task_id})，稍后请在笔记本子页点「实时同步此本」",
        }

    if final_status.is_failed:
        raise RuntimeError(
            f"Generation failed ({final_status.error_code or 'ERROR'}): {final_status.error or 'unknown'}"
        )
    if not final_status.is_complete:
        raise RuntimeError(f"Generation ended in non-complete state: {final_status.status}")

    target = out_dir / f"{prefix}{kind}_{stamp}{ext}"
    artifact_id = final_status.task_id or task_id

    # Phase 3 (locked): download the finished Studio artifact to local Drive Hub.
    # Long-running renders (e.g., 30+ min cinematic_video) can see short-lived media cookies
    # expire before download; retry once after invoking on_download_auth_error if provided.
    async def _download_once() -> None:
        async with _get_lock(profile_name):
            async with NotebookLMClient.from_storage(profile=profile_name, config=_CLIENT_CONFIG) as dl_client:
                if kind == "audio":
                    await dl_client.artifacts.download_audio(notebook_id, str(target), artifact_id=artifact_id)
                elif kind in ("video", "cinematic_video"):
                    await dl_client.artifacts.download_video(notebook_id, str(target), artifact_id=artifact_id)
                elif kind == "slide_deck":
                    await dl_client.artifacts.download_slide_deck(
                        notebook_id, str(target), artifact_id=artifact_id, output_format="pdf"
                    )
                elif kind == "quiz":
                    await dl_client.artifacts.download_quiz(
                        notebook_id, str(target), artifact_id=artifact_id, output_format="markdown"
                    )
                elif kind == "flashcards":
                    await dl_client.artifacts.download_flashcards(
                        notebook_id, str(target), artifact_id=artifact_id, output_format="markdown"
                    )
                elif kind == "infographic":
                    await dl_client.artifacts.download_infographic(notebook_id, str(target), artifact_id=artifact_id)
                elif kind in ("report", "study_guide"):
                    await dl_client.artifacts.download_report(notebook_id, str(target), artifact_id=artifact_id)
                elif kind == "data_table":
                    await dl_client.artifacts.download_data_table(notebook_id, str(target), artifact_id=artifact_id)

    try:
        await _download_once()
    except Exception as dl_exc:  # noqa: BLE001
        err_low = str(dl_exc).lower()
        is_auth_dl_err = isinstance(dl_exc, AuthError) or any(
            tok in err_low for tok in ("http 401", "http 403", "authentication failed", "unauthorized", "forbidden")
        )
        if is_auth_dl_err and on_download_auth_error is not None:
            logger.warning(
                "Artifact download auth error for %s (%s), attempting silent session refresh and single retry: %s",
                profile_name,
                kind,
                dl_exc,
            )
            refreshed = await on_download_auth_error()
            if refreshed:
                await _download_once()
            else:
                raise
        else:
            raise

    return {
        "status": "done",
        "remote_task_id": artifact_id,
        "local_drive_path": str(target),
        "title": target.stem,
        "note": language_note,
    }


_KNOWN_APP_HOSTS = frozenset(PERSONAL_APP_HOSTS | ENTERPRISE_APP_HOSTS)


def _extract_curl_context(unwrapped: str) -> tuple[str | None, int | None]:
    """Extract target NotebookLM host and ?authuser=N index from a pasted cURL command."""
    url_match = re.search(r"""(?:^|\s)--url\s+['"]?(https://[^\s'"]+)""", unwrapped, flags=re.IGNORECASE)
    candidates = [url_match.group(1)] if url_match else [m.group(0) for m in re.finditer(r"https://[^\s'\"]+", unwrapped, flags=re.IGNORECASE)]
    for candidate in candidates:
        parsed = urlparse(candidate)
        host = (parsed.hostname or "").lower()
        if host in _KNOWN_APP_HOSTS:
            raw_au = (parse_qs(parsed.query).get("authuser") or [None])[0]
            parsed_authuser = int(raw_au) if isinstance(raw_au, str) and raw_au.isdigit() else None
            return host, parsed_authuser
    return None, None


def _normalize_same_site(val: Any) -> str:
    s = str(val or "").strip().lower()
    if s in ("lax",):
        return "Lax"
    if s in ("strict",):
        return "Strict"
    return "None"


def _infer_cookie_defaults(name: str, value: str, *, app_host: str | None = None) -> dict[str, Any]:
    if name in ("OSID", "__Secure-OSID", "__Host-OSID"):
        domain = app_host or get_base_host()
        http_only = True
        secure = True
    elif name == "LSID" or name.startswith("__Host-"):
        domain = "accounts.google.com"
        http_only = True
        secure = True
    else:
        domain = ".google.com"
        http_only = name.startswith("__Secure-") or name in ("SID", "HSID", "SSID", "NID")
        secure = name.startswith("__Secure-") or name in ("SID", "SAPISID", "SSID")
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": "/",
        "expires": -1,
        "httpOnly": http_only,
        "secure": secure,
        "sameSite": "None",
    }


def _parse_cookie_pairs(cookie_header: str, *, app_host: str | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for part in cookie_header.split(";"):
        seg = part.strip()
        if not seg or "=" not in seg:
            continue
        k, v = seg.split("=", 1)
        name = k.strip()
        val = v.strip()
        if not name or not val:
            continue
        # Strip accidental surrounding quotes from cmd curl ^"foo^" if present
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        items.append(_infer_cookie_defaults(name, val, app_host=app_host))
    return items


def parse_raw_cookie_bundle(raw_text: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse Chrome 'Copy as cURL' (bash/cmd), raw Cookie header, or JSON, returning (cookies, meta)."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("请粘贴 Copy as cURL、Cookie 字符串或导出的 JSON 内容")

    if text.startswith("{") or text.startswith("["):
        try:
            parsed = json.loads(text)
            raw_list = parsed.get("cookies") if isinstance(parsed, dict) else parsed
            if not isinstance(raw_list, list):
                raise ValueError("JSON 中未找到 cookies 数组")
            authuser: int | None = None
            if isinstance(parsed, dict):
                nb_meta = parsed.get("notebooklm")
                if isinstance(nb_meta, dict) and isinstance(nb_meta.get("account"), dict):
                    raw_au = nb_meta["account"].get("authuser")
                    if type(raw_au) is int and raw_au >= 0:
                        authuser = raw_au
            out: list[dict[str, Any]] = []
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                value = str(item.get("value") or "")
                domain = str(item.get("domain") or "").strip()
                if not name or not domain:
                    continue
                exp = item.get("expires", item.get("expirationDate", -1))
                try:
                    exp_num = -1 if exp is None or float(exp) <= 0 else float(exp)
                except (TypeError, ValueError):
                    exp_num = -1
                out.append(
                    {
                        "name": name,
                        "value": value,
                        "domain": domain,
                        "path": str(item.get("path") or "/"),
                        "expires": exp_num,
                        "httpOnly": bool(item.get("httpOnly", item.get("http_only", False))),
                        "secure": bool(item.get("secure", False)),
                        "sameSite": _normalize_same_site(item.get("sameSite")),
                    }
                )
            if out:
                return out, {"source_host": None, "authuser": authuser}
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON 格式无效: {exc}") from exc

    # Unwrap bash `\` and Windows cmd `^` line continuations
    unwrapped = re.sub(r"[\^\\]\r?\n\s*", " ", text)
    if "^" in unwrapped and ("curl " in unwrapped.lower() or "^\"" in text):
        unwrapped = unwrapped.replace('^"', '"').replace("^^", "^")

    source_host, parsed_authuser = _extract_curl_context(unwrapped)

    cookie_hdr = ""
    for pat in (
        r"""(?:^|\s)(?:-H|--header)\s+(['"])\s*cookie\s*:\s*(.*?)\1""",
        r"""(?:^|\s)(?:-b|--cookie)\s+(['"])(.*?)\1""",
    ):
        m = re.search(pat, unwrapped, flags=re.IGNORECASE | re.DOTALL)
        if m:
            cookie_hdr = m.group(2).strip()
            break

    if not cookie_hdr:
        for line in unwrapped.splitlines():
            line_s = line.strip()
            if re.match(r"^cookie\s*:", line_s, flags=re.IGNORECASE):
                cookie_hdr = re.sub(r"^cookie\s*:\s*", "", line_s, flags=re.IGNORECASE)
                break

    if not cookie_hdr and "=" in unwrapped and not unwrapped.lower().startswith("curl "):
        cookie_hdr = re.sub(r"^cookie\s*:\s*", "", unwrapped, flags=re.IGNORECASE).strip()

    parsed_items = _parse_cookie_pairs(cookie_hdr, app_host=source_host) if cookie_hdr else []
    if not parsed_items:
        raise ValueError(
            "未能解析出任何 Cookie，请确认复制的是 notebook.google.com 或 notebooklm.google.com 的 cURL (bash/cmd) 或 Cookie 字符串"
        )
    return parsed_items, {"source_host": source_host, "authuser": parsed_authuser}


def parse_raw_cookie_input(raw_text: str) -> list[dict[str, Any]]:
    """Parse Chrome 'Copy as cURL' (bash/cmd), raw Cookie header, or Cookie-Editor/CDP JSON."""
    cookies, _ = parse_raw_cookie_bundle(raw_text)
    return cookies


def import_cookies_into_profile(
    profile_name: str,
    cookies: list[dict[str, Any]],
    *,
    email: str | None = None,
    authuser: int | None = None,
) -> dict[str, Any]:
    """Validate and save Google/NotebookLM cookies cleanly into ~/.notebooklm/profiles/<profile>/storage_state.json."""
    dedup: dict[tuple[str, str, str], dict[str, Any]] = {}
    for c in cookies:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        value = str(c.get("value") or "")
        domain = str(c.get("domain") or "").strip()
        path = str(c.get("path") or "/")
        if not name or not domain or not _is_allowed_auth_domain(domain):
            continue
        exp = c.get("expires", c.get("expirationDate", -1))
        try:
            exp_num = -1 if exp is None or float(exp) <= 0 else float(exp)
        except (TypeError, ValueError):
            exp_num = -1
        dedup[(name, domain, path)] = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": path,
            "expires": exp_num,
            "httpOnly": bool(c.get("httpOnly", c.get("http_only", False))),
            "secure": bool(c.get("secure", False)),
            "sameSite": _normalize_same_site(c.get("sameSite")),
        }

    normalized = list(dedup.values())
    names = {c["name"] for c in normalized}
    missing = set(MINIMUM_REQUIRED_COOKIES) - names
    if missing:
        raise ValueError(
            f"缺少关键 Google 认证 Cookie ({', '.join(sorted(missing))})。请先确认已在浏览器成功登录 https://notebook.google.com/ 并看到笔记本列表后再同步。"
        )

    lsid_domains = {"accounts.google.com", ".accounts.google.com"}
    osid_domains = {
        "notebook.google.com",
        ".notebook.google.com",
        "notebooklm.google.com",
        ".notebooklm.google.com",
    }
    has_lsid = any(
        c["name"] == "LSID" and c["domain"].lower() in lsid_domains and c["value"]
        for c in normalized
    )
    has_osid = any(
        c["name"] in {"OSID", "__Secure-OSID"}
        and c["domain"].lower() in osid_domains
        and c["value"]
        for c in normalized
    )
    has_sec = _has_valid_secondary_binding(names)
    persistence_level = "long_term" if has_lsid else "short_term"
    storage_path = get_storage_path(profile=profile_name)
    storage_path.parent.mkdir(parents=True, exist_ok=True)
    clean_email = (email or "").strip() or None
    resolved_authuser = authuser if (isinstance(authuser, int) and authuser >= 0) else 0
    should_set = bool(clean_email or authuser is not None)
    replace_profile_from_login(
        storage_path,
        {"cookies": normalized, "origins": []},
        include_domains=None,
        account_mode="set" if should_set else "keep",
        account_authuser=resolved_authuser if should_set else None,
        account_email=clean_email,
    )
    return {
        "saved": True,
        "profile": profile_name,
        "cookie_count": len(normalized),
        "has_secondary_binding": has_sec,
        "has_lsid": has_lsid,
        "has_osid": has_osid,
        "persistence_level": persistence_level,
        "authuser": resolved_authuser,
        "storage_path": str(storage_path),
    }


def launch_nlm_login(profile_name: str, *, browser: str = "chrome") -> dict[str, Any]:
    """Launch an interactive browser login window for a single isolated profile."""
    from ..core.win_runtime import is_frozen

    if is_frozen():
        cmd = [sys.executable, "--nlm-login", profile_name, browser]
    else:
        cmd = [sys.executable, "-m", "notebooklm", "-p", profile_name, "login", "--browser", browser]
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    proc = subprocess.Popen(cmd, creationflags=flags)
    return {
        "launched": True,
        "pid": proc.pid,
        "profile": profile_name,
        "browser": browser,
        "command": subprocess.list2cmdline(cmd),
        "message": f"已启动 {profile_name} 的 NotebookLM 登录会话窗口，请在新窗口中登录 Google 后等待自动保存。",
    }
