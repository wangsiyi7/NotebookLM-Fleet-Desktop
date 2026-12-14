"""从指定的本地 Git 提交同步 Fleet Core，或只校验桌面端已签入的快照。

锁文件用于核对内容与来源记录，不能替代对发布者及提交的审核。
更新前须自行审查目标提交。本工具不拉取、不执行上游代码，也不读取工作区改动。
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tomllib
import uuid

ROOT = Path(__file__).absolute().parents[1]
URL = "https://github.com/wangsiyi7/NotebookLM-Fleet-Core"
LOCK = "fleet-core.lock.json"
LICENSE = "third_party/Fleet-Core.LICENSE"
REQUIRED = {LICENSE, "fleet_core/__init__.py", "fleet_core/engine.py",
            "fleet_core/contracts.py", "fleet_core/agent.py", "fleet_core/device.py"}
REV = re.compile(r"[0-9a-f]{40}")
MODULE = re.compile(r"fleet_core/[a-z_][a-z0-9_]*\.py")
WEB = re.compile(r"fleet_core/web/[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.(?:html|css|js)")
RESERVED = re.compile(r"(?i:con|aux|prn|nul|com[0-9]|lpt[0-9])")
MAX_BYTES = 16 * 1024 * 1024


def require(condition, message: str) -> None:
    if not condition:
        raise ValueError(message)


def safe(path: Path, *, write=False) -> Path:
    path = path.absolute()
    require(".." not in path.parts, "禁止路径回退")
    if write and os.name == "nt":
        require(path.drive.lower() == "d:" and ":" not in str(path)[2:], "只允许向 D 盘写入")
    for p in (*reversed(path.parents), path):
        try:
            st = p.lstat()
        except FileNotFoundError:
            continue
        require(not stat.S_ISLNK(st.st_mode) and
                not (getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                f"拒绝链接或重解析点 {p}")
        require(stat.S_ISDIR(st.st_mode) or (p == path and stat.S_ISREG(st.st_mode)), f"非法路径 {p}")
    return path


def allowed(name: str) -> None:
    require(name == LICENSE or MODULE.fullmatch(name) or WEB.fullmatch(name),
            f"文件不在核心允许清单中 {name!r}")
    require(not RESERVED.fullmatch(name.rsplit("/", 1)[-1].split(".")[0]), "非法设备文件名")


def encode(obj: dict) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


def manifest(files: dict[str, bytes], commit: str) -> dict:
    require(isinstance(commit, str) and REV.fullmatch(commit), "需要完整 40 位小写提交编号")
    require(REQUIRED.issubset(files) and files[LICENSE].startswith(b"MIT License"), "源码或许可不完整")
    require(len({name.casefold() for name in files}) == len(files), "存在文件名大小写冲突")
    for name in files:
        allowed(name)
    attrs = {}
    for node in ast.parse(files["fleet_core/__init__.py"].decode()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in {"__version__", "PROTOCOL"}:
                attrs[node.targets[0].id] = ast.literal_eval(node.value)
    version, protocol = attrs.get("__version__"), attrs.get("PROTOCOL")
    require(isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version), "无效的核心版本")
    require(type(protocol) is int and protocol == 1, "请先审核并适配新的核心协议")
    info = {
        "source": URL, "commit": commit, "version": version, "protocol": protocol,
        "sha256": {name: hashlib.sha256(blob).hexdigest() for name, blob in files.items()},
    }
    info["snapshot_sha256"] = hashlib.sha256(encode(info)).hexdigest()
    return info


def snapshot(source: Path, commit: str) -> dict[str, bytes]:
    """仅从本地对象库读取普通文件，不应用 checkout 过滤器或本地换行转换。"""
    require(REV.fullmatch(commit), "需要完整 40 位小写提交编号")
    source = safe(source)
    require(safe(source / ".git").exists(), "请指定本地 Git 工作区根目录")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0", GIT_ALLOW_PROTOCOL="")

    def git(*args, data=b""):
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", str(source), *args],
            input=data, capture_output=True, check=True, env=env, timeout=60,
        ).stdout

    require(git("cat-file", "-t", commit).strip() == b"commit", "需要提交对象，禁止标签和其他对象")
    listing = git("ls-tree", "--full-tree", "-rlz", commit, "--", "LICENSE", "pyproject.toml", "fleet_core")
    entries, total = [], 0
    for record in listing.rstrip(b"\0").split(b"\0"):
        header, raw = record.split(b"\t", 1)
        mode, kind, oid, size = header.split()
        require(mode in (b"100644", b"100755") and kind == b"blob", "禁止链接、子模块或特殊文件")
        name = raw.decode("utf-8")
        if name != "pyproject.toml":
            if name == "LICENSE":
                name = LICENSE
            allowed(name)
        total += int(size)
        require(total <= MAX_BYTES, "核心快照超过 16 MiB，请检查资源")
        entries.append((name, oid, int(size)))
    contents = io.BytesIO(git("cat-file", "--batch", data=b"".join(oid + b"\n" for _, oid, _ in entries)))
    files = {}
    for name, oid, size in entries:
        require(contents.readline().split() == [oid, b"blob", str(size).encode()], "Git 对象信息异常")
        blob = contents.read(size)
        require(len(blob) == size and contents.read(1) == b"\n" and name not in files, "Git 内容异常")
        files[name] = blob
    project = tomllib.loads(files.pop("pyproject.toml", b"").decode()).get("project", {})
    info = manifest(files, commit)
    require(project.get("name") == "notebooklm-fleet-core" and project.get("version") == info["version"]
            and project.get("urls", {}).get("Repository") == URL, "核心项目名称、源地址或版本不匹配")
    return files


def existing(root: Path) -> dict[str, bytes]:
    files = {}
    folder = safe(root / "fleet_core")
    if folder.exists():
        for path in folder.iterdir():
            safe(path)
            if path.name == "__pycache__" and path.is_dir():
                for cached in path.iterdir():
                    require(safe(cached).is_file() and cached.suffix == ".pyc", "非法字节码缓存目录")
                continue
            children = path.iterdir() if path.name == "web" and path.is_dir() else [path]
            for item in children:
                name = item.relative_to(root).as_posix()
                allowed(name)
                files[name] = safe(item).read_bytes()
    if safe(root / LICENSE).is_file():
        files[LICENSE] = (root / LICENSE).read_bytes()
    return files


def validate(files: dict[str, bytes], body: bytes) -> dict:
    lock = json.loads(body)
    require(type(lock) is dict, "核心锁必须为 JSON 对象")
    info = manifest(files, lock.get("commit"))
    require(body == encode(info), "核心文件或锁已变更，请先保留本机修改并恢复可信快照")
    return info


def check(root: Path = ROOT) -> dict:
    """离线校验，不需要 Git、网络或核心工作区。只根据实际文件构造清单。"""
    return validate(existing(root), safe(root / LOCK).read_bytes())


def bundle(root: Path = ROOT) -> tuple[list[str], list[str]]:
    """打包与成品回读共用经过校验的资源、模块清单。"""
    resources, modules = [LOCK], []
    for name in check(root)["sha256"]:
        if MODULE.fullmatch(name):
            modules.append(name[:-3].replace("/", ".").removesuffix(".__init__"))
        else:
            resources.append(name)
    return sorted(resources), sorted(modules)


def replace(path: Path, before: bytes | None, after: bytes | None) -> None:
    path = safe(path, write=True)
    safe(path.parent, write=True).mkdir(parents=True, exist_ok=True)
    require((path.read_bytes() if path.exists() else None) == before,
            f"文件已被其他进程更改，拒绝覆盖 {path.name}")
    if after is None:
        safe(path, write=True).unlink()
        return
    temp = safe(path.with_name(".core-" + uuid.uuid4().hex + ".tmp"), write=True)
    stream = temp.open("xb")
    try:
        with stream:
            stream.write(after)
        temp.replace(safe(path, write=True))
    finally:
        safe(temp, write=True).unlink(missing_ok=True)


def install(root: Path, files: dict[str, bytes], commit: str) -> dict:
    root = safe(root, write=True)
    desired = {**files, LOCK: encode(manifest(files, commit))}
    current = existing(root)
    if safe(root / LOCK).exists():
        body = (root / LOCK).read_bytes()
        validate(current, body)
        current[LOCK] = body
    else:
        require(not current, "已有未锁定的核心文件，拒绝覆盖")
    applied = []
    try:
        for name in [*sorted((current.keys() | desired.keys()) - {LOCK}), LOCK]:
            if current.get(name) != desired.get(name):
                replace(root / name, current.get(name), desired.get(name))
                applied.append(name)
        return check(root)
    except BaseException:
        for name in reversed(applied):
            replace(root / name, desired.get(name), current.get(name))
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="仅核查本地快照")
    parser.add_argument("--source", type=Path, help="已审核的本地 Fleet Core 工作区")
    parser.add_argument("--rev", help="40 位完整提交编号")
    args = parser.parse_args()
    try:
        if args.check and args.source is None and args.rev is None:
            info = check()
        elif not args.check and args.source is not None and args.rev:
            info = install(ROOT, snapshot(args.source, args.rev), args.rev)
        else:
            parser.error("请选择 --check 或同时指定 --source 和 --rev")
    except (OSError, ValueError, SyntaxError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"核心校验或更新失败 {exc}\n")
    print(f"Fleet Core {info['version']} · 协议 {info['protocol']} · {info['commit']} · "
          f"{len(info['sha256'])} 个文件 · SHA-256 {info['snapshot_sha256']}")


if __name__ == "__main__":
    main()
