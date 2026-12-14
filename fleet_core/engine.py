"""多入口共用的业务执行器。每次调用都显式指定工作区和访问关系。"""
from __future__ import annotations

import asyncio
import inspect
from collections import Counter
from pathlib import Path
from typing import Any

from . import PROTOCOL, __version__
from .contracts import Entry, Problem, Provider, Selection, canonical, digest, request_key, selections, string
from .device import DeviceBridge
from .prompts import render, validate_template
from .retrieval import search
from .store import Store


def counts(entries: list[Entry], accounts: list[dict], sets: list[dict]) -> dict:
    books = {e.book for e in entries if e.kind == "notebook"}
    return {"accounts": len(accounts), "notebooks": len(books),
            "documents": sum(e.kind == "local" for e in entries), "collections": len(sets)}


class Workspace:
    def __init__(self, root: Path, provider: Provider | None = None):
        self.store = Store(root)
        self.provider = provider

    async def _catalog(self) -> tuple[dict[str, Entry], list[dict]]:
        entries, accounts = await self.provider.catalog() if self.provider else ([], [])
        local = self.store.documents()
        by_id = {e.entry: e for e in [*local, *entries]}
        if len(by_id) != len(entries) + len(local):
            raise Problem("identity", "存在重复的访问身份，请检查目录", 409)
        return by_id, accounts

    async def summary(self) -> dict:
        catalog, accounts = await self._catalog()
        return counts(list(catalog.values()), accounts, self.store.collections())

    async def capabilities(self) -> dict:
        features = await self.provider.capabilities() if self.provider else {}
        return {"protocol": PROTOCOL, "core_version": __version__, "desktop": self.provider is not None,
                "operations": list(OPERATIONS), "hardware_presets": ["library.summary"],
                "local": {"kind": "extractive", "max_documents_per_run": 12,
                          "max_chars_per_document": 2_000_000, "max_question": 4096},
                "host": features}

    async def state(self) -> dict:
        catalog, accounts = await self._catalog()
        sets = self.store.collections()
        return {"summary": counts(list(catalog.values()), accounts, sets),
                "entries": [e.public() for e in catalog.values()], "accounts": accounts,
                "collections": sets, "prompts": self.store.prompts(), "runs": self.store.recent(),
                "capabilities": await self.capabilities()}

    async def key(self, event: dict) -> dict:
        # 设备只接触这条白名单。它不能成为通用的 command() 入口。
        snapshot = await self.summary()
        return DeviceBridge(self.store.root / "events.sqlite3").dispatch(event, lambda: snapshot)

    async def sources(self, entry: str) -> dict:
        entry = string(entry, "目标", 160)
        catalog, _ = await self._catalog()
        item = catalog.get(entry)
        if not item or not item.readable:
            raise Problem("access", "请先恢复该目标的访问权限", 403)
        if item.kind == "local":
            return {"sources": [{"id": entry, "title": item.title}]}
        if not self.provider or item.blocked:
            raise Problem("unavailable", item.blocked or "尚未接入此通道", 409)
        return {"sources": await self.provider.sources(item)}

    async def _resolve(self, targets: list[dict]) -> list[tuple[Selection, Entry]]:
        chosen = selections(targets)
        catalog, _ = await self._catalog()
        resolved = []
        seen = set()
        for selection in chosen:
            e = catalog.get(selection.entry)
            if not e:
                raise Problem("stale", "所选目标已移除或身份发生变化，请重新选择", 409)
            if e.book in seen:
                raise Problem("shared", "同一本共享笔记本只需选择一个执行账号", 409)
            if e.kind == "local" and selection.source_ids not in (None, (e.entry,)):
                raise Problem("source", "本地来源不属于该文档", 403)
            seen.add(e.book)
            resolved.append((selection, e))
        return resolved

    def remove_document(self, entry: str, fingerprint: str) -> dict:
        return self.store.remove_document(entry, string(fingerprint, "确认摘要", 64))

    async def save_collection(self, name: str, targets: list[dict], base: int = 0) -> dict:
        resolved = await self._resolve(targets)
        return self.store.save_collection(name, [s.public() for s, _ in resolved], base)

    def preview(self, topic: str, name: str = "直接提问", version: int = 1) -> dict:
        return render(self.store.prompt(name, version), topic)

    def preview_draft(self, template: str, topic: str) -> dict:
        body = validate_template(template)
        return render({"name": "草稿", "version": 0, "template": body, "template_hash": digest(body)}, topic)

    async def plan(self, targets: list[dict], topic: str, name: str = "直接提问", version: int = 1,
                   follow: str | None = None) -> dict:
        question = self.preview(topic, name, version)
        resolved = await self._resolve(targets)
        conversation = None
        locked_ids = None
        if follow is not None:
            previous = await self.receipt(request_key(follow))
            rows = previous.get("items", [])
            if len(resolved) != 1 or len(rows) != 1:
                raise Problem("follow", "只支持对单本原生回答继续提问", 409)
            s, e = resolved[0]
            old = rows[0]
            if (e.kind != "notebook" or old.get("state") != "done" or s.entry != old["entry"]
                    or not old.get("conversation_id") or s.public()["source_ids"] != old.get("source_ids")):
                raise Problem("follow", "续聊必须保持原账号、笔记本和来源范围", 409)
            conversation = old["conversation_id"]
            locked_ids = old.get("used_sources")
            if not locked_ids:
                raise Problem("follow", "上一轮来源记录不完整，无法安全续聊", 409)
        items = []
        for s, e in resolved:
            reason = e.blocked or ("当前无权访问" if not e.readable else "")
            items.append({**s.public(), "locked_ids": locked_ids, "title": e.title, "account": e.account, "label": e.label,
                          "kind": e.kind, "book": e.book, "row_id": e.row_id,
                          "state": "blocked" if reason else "queued", "reason": reason})
        cloud = sum(e["kind"] == "notebook" and e["state"] == "queued" for e in items)
        payload = {"prompt": question, "topic": topic.strip(), "items": items, "cloud_calls": cloud,
                   "follow": follow, "conversation": conversation}
        payload["approval"] = digest(canonical(payload))
        return payload

    async def receipt(self, request_id: str) -> dict:
        row = self.store.run(request_key(request_id))
        catalog, _ = await self._catalog()
        for item in row.get("items", []):
            current = catalog.get(item["entry"])
            if current and item["state"] == "blocked" and not item.get("answer"):
                continue
            if not current or not current.readable:
                row["conversation"] = None
                key = item["entry"]
                item.clear()
                item.update(entry=key, title="已受限资料", state="restricted", reason="身份已变化或访问已撤销")
                row["restricted"] = True
        return row

    async def brief(self, request_id: str) -> dict:
        """按本汇编，保留各自的引用编号。无模型推断，也不把一份答案再发往另一本。"""
        row = await self.receipt(request_id)
        if row["state"] == "removed":
            raise Problem("removed", "关联资料已删除", 410)
        lines = ["# 证据汇编", "", row["topic"], "",
                 f"模板 {row['prompt']['name']} v{row['prompt']['version']} · {request_id}", ""]
        for idx, item in enumerate(row["items"], 1):
            lines.extend([f"## {idx}. {item['title']} · {item.get('label', '')}", ""])
            if item["state"] != "done":
                lines.append(item.get("reason") or item["state"])
            else:
                if item["kind"] != "local":
                    lines.append(item["answer"])
                if not item["references"]:
                    lines.append("未收到可核验引用")
                for ref in item["references"]:
                    mark = ref.get("line")
                    where = f"第 {mark} 行" if mark else ref.get("title") or ref["source_id"]
                    lines.append(f"\n[{idx}.{ref['number']}] {where} · {ref.get('quote') or '仅返回来源定位'}")
            lines.append("")
        return {"id": request_id, "markdown": "\n".join(lines), "restricted": bool(row.get("restricted"))}

    async def execute(self, request_id: str, targets: list[dict], topic: str, name: str = "直接提问",
                      version: int = 1, follow: str | None = None, approval: str | None = None) -> dict:
        key = request_key(request_id)
        # 按请求指纹判重，通道状态变化也不会导致再执行。
        identity = {"targets": [s.public() for s in selections(targets)],
                    "topic": string(topic, "问题", 4096), "name": string(name, "模板名", 80),
                    "version": version, "follow": follow}
        fingerprint = digest(canonical(identity))
        if self.store.exists(key, fingerprint):
            return {**(await self.receipt(key)), "replayed": True}
        payload = await self.plan(**identity)
        if (payload["cloud_calls"] or approval is not None) and approval != payload["approval"]:
            raise Problem("approval", "请在最新的执行预览中确认账号、问题和来源", 409)
        if not self.store.claim(key, fingerprint, payload):
            return {**(await self.receipt(key)), "replayed": True}
        try:
            await self._execute_items(key, payload)
        except BaseException:
            for item in payload["items"]:
                if item["state"] in {"queued", "running"}:
                    item.update(state="uncertain", reason="执行被中断，请先核对状态")
            self.store.save(key, "uncertain", payload)
            raise
        return {**(await self.receipt(key)), "replayed": False}

    async def _execute_items(self, key: str, payload: dict) -> None:
        accounts: dict[str, asyncio.Lock] = {}
        concurrency = asyncio.Semaphore(3)

        async def worker(item: dict):
            if item["state"] != "queued":
                return
            async with accounts.setdefault(item["account"], asyncio.Lock()), concurrency:
                item.update(state="running")
                if not self.store.save(key, "running", payload):
                    return
                try:
                    async with asyncio.timeout(95):
                        catalog, _ = await self._catalog()
                        entry = catalog.get(item["entry"])
                        if not entry or not entry.readable or entry.blocked:
                            raise Problem("access", "当前访问关系不可用，请重新核验权限", 403)
                        if entry.kind == "local":
                            doc = self.store.document(entry.entry)
                            matches = await asyncio.to_thread(search, doc["body"], payload["topic"])
                            refs = [{"number": i, "source_id": doc["entry"], "sha": doc["sha"],
                                     "unit": "unicode", **m} for i, m in enumerate(matches, 1)]
                            if refs:
                                item.update(state="done", references=refs, answer="\n\n".join(r["quote"] for r in refs))
                            else:
                                item.update(state="no_match", reason="本地原文没有匹配片段")
                        elif self.provider:
                            ids = item.get("locked_ids") or item["source_ids"]
                            selected = tuple(ids) if ids is not None else None
                            result = await self.provider.ask(entry, payload["prompt"]["text"], selected,
                                                             payload["conversation"])
                            self._answer(item, result, selected)
                        else:
                            raise Problem("unavailable", "无可用提供方", 409)
                except Problem as exc:
                    item.update(state="uncertain" if exc.code == "uncertain" else "blocked",
                                reason=str(exc), code=exc.code)
                except Exception:
                    item.update(state="uncertain", reason="通道未返回可确认的结果，请先核对，勿重复发送")
                self.store.save(key, "running", payload)

        async with asyncio.TaskGroup() as group:
            for item in payload["items"]:
                group.create_task(worker(item))
        states = Counter(i["state"] for i in payload["items"])
        if states["done"] == len(payload["items"]):
            state = "done"
        elif states["done"]:
            state = "partial"
        elif states["uncertain"]:
            state = "uncertain"
        elif states["no_match"] == len(payload["items"]):
            state = "no_match"
        else:
            state = "blocked"
        self.store.save(key, state, payload)

    @staticmethod
    def _answer(item: dict, result: dict, selected: tuple[str, ...] | None):
        answer = result.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise Problem("empty_answer", "上游未返回有效回答，请核对原生对话")
        references = []
        used = result.get("used_sources")
        if (not isinstance(used, list) or not used or not all(isinstance(s, str) and s for s in used)
                or (selected and set(selected) != set(used))):
            raise Problem("source", "返回的来源范围和请求不一致，已隐藏回答", 409)
        for ref in (result.get("references") or []):
            if ref.get("source_id") not in used:
                raise Problem("source", "发现超出范围的引用，已隐藏回答", 409)
            safe = {k: ref[k] for k in ("source_id", "number", "title", "quote", "start", "end", "unit") if k in ref}
            safe["number"] = safe.get("number") or len(references)+1
            references.append(safe)
        item.update(state="done", answer=answer.strip(), references=references,
                    used_sources=used, conversation_id=result.get("conversation_id"), turn=result.get("turn"))

    async def command(self, operation: str, args: dict[str, Any]) -> dict:
        if not isinstance(operation, str) or operation not in OPERATIONS:
            raise Problem("operation", "不支持此操作", 404)
        method = OPERATIONS[operation]
        fn = getattr(self.store, method[6:]) if method.startswith("store.") else getattr(self, method)
        try:
            if not isinstance(args, dict):
                raise TypeError()
            inspect.signature(fn).bind(**args)
        except TypeError as exc:
            raise Problem("arguments", "参数缺失或包含未知字段") from exc
        value = fn(**args)
        return await value if inspect.isawaitable(value) else value


OPERATIONS = {
    "library.summary": "summary", "workspace.state": "state", "capabilities.list": "capabilities",
    "document.add": "store.add_document", "document.get": "store.document", "document.remove": "remove_document",
    "document.impact": "store.impact",
    "collection.save": "save_collection", "collection.remove": "store.remove_collection",
    "prompt.save": "store.save_prompt", "prompt.draft": "preview_draft", "prompt.render": "preview", "source.list": "sources",
    "research.plan": "plan", "research.run": "execute", "run.get": "receipt", "run.brief": "brief",
}
