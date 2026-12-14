"""外部通道只接收经过校验的范围。授权材料留在宿主应用。"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
from typing import Any, Protocol


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


class Problem(ValueError):
    """可安全显示给操作者的错误。不要把上游异常作为 message。"""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def string(value: Any, name: str, limit: int) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or "\0" in value or re.search(r"[\ud800-\udfff]", value)):
        raise Problem("invalid", f"{name}不能为空，最多 {limit} 个字符")
    return value.strip()


def request_key(raw: str) -> str:
    if not isinstance(raw, str) or not re.fullmatch("[a-f0-9]{32}", raw):
        raise Problem("invalid_id", "请求标识应为 32 位小写十六进制字符串")
    return raw


def positive(raw: int, name: str = "版本号") -> int:
    if type(raw) is not int or not 1 <= raw <= 2**31 - 1:
        raise Problem("invalid", f"{name}需要正整数")
    return raw


@dataclass(frozen=True)
class Entry:
    """一条访问关系。entry 随账号身份和远端本变化，book 在共享账号间相同。"""

    entry: str
    book: str
    title: str
    account: str
    label: str
    kind: str  # local 或 notebook
    role: str
    sources: int
    blocked: str = ""
    row_id: int | None = None
    # 失去访问权后不能通过历史回执取回受保护正文。
    readable: bool = True

    def public(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Selection:
    entry: str
    # None 需在预览中明确显示为“全部”，空数组绝不扩大为全部。
    source_ids: tuple[str, ...] | None

    @classmethod
    def parse(cls, value: Any) -> Selection:
        if not isinstance(value, dict) or set(value) != {"entry", "source_ids"}:
            raise Problem("invalid_target", "必须明确指定访问关系和来源范围")
        key = string(value.get("entry"), "访问关系", 160)
        ids = value["source_ids"]
        if ids is None:
            return cls(key, None)
        if not isinstance(ids, list) or not 1 <= len(ids) <= 1000:
            raise Problem("empty_sources", "请选择至少一份来源，或明确选择全部")
        clean = tuple(sorted({string(v, "来源标识", 256) for v in ids}))
        if len(clean) != len(ids):
            raise Problem("duplicate_source", "来源不能重复")
        return cls(key, clean)

    def public(self) -> dict:
        return {"entry": self.entry, "source_ids": list(self.source_ids) if self.source_ids else None}


def selections(values: Any) -> list[Selection]:
    if not isinstance(values, list) or not 1 <= len(values) <= 12:
        raise Problem("scope", "每次请选择 1 至 12 本资料")
    chosen = [Selection.parse(item) for item in values]
    if len({s.entry for s in chosen}) != len(chosen):
        raise Problem("duplicate_entry", "同一目标请只选择一次")
    return chosen


class Provider(Protocol):
    """宿主必须在 ask 和 sources 内再次核对账号、笔记本与来源。"""

    async def catalog(self) -> tuple[list[Entry], list[dict]]: ...

    async def sources(self, entry: Entry) -> list[dict]: ...

    async def ask(self, entry: Entry, prompt: str, source_ids: tuple[str, ...] | None,
                  conversation_id: str | None) -> dict: ...

    async def capabilities(self) -> dict: ...
