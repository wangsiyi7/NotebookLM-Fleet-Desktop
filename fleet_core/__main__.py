"""python -m fleet_core 入口。默认只读写明确指定的工作区。"""
import argparse
import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

from . import __version__
from .contracts import Problem, canonical
from .engine import Workspace


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Fleet Core · 跨本证据工作区")
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument("--data-dir", type=Path, default=Path(os.getenv("FLEET_CORE_DATA", "data")))
    commands = root.add_subparsers(dest="action", required=True)
    for name in ("summary", "state", "capabilities"):
        commands.add_parser(name)
    add = commands.add_parser("add", help="导入自己有权使用的 UTF-8 文本")
    add.add_argument("file", type=Path)
    add.add_argument("--title")
    find = commands.add_parser("search", help="检索指定本地文档，逐条返回原文")
    find.add_argument("topic")
    find.add_argument("entries", nargs="+")
    find.add_argument("--request-id")
    key = commands.add_parser("key", help="模拟受限物理按键，只返回四项计数")
    key.add_argument("--event-id")
    for name in ("receipt", "brief"):
        commands.add_parser(name).add_argument("request_id")
    commands.add_parser("command", help="从标准输入读取单个 JSON 操作")
    commands.add_parser("mcp", help="通过标准输入输出提供受限的本地 MCP 工具")
    web = commands.add_parser("serve", help="启动仅限本机的独立网页工作区")
    web.add_argument("--port", type=int, default=8788)
    web.add_argument("--open", action="store_true", help="启动就绪后打开本机浏览器")
    return root


async def invoke(args, workspace):
    if args.action == "key":
        return await workspace.key({"v": 1, "preset": "library.summary",
                                    "event_id": args.event_id if args.event_id is not None else uuid.uuid4().hex})
    if args.action == "command":
        obj = json.loads(sys.stdin.buffer.read(9_000_001).decode("utf-8"))
        if not isinstance(obj, dict) or set(obj) != {"operation", "args"}:
            raise Problem("arguments", "需要 operation 和 args 字段")
        return await workspace.command(obj["operation"], obj["args"])
    if args.action == "add":
        if not args.file.is_file() or args.file.stat().st_size > 8_000_000:
            raise Problem("file", "需要不超过 8 MB 的 UTF-8 文本文件")
        return workspace.store.add_document(args.title or args.file.name, args.file.read_bytes().decode("utf-8-sig"))
    if args.action == "search":
        return await workspace.execute(args.request_id or uuid.uuid4().hex,
                                       [{"entry": e, "source_ids": None} for e in args.entries], args.topic)
    if args.action in ("receipt", "brief"):
        return await getattr(workspace, args.action)(args.request_id)
    return await getattr(workspace, args.action)()


def main() -> int:
    args = parser().parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        workspace = Workspace(args.data_dir)
        if args.action == "serve":
            from .webhost import serve
            if not 0 <= args.port <= 65535:
                raise Problem("port", "无效的本机端口")
            try:
                serve(workspace, port=args.port, open_browser=args.open)
            except KeyboardInterrupt:
                pass
            except OSError as exc:
                raise Problem("listen", "无法启动本机服务，请检查端口或用 --port 0 自动分配") from exc
            return 0
        if args.action == "mcp":
            from .agent import serve
            serve(workspace)
            return 0
        print(canonical(asyncio.run(invoke(args, workspace))))
        return 0
    except Problem as exc:
        print(canonical({"error": exc.code, "message": str(exc)}), file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError):
        print(canonical({"error": "invalid_input", "message": "检查工作区、UTF-8 输入与操作参数"}), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
