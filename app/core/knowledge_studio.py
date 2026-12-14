"""探测本机 Web 适配器可调用的 Studio 操作。全程不创建客户端或访问账号。"""
from __future__ import annotations

from inspect import iscoroutinefunction, signature

import notebooklm

from ..adapters import nlm_py_adapter as adapter
from . import studio_rules

try:
    # Fleet 使用 WebBackendConfig。抽象 ArtifactsAPI 也声明了未实现的方法。
    from notebooklm._web.artifacts import WebArtifactsAPI
except ImportError:  # SDK 改动包结构时关闭自动执行，避免误用其他后端。
    WebArtifactsAPI = None

# 与 adapter.generate_and_download 的调用约定逐项对应。不能由 SDK 名称自动开通动作。
_NORMAL = ("language", "instructions", "later")
_CALLS = {
    "audio": ("音频概览", _NORMAL),
    "video": ("视频概览", _NORMAL),
    "cinematic_video": ("电影级视频", ("language", "instructions")),
    "infographic": ("信息图", _NORMAL),
    "slide_deck": ("幻灯片", _NORMAL),
    "report": ("简报", ("report_format", "language", "extra_instructions", "later")),
    "study_guide": ("学习指南", ("language", "extra_instructions", "later")),
    "data_table": ("数据表", ("language", "instructions")),
    "flashcards": ("学习闪卡", ("instructions", "later")),
    "quiz": ("测验", ("instructions", "later")),
    "mind_map": ("思维导图", ("language", "instructions")),
}
# 电影级视频和学习指南的云端产物分别归在视频与报告中。
_RESULT_KIND = {"cinematic_video": "video", "study_guide": "report"}
_NATIVE = {"comic": "漫画", "site": "交互站"}


def _supports(owner: object, method: str, nargs: int, *options: str) -> bool:
    """只绑定调用签名。类方法的 nargs 包含 self，兼容无源码的冻结程序。"""
    fn = getattr(owner, method, None)
    if not iscoroutinefunction(fn) or getattr(fn, "__isabstractmethod__", False):
        return False
    try:
        signature(fn).bind(*([None] * nargs), **dict.fromkeys(options))
    except (TypeError, ValueError):
        return False
    return True


def _creation(key: str, can_submit: bool) -> tuple[str, str]:
    if key == "data_table":
        # notebooklm-py v0.8.7 发行说明记录服务端已停用新建，旧 SDK 仍可能有同名方法。
        # https://github.com/teng-lin/notebooklm-py/releases/tag/v0.8.7
        return "unavailable", "上游已停用新建数据表。已有表的回查和下载单独检测。"
    if key not in studio_rules.STUDIO_TASKS or key not in _CALLS:
        return "unavailable", "当前调度规则与提交方式尚未对齐。"
    if not can_submit or key not in getattr(adapter, "_STUDIO_EXT_MAP", {}):
        return "unavailable", "本机适配器缺少相应的提交入口。"
    if not _supports(WebArtifactsAPI, f"generate_{key}", 2, "source_ids", *_CALLS[key][1]):
        return "unavailable", "当前 SDK 的生成方法缺失或参数不兼容。"
    if key == "cinematic_video":
        return "adapter", "需要 Ultra 账号，按视频回查。云端资格待核验。"
    if key == "study_guide":
        return "adapter", "按报告回查。云端资格待核验。"
    return "adapter", "本机支持提交，仍需核验云端权限与额度。"


def _downloadable(kind: str) -> bool:
    spec = adapter.DOWNLOADABLE_STUDIO_KINDS.get(kind)
    if not spec:
        return False
    options = ("output_format",) if kind in {"slide_deck", "quiz", "flashcards"} else ()
    return _supports(WebArtifactsAPI, spec[0], 3, "artifact_id", *options)


def manifest() -> dict:
    """分别报告提交、列表识别、按产物编号下载三种能力。均不表示云端成功。"""
    sdk = getattr(notebooklm, "__version__", None)
    if not sdk or sdk == "0.0.0.dev0":
        sdk = "未知"
    can_submit = _supports(
        adapter, "generate_and_download", 4, "source_ids", "submit_only", "language", "instructions"
    )
    can_list = _supports(adapter, "list_cloud_artifacts", 2) and _supports(WebArtifactsAPI, "list", 2)
    can_download = _supports(adapter, "download_remote_artifact", 5, "title")
    kinds = {item.value for item in getattr(notebooklm, "ArtifactType", ())}
    extra = sorted(studio_rules.STUDIO_TASKS - _CALLS.keys() - _NATIVE.keys())
    items = []
    for key in [*_CALLS, *extra]:
        title = _CALLS.get(key, ("未适配的 Studio 类型", ()))[0]
        kind = _RESULT_KIND.get(key, key)
        create, reason = _creation(key, can_submit)
        items.append({
            "key": key,
            "title": title,
            "create": create,
            "read": can_list and kind in kinds and kind in adapter.STUDIO_KIND_META,
            "download": can_download and _downloadable(kind),
            "reason": reason,
        })
    # 通用 file 或 unknown 不能证明客户端可以识别特定的漫画和交互站。
    for key, title in _NATIVE.items():
        items.append({
            "key": key,
            "title": title,
            "create": "native",
            "read": False,
            "download": False,
            "reason": "请在原生 Studio 确认此账号是否开放该功能。",
        })
    return {"sdk": sdk, "items": items}

def creation_error(actions) -> str:
    """阻止停用操作进入任何新队列。已有的产物仍可按 ID 恢复和下载。"""
    pending = set(actions) & studio_rules.STUDIO_TASKS
    if not pending:
        return ""
    for item in manifest()["items"]:
        if item["key"] in pending and item["create"] != "adapter":
            return item["reason"]
    return ""


def require_creation(actions) -> None:
    from fastapi import HTTPException
    reason = creation_error(actions)
    if reason:
        raise HTTPException(409, reason)
