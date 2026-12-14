"""本机提取式检索。引用保留原文及 Python 字符下标，不推断缺失内容。"""
from __future__ import annotations

import re
from collections.abc import Iterator
from functools import lru_cache

MAX_TEXT = 2_000_000
MAX_QUERY = 4_096
MAX_RESULTS = 20
_WINDOW = 400
_OVERLAP = 80
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]+")
_LATIN = re.compile(r"[a-zA-Z0-9]+")
_FILLERS = re.compile(
    r"请问|能否|帮我|告诉我|我想知道|这个|这些|那个|那些|请你|请|简要|简述|介绍一下|解释一下|总结一下|根据|相关的|关于|"
    r"为什么|为何|如何|怎么样|怎么|什么|怎样|哪[个些里种]|多少|是否|有没有|可以|以及|"
    r"[的了吗呢吧啊和与是]"
)
_STOP = frozenset(
    "a an the of to is are am be was were being been and or for from in at by it its this "
    "that these those on as with what when where why which whose who how can could should "
    "would do does did has have had will shall may please tell about give me i we my our "
    "your you explain describe summarize".split()
)


def _terms(query: str) -> tuple[set[str], set[str], set[str]]:
    """返回英文词、中文单字或二元组、完整中文短语。问句成分仅在问题中剔除。"""
    words = set(_LATIN.findall(query.lower())) - _STOP
    pairs: set[str] = set()
    phrases: set[str] = set()
    for part in _HAN.findall(_FILLERS.sub(" ", query)):
        if len(part) == 1:
            pairs.add(part)
        else:
            pairs.update(part[i : i + 2] for i in range(len(part) - 1))
        if 2 < len(part) <= _WINDOW:
            phrases.add(part)
    return words, pairs, phrases


def _spans(text: str, minimum: int) -> Iterator[tuple[int, str]]:
    # 不把超长行截断。窗口重叠可覆盖跨边界的关键词。
    lines = re.compile(r"[^\r\n]{%d,}" % minimum)
    for line in lines.finditer(text):
        start = line.start()
        while True:
            end = min(start + _WINDOW, line.end())
            raw = text[start:end]
            quote = raw.strip()
            if quote:
                yield start + len(raw) - len(raw.lstrip()), quote
            if end == line.end():
                break
            start = end - _OVERLAP


def search(text: str, query: str, limit: int = 5) -> list[dict]:
    """按词项覆盖率排序，完整短语与较短段落优先。分数仅用于排名。

    上限为 200 万字符原文、4096 字符问题、20 个结果。行号从 1 起，
    start/end 为原文中从 0 起的左闭右开区间，支持 CR、LF 和 CRLF。
    """
    if not isinstance(text, str) or not isinstance(query, str):
        raise TypeError("原文和问题都必须是字符串")
    if len(text) > MAX_TEXT or len(query) > MAX_QUERY:
        raise ValueError(f"原文不得超过 {MAX_TEXT} 字符，问题不得超过 {MAX_QUERY} 字符")
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise ValueError(f"结果数必须是 1 至 {MAX_RESULTS} 的整数")
    words, pairs, phrases = _terms(query)
    count = len(words) + len(pairs)
    if not count or not text:
        return []

    # 长文问短句时先快速排除完全不含关键词的文档，避免逐行遍历大量短行。
    if len(text) >= 64_000 and count <= 8 and not any(term in text for term in pairs):
        folded = text.lower() if words else ""
        if not any(word in folded for word in words):
            return []

    # 只在一次检索中缓存少量重复行的分数，避免大段日志重复分词。
    @lru_cache(maxsize=128)
    def rank(quote: str, partial_left: bool = False, partial_right: bool = False) -> float:
        hits = 0
        if words:
            tokens = _LATIN.findall(quote.lower())
            # 窗口截断的半个 ASCII 单词不能作为独立命中。
            if partial_left:
                tokens = tokens[1:]
            if partial_right:
                tokens = tokens[:-1]
            hits = len(words.intersection(tokens))
        if 0 < len(pairs) <= 64:
            hits += sum(pair in quote for pair in pairs)
        elif pairs:
            # 对特别长的问题改为单次扫描段落，避免逐词扫描全文。
            singles = pairs.intersection(quote)
            doubles = pairs.intersection(quote[i : i + 2] for i in range(len(quote) - 1))
            hits += len(singles) + len(doubles)
        if not hits:
            return 0.0
        exact = len(phrases) <= 64 and any(phrase in quote for phrase in phrases)
        return (hits + 0.5 * exact + 1 / (len(quote) + 2)) / (count + 1)

    # 仅保留前 limit 条，防止常见词在超长文档中引起无界结果分配。
    winners: list[tuple[float, int, str]] = []
    minimum = min(map(len, words | pairs))
    for start, quote in _spans(text, minimum):
        end = start + len(quote)
        score = rank(
            quote,
            bool(words and start and _LATIN.fullmatch(text, start - 1, start + 1)),
            bool(words and end < len(text) and _LATIN.fullmatch(text, end - 1, end + 1)),
        )
        if not score or (len(winners) == limit and score <= winners[-1][0]):
            continue
        if any(q == quote for _, _, q in winners):
            continue
        prev = next((row for row in winners if start < row[1] + len(row[2])), None)
        # 只有重叠区自身命中时才去重，两侧各自命中则保留两条出处。
        if prev and rank(text[start : prev[1] + len(prev[2])]):
            if score <= prev[0]:
                continue
            winners.remove(prev)
        winners.append((score, start, quote))
        winners.sort(key=lambda row: (-row[0], row[1]))
        del winners[limit:]

    def line_number(start: int) -> int:
        return (
            1 + text.count("\n", 0, start) + text.count("\r", 0, start)
            - text.count("\r\n", 0, start)
        )

    return [
        {
            "quote": quote,
            "start": start,
            "end": start + len(quote),
            "line": line_number(start),
            "score": round(score, 8),
        }
        for score, start, quote in winners
    ]
