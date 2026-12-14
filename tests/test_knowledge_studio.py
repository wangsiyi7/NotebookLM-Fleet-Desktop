"""验证本机实际安装的 SDK 与适配器组合，无网络、无用户数据。"""
import inspect
import json

import notebooklm

from app.core import knowledge_studio as studio


def _index():
    items = studio.manifest()["items"]
    return {item["key"]: item for item in items}


def test_installed_studio_manifest(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("探测能力时不得访问账号或读取程序源码")

    monkeypatch.setattr(notebooklm.NotebookLMClient, "from_storage", forbidden)
    monkeypatch.setattr(inspect, "getsource", forbidden)
    result = studio.manifest()
    assert result["sdk"] == notebooklm.__version__
    assert json.loads(json.dumps(result)) == result
    items = _index()
    assert len(items) == len(result["items"]) == 13
    assert items.keys() == studio.studio_rules.STUDIO_TASKS | {"site", "comic"}
    for key, item in items.items():
        assert set(item) == {"key", "title", "create", "read", "download", "reason"}
        assert item["title"] and item["reason"]
        if key in {"comic", "site"}:
            assert item["create"] == "native"
            assert item["read"] is item["download"] is False
        else:
            assert item["read"] is item["download"] is True
            if key == "data_table":
                assert item["create"] == "unavailable"
                assert "停用" in item["reason"]
            else:
                assert item["create"] == "adapter"


def test_missing_sdk_or_packaged_metadata(monkeypatch):
    monkeypatch.setattr(notebooklm, "__version__", "0.0.0.dev0")
    monkeypatch.setattr(studio, "WebArtifactsAPI", None)
    assert studio.manifest()["sdk"] == "未知"
    for key, item in _index().items():
        assert item["create"] == ("native" if key in {"site", "comic"} else "unavailable")
        assert item["read"] is item["download"] is False


def test_distinct_creation_readback_and_download_failures(monkeypatch):
    async def incompatible(self, notebook_id):
        raise AssertionError("禁止调用实际的生成和下载方法")

    monkeypatch.setattr(studio.WebArtifactsAPI, "generate_slide_deck", incompatible)
    monkeypatch.setattr(studio.WebArtifactsAPI, "download_video", None)
    monkeypatch.delitem(studio.adapter.STUDIO_KIND_META, "report")
    monkeypatch.delitem(studio.adapter.DOWNLOADABLE_STUDIO_KINDS, "data_table")
    items = _index()
    assert items["slide_deck"]["create"] == "unavailable"
    assert items["slide_deck"]["read"] and items["slide_deck"]["download"]
    for key in ("cinematic_video", "video"):
        assert not items[key]["download"]
        assert items[key]["read"] and items[key]["create"] == "adapter"
    for key in ("study_guide", "report"):
        assert not items[key]["read"]
        assert items[key]["download"]
    assert not items["data_table"]["download"]
    assert items["data_table"]["read"]


def test_new_and_removed_tasks_fail_closed(monkeypatch):
    tasks = (studio.studio_rules.STUDIO_TASKS - {"quiz"}) | {"new_task"}
    monkeypatch.setattr(studio.studio_rules, "STUDIO_TASKS", tasks)
    monkeypatch.delitem(studio.adapter._STUDIO_EXT_MAP, "audio")
    items = _index()
    assert items["quiz"]["create"] == items["audio"]["create"] == "unavailable"
    assert items["new_task"]["create"] == "unavailable"
    assert not items["new_task"]["read"] and not items["new_task"]["download"]
