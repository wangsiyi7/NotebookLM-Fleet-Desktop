"""只使用临时目录、隔离客户端与真实 SDK 返回类型，禁止触发登录和云端问答。"""
from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fleet_core.contracts import Problem
from notebooklm.types import AskResult, ChatReference, DriveSourceStatus, Source, SourceStatus

from app.adapters import knowledge_chat as chat

pytestmark = pytest.mark.asyncio
CONTEXT = ("profile-a", "book-a", "a@example.org")
SECRET = "上游错误预览不应进入日志"
URL = "https://private.example.org/t"


def answer(**changes):
    result = dict(answer="回答 [3]", conversation_id="conv-1", turn_number=2, is_follow_up=True,
                  references=[ChatReference(source_id="doc-1", citation_number=3, cited_text="文🙂",
                                            start_char=8, end_char=11, chunk_id="internal")],
                  raw_response=SECRET)
    return AskResult(**(result | changes))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NOTEBOOKLM_HOME", str(tmp_path / "notebooklm"))
    monkeypatch.delenv("NOTEBOOKLM_AUTH_JSON", raising=False)
    monkeypatch.setattr(chat.sdk, "configure_network", lambda: None)
    monkeypatch.setattr(chat.sdk, "_profile_locks", {})

    class Isolated:
        async def __aenter__(self):
            assert chat.sdk._get_lock(CONTEXT[0]).locked()
            return self

        async def __aexit__(self, *_args):
            assert chat.sdk._get_lock(CONTEXT[0]).locked()
            if self.fail_close:
                raise TimeoutError(SECRET)

    obj = Isolated()
    obj.fail_close = False
    obj.sources = SimpleNamespace(list=AsyncMock(return_value=[
        Source(id="doc-1", title="材料", url=URL, download_url=URL),
        Source(id="doc-2", title=URL, drive_status=DriveSourceStatus.ACTIVE),
    ]))
    obj.get_account_email = AsyncMock(return_value=" A@Example.org ")
    obj.chat = SimpleNamespace(get_conversation_id=AsyncMock(return_value="conv-1"),
                               ask=AsyncMock(return_value=answer()))
    obj.factory = Mock(return_value=obj)
    monkeypatch.setattr(chat.sdk.NotebookLMClient, "from_storage", obj.factory)
    return obj


async def test_sources_ready_only(client):
    client.sources.list.return_value += [
        Source(id="processing", status=SourceStatus.PROCESSING),
        Source(id="lost", drive_status=DriveSourceStatus.INACCESSIBLE),
        Source(id="unknown", drive_status=DriveSourceStatus.UNKNOWN),
    ]
    assert await chat.sources(*CONTEXT) == [
        {"id": "doc-1", "title": "材料"}, {"id": "doc-2", "title": "〔链接已隐藏〕"}
    ]
    client.sources.list.assert_awaited_once_with("book-a", strict=True)
    client.get_account_email.assert_awaited_once_with(live_fallback=True)
    client.chat.ask.assert_not_awaited()


async def test_ask_all_freezes_ids_and_returns_whitelist(client):
    result = await chat.ask(*CONTEXT, "问题", None, None)
    assert result == {
        "answer": "回答 [3]", "conversation_id": "conv-1", "turn": 2,
        "used_sources": ["doc-1", "doc-2"], "references": [
            {"number": 3, "source_id": "doc-1", "title": "材料", "quote": "文🙂",
             "start": 8, "end": 11, "unit": "utf16"}
        ],
    }
    assert SECRET not in json.dumps(result, ensure_ascii=False)
    client.chat.ask.assert_awaited_once_with("book-a", "问题", source_ids=["doc-1", "doc-2"],
                                            conversation_id=None)
    client.factory.assert_called_once_with(profile="profile-a", config=chat._CONFIG)
    assert chat._CONFIG.retry.rate_limit_max_retries == chat._CONFIG.retry.server_error_max_retries == 0


async def test_follow_keeps_only_previous_sources(client):
    client.chat.ask.return_value = answer(references=[ChatReference(source_id="doc-1")])
    result = await chat.ask(*CONTEXT, "追问", ("doc-1",), "conv-1")
    client.chat.get_conversation_id.assert_awaited_once_with("book-a")
    client.chat.ask.assert_awaited_once_with("book-a", "追问", source_ids=["doc-1"], conversation_id="conv-1")
    assert result["used_sources"] == ["doc-1"]
    assert result["references"][0]["quote"] is None
    assert result["references"][0]["number"] == 1


@pytest.mark.parametrize("identity", [None, "", "other@example.org"])
async def test_wrong_identity_stops_before_listing(client, identity):
    client.get_account_email.return_value = identity
    with pytest.raises(Problem) as err:
        await chat.sources(*CONTEXT)
    assert (err.value.code, err.value.status) == ("identity", 403)
    client.sources.list.assert_not_awaited()


async def test_identity_changed_during_listing(client):
    client.get_account_email.side_effect = ["a@example.org", "other@example.org"]
    with pytest.raises(Problem) as err:
        await chat.ask(*CONTEXT, "问题", None, None)
    assert err.value.code == "identity"
    client.chat.ask.assert_not_awaited()


@pytest.mark.parametrize("ids,conversation", [
    ((), None), (("doc-1", "doc-1"), None), (("bad/id",), None),
    (None, "conv-1"), (("doc-1",), ""), (("doc-1",), URL),
])
async def test_invalid_input_never_opens_client(client, ids, conversation):
    with pytest.raises(Problem):
        await chat.ask(*CONTEXT, "问题", ids, conversation)
    client.factory.assert_not_called()


async def test_missing_or_ambiguous_identity_never_opens_client(client, monkeypatch):
    with pytest.raises(Problem):
        await chat.sources("../profile-b", *CONTEXT[1:])
    monkeypatch.setenv("NOTEBOOKLM_AUTH_JSON", "{}")
    with pytest.raises(Problem):
        await chat.sources(*CONTEXT)
    monkeypatch.delenv("NOTEBOOKLM_AUTH_JSON")
    monkeypatch.delenv("NOTEBOOKLM_HOME")
    with pytest.raises(Problem):
        await chat.sources(*CONTEXT)
    client.factory.assert_not_called()


@pytest.mark.parametrize("ids", [None, ("lost",), ("unknown",), ("doc-1", "lost")])
async def test_unavailable_source_never_expands(client, ids):
    client.sources.list.return_value.append(Source(id="lost", drive_status=DriveSourceStatus.DELETED))
    with pytest.raises(Problem) as err:
        await chat.ask(*CONTEXT, "问题", ids, None)
    assert err.value.code == "source"
    client.chat.ask.assert_not_awaited()


async def test_source_set_or_conversation_lost(client):
    client.sources.list.return_value.clear()
    with pytest.raises(Problem) as err:
        await chat.ask(*CONTEXT, "问题", None, None)
    assert err.value.code == "source"
    client.sources.list.return_value.append(Source(id="doc-1"))
    client.chat.get_conversation_id.return_value = "other"
    with pytest.raises(Problem) as err:
        await chat.ask(*CONTEXT, "问题", ("doc-1",), "conv-1")
    assert err.value.code == "follow"
    client.chat.ask.assert_not_awaited()


@pytest.mark.parametrize("mode", ["wrong_scope", "answer_missing", "wrong_conversation", "close_error"])
async def test_no_redispatch_on_unusable_receipt(client, mode):
    if mode == "wrong_scope":
        client.chat.ask.return_value = answer(references=[ChatReference(source_id="doc-2")])
    if mode == "answer_missing":
        client.chat.ask.return_value = answer(answer="")
    if mode == "wrong_conversation":
        client.chat.ask.return_value = answer(conversation_id="changed")
    client.fail_close = mode == "close_error"
    with pytest.raises(Problem) as err:
        await chat.ask(*CONTEXT, "问题", ("doc-1",), "conv-1")
    assert (err.value.code, err.value.status) == ("uncertain", 502)
    assert SECRET not in str(err.value)
    client.chat.ask.assert_awaited_once()


async def test_timeout_is_uncertain_and_sdk_log_filter_scoped(client, caplog):
    logger = logging.getLogger("notebooklm._chat.api")
    outside = asyncio.Event()

    async def unrelated():
        await outside.wait()
        logger.error("不相关请求应保留此日志")

    async def fail(*args, **kwargs):
        outside.set()
        await asyncio.sleep(0)
        logger.error("Answer preview: %s", SECRET)
        raise TimeoutError(SECRET)

    client.chat.ask.side_effect = fail
    previous_filters = list(logger.filters)
    sibling = asyncio.create_task(unrelated())
    with pytest.raises(Problem) as err:
        await chat.ask(*CONTEXT, "问题", ("doc-1",), None)
    await sibling
    assert (err.value.code, err.value.status) == ("uncertain", 502)
    assert SECRET not in str(err.value) + caplog.text
    assert "不相关请求应保留此日志" in caplog.text
    assert logger.filters == previous_filters
    client.chat.ask.assert_awaited_once()


async def test_preflight_error_safe_and_not_submitted(client):
    client.sources.list.side_effect = TimeoutError(SECRET)
    with pytest.raises(Problem) as err:
        await chat.ask(*CONTEXT, "问题", None, None)
    assert err.value.code == "unavailable"
    assert SECRET not in str(err.value)
    client.chat.ask.assert_not_awaited()
