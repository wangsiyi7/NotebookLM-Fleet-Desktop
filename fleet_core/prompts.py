"""单一变量的纯文本模板。不解释模板代码，不递归展开用户输入。"""
from .contracts import Problem, digest, string

DEFAULTS = (
    ("直接提问", "{{topic}}"),
    ("核对证据", "请只根据所选来源回答以下问题。逐条列出证据和出处，标明相互矛盾之处和资料不足之处。\n\n{{topic}}"),
    ("整理简报", "围绕「{{topic}}」整理一份简报。先列要点，再列原始依据、未知项与可核验的下一步。"),
)


def validate_template(template: str) -> str:
    body = string(template, "模板", 4000)
    remaining = body.replace("{{topic}}", "")
    if body.count("{{topic}}") != 1 or "{{" in remaining or "}}" in remaining:
        raise Problem("variable", "正文必须且只能包含一个 {{topic}} 变量")
    return body


def render(row: dict, topic: str) -> dict:
    topic = string(topic, "问题", 4096)
    text = validate_template(row["template"]).replace("{{topic}}", topic)
    if len(text) > 4096:
        raise Problem("too_long", "展开后的提问超过 4096 个字符，请缩短问题或模板")
    return {"name": row["name"], "version": row["version"], "template_hash": row["template_hash"],
            "text": text, "prompt_hash": digest(text)}
