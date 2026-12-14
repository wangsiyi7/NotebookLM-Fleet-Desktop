"""协作候选与成本规则。实际水位取自已核验的最近一份账号快照。"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from ..adapters.nlm_py_adapter import resolve_studio_language_for_kind

# Google 用量接口可能尚未为某个动作返回 kind。数字码和 kind 均能匹配。
# 参考值仅用于 ULTRA 已实测动作，不能折算成其他等级的真实报价。
ACTION_INFO = {
    "audio": (1, "audio_overview", 1.95),
    "video": (2, "video_overview", 2.07),
    "cinematic_video": (3, "breakdowns_video", 14.50),
    "infographic": (5, "infographic", 0.41),
    "slide_deck": (6, "slides", 2.33),
    "report": (7, "reports", None),
    "study_guide": (7, "reports", None),
    "data_table": (8, "tables", None),
    "flashcards": (9, "flashcards", None),
    "quiz": (10, "quiz", None),
    "mind_map": (11, "mindmap", None),
    "chat": (18, "qna", None),
    "medium_comic": (27, None, 1.31),
    "long_comic": (28, None, 2.57),
}
STUDIO_TASKS = frozenset(ACTION_INFO) - {"chat", "medium_comic", "long_comic"}
POLICIES = ("imminent_reset", "max_remaining", "conserve_ultra", "balanced")
SLOT_LIMIT = 6


def action_row(account: dict, action: str) -> dict | None:
    if action not in ACTION_INFO:
        return None
    code, name, _ = ACTION_INFO[action]
    return next((r for r in account.get("actions") or [] if isinstance(r, dict)
                 and (r.get("code") == code or (name and r.get("kind") == name))), None)


def action_cost(account: dict, action: str) -> float | None:
    price = (action_row(account, action) or {}).get("estimated_cost_percent")
    if isinstance(price, (int, float)) and math.isfinite(price) and price >= 0:
        return round(float(price), 5)
    if account.get("tier") == "ultra" and action in ACTION_INFO:
        return ACTION_INFO[action][2]
    return None


def minutes_until(value: str | None, now: datetime | None = None) -> int | None:
    if not value:
        return None
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        seconds = (at - (now or datetime.now(timezone.utc))).total_seconds()
        return max(0, math.floor(seconds / 60)) if seconds > 0 else None
    except (ValueError, TypeError):
        return None


def generation_options(action: str, language: str, text: str | None, *, chinese: bool = True) -> dict:
    lang, _ = resolve_studio_language_for_kind(action, language)
    instructions = (text or "").strip()
    if action == "cinematic_video" and chinese and language in {"zh_Hans", "zh_Hant"}:
        lead = "请全程使用简体中文旁白与字幕。" if language == "zh_Hans" else "請全程使用繁體中文旁白與字幕。"
        instructions = (lead + "\n" + instructions.removeprefix(lead).strip()).strip()
    return {"language": lang, "instructions": instructions or None}


def candidate(account: dict, *, owner_id: int, editors: set[str], actions: list[str],
              buffer: float, occupied: int, now: datetime | None = None) -> dict[str, Any]:
    online = bool(account["enabled"]) and account["nlm_auth_status"] == "ok"
    owner = account["id"] == owner_id
    editor = account["email"].strip().lower() in editors
    pct = account.get("five_hour_remaining_pct")
    week = account.get("weekly_remaining_pct")
    minutes = minutes_until(account.get("five_hour_resets_at"), now)
    costs = {key: action_cost(account, key) for key in sorted(ACTION_INFO) if key != "chat"}
    total = (round(sum(costs[a] for a in actions), 5)
             if actions and all(costs[a] is not None for a in actions) else None)
    rows = [action_row(account, a) for a in actions] if actions else account.get("actions", [])
    slots = [r["remaining_deferred_artifact_generations"] for r in rows
             if r and isinstance(r.get("remaining_deferred_artifact_generations"), int)]
    free = max(0, min(SLOT_LIMIT, *slots)) if slots else None
    blocked = ""
    if not online:
        blocked = "请先授权此账号"
    elif "cinematic_video" in actions and account["tier"] != "ultra":
        blocked = "电影级视频需要 Ultra"
    elif account.get("quota_status") in (None, "error") or pct is None:
        blocked = "尚无可用的 5 小时快照"
    elif account.get("is_exhausted") or (week is not None and week < 5):
        blocked = "已达用量限制或周余量不足 5%"
    elif any(r and r.get("has_sufficient_quota") is False for r in rows if actions):
        blocked = "上游提示所选操作额度不足"
    elif pct <= 0 or pct - (total or 0) < buffer:
        blocked = "预计生成后低于预留额度"
    elif occupied + len(actions) > SLOT_LIMIT or free == 0 or (free is not None and free < len(actions)):
        blocked = "可用生成槽位不足"
    return {
        "id": account["id"], "alias": account["alias"], "email": account["email"],
        "tier": account["tier"], "is_owner": owner, "is_editor": editor, "online": online,
        "nlm_auth_status": account["nlm_auth_status"], "source_limit": account.get("source_limit"),
        "five_hour_remaining_pct": pct, "5h_remaining_pct": pct, "weekly_remaining_pct": week,
        "five_hour_resets_at": account.get("five_hour_resets_at"),
        "5h_resets_at": account.get("five_hour_resets_at"), "minutes_to_reset": minutes,
        "imminent": minutes is not None and minutes < 60 and (pct or 0) > 0,
        "remaining_deferred_artifact_generations": free, "local_in_flight": occupied,
        "quota_captured_at": account.get("quota_captured_at"),
        "estimated_cost_pct": total, "costs": costs, "blocked": blocked,
        "eligible": not blocked,
    }


def rank(item: dict, policy: str) -> tuple:
    pct = item["five_hour_remaining_pct"] or 0
    minutes = item["minutes_to_reset"]
    first = (not item["eligible"], not item["online"], item["is_owner"])
    if policy == "imminent_reset":
        sort = (not item["imminent"], minutes if minutes is not None else 9999, -pct)
    elif policy == "conserve_ultra":
        sort = (item["tier"] == "ultra", -pct)
    elif policy == "balanced":
        sort = (item["local_in_flight"], -min(pct, item["weekly_remaining_pct"] or 0), -pct)
    else:
        sort = (-pct,)
    return (*first, *sort, item["id"])
