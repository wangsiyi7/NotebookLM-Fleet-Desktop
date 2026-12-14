"""Read-only Notebook usage observations from a paired browser extension."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator

from ..core.discovery import Identity
from ..core.local_access import require_local
from ..db import fetch_all, get_db
from .accounts import _authorize_heartbeat

router = APIRouter(tags=["browser-usage"])
HISTORY_LIMIT = 96
Percent = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
Reason = Literal[
    "signed_out", "identity_mismatch", "wrong_page", "unavailable", "timeout",
    "unsupported", "ambiguous", "browser_closed", "scan_failed",
]
# Match the dates and clock labels of the usage dialog, not arbitrary text.
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DATE = (
    r"(?:[0-9]{1,2} *月 *[0-9]{1,2} *[日号號]?|[0-9]{1,2}[/.][0-9]{1,2}"
    rf"|{_MONTH} +[0-9]{{1,2}}|[0-9]{{1,2}} +{_MONTH}|明天|今天|明日|今日|tomorrow|today)"
)
_CLOCK = r"(?:上午|下午|凌晨|晚上|中午)? *(?:[01]?[0-9]|2[0-3])[:：][0-5][0-9](?: *[ap]\.?m\.?)?"
_RESET = re.compile(
    r"(?:resets? +(?:on +)?|(?:将于|將於|将在|將在|将|于|於|在)? *(?:重置时间|重設時間|刷新时间|重置|重设|重設|刷新)? *[:：]? *)"
    rf"(?:{_DATE}[, ]*)?(?:at *)?{_CLOCK}(?: *(?:重置|重设|重設|刷新))?",
    re.IGNORECASE | re.ASCII,
)


class BrowserUsage(Identity):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    browser_kind: Literal["chrome", "edge"]
    instance_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    ok: bool
    five_used: Percent | None = None
    weekly_used: Percent | None = None
    five_reset: str | None = Field(default=None, max_length=64)
    weekly_reset: str | None = Field(default=None, max_length=64)
    reason: Reason | None = None

    @field_validator("five_reset", "weekly_reset")
    @classmethod
    def time_only(cls, text: str | None) -> str | None:
        if text in (None, ""):
            return None
        text = text.replace("\u00a0", " ").replace("\u202f", " ").strip(" ")
        if not _RESET.fullmatch(text):
            raise ValueError("重置时间格式无效")
        return " ".join(text.split())

    @model_validator(mode="after")
    def valid_measurement(self) -> "BrowserUsage":
        if self.ok:
            if self.reason is not None or self.five_used is None or self.weekly_used is None:
                raise ValueError("请同时提供两项用量")
        elif not self.reason or any(v is not None for v in (
            self.five_used, self.weekly_used, self.five_reset, self.weekly_reset
        )):
            raise ValueError("检测失败时只允许提交分类原因")
        return self


@router.post("/api/accounts/browser-usage")
async def report_browser_usage(request: Request) -> dict[str, Any]:
    await _authorize_heartbeat(request)
    if not re.fullmatch(r"chrome-extension://[a-p]{32}", request.headers.get("origin", "")):
        raise HTTPException(403, "仅允许已配对的浏览器扩展上报用量")
    try:
        # Avoid returning raw input (including unexpected secrets) in FastAPI validation errors.
        sample = BrowserUsage.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(422, "浏览器用量报告格式无效") from None

    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        # sync_discovered stamps all members of a batch and its profile with the
        # same UTC microsecond. A newer batch invalidates an older slot mapping.
        async with db.execute(
            """SELECT a.id, a.enabled, a.authuser_slot, b.last_seen
                 FROM accounts a LEFT JOIN browser_bridges b
                   ON b.browser_kind=? AND b.instance_id=? AND b.detected_count>0
                  AND a.preferred_browser=b.browser_kind AND a.last_discovered_at=b.last_seen
                WHERE lower(trim(a.email))=? LIMIT 2""",
            (sample.browser_kind, sample.instance_id, sample.email),
        ) as cur:
            rows = await cur.fetchall()
        if (len(rows) != 1 or not rows[0]["enabled"] or not rows[0]["last_seen"]
                or rows[0]["authuser_slot"] != sample.authuser):
            raise HTTPException(409, "账号或浏览器配对已变化，请先重新同步")
        account_id = rows[0]["id"]
        now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        # Keep at most one failure, so repeated failures cannot evict the last good sample.
        await db.execute("DELETE FROM browser_usage_samples WHERE account_id=? AND ok=0", (account_id,))
        await db.execute(
            """INSERT INTO browser_usage_samples
               (account_id,browser_kind,authuser,observed_at,ok,five_used,weekly_used,
                five_reset,weekly_reset,reason) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (account_id, sample.browser_kind, sample.authuser, now, sample.ok,
             sample.five_used, sample.weekly_used, sample.five_reset, sample.weekly_reset, sample.reason),
        )
        if sample.ok:
            await db.execute(
                """DELETE FROM browser_usage_samples WHERE account_id=? AND id IN (
                   SELECT id FROM browser_usage_samples WHERE account_id=?
                   ORDER BY id DESC LIMIT -1 OFFSET ?)""",
                (account_id, account_id, HISTORY_LIMIT),
            )
        await db.commit()
    return {"ok": True, "account_id": account_id, "last_attempt_at": now}


@router.get("/api/system/browser-usage")
async def get_browser_usage(request: Request) -> dict[str, Any]:
    require_local(request)
    rows = await fetch_all(
        """SELECT s.* FROM browser_usage_samples s
              JOIN accounts a ON a.id=s.account_id AND a.enabled=1 ORDER BY s.account_id,s.id"""
    )
    by_account: dict[int, dict[str, Any]] = {}
    for row in rows:
        account_id = row["account_id"]
        item = by_account.setdefault(account_id, {
            "account_id": account_id, "history": [], "measured_at": None,
            "five_used": None, "weekly_used": None, "five_reset": None, "weekly_reset": None,
        })
        item.update(browser_kind=row["browser_kind"], authuser=row["authuser"], ok=bool(row["ok"]),
                    last_attempt_at=row["observed_at"], reason=row["reason"])
        if row["ok"]:
            sample = {"measured_at": row["observed_at"], "five_used": row["five_used"],
                      "weekly_used": row["weekly_used"]}
            item.update(sample, five_reset=row["five_reset"], weekly_reset=row["weekly_reset"])
            item["history"].append(sample)
    return {"items": list(by_account.values())}
