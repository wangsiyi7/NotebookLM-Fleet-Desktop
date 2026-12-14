"""Google Colab Ultra (1000 Credits) Zero-VPN Cloud-to-Cloud Notebook Generator & Ledger.

Generates self-contained nbformat 4.5 `.ipynb` notebooks that stream files directly between
Baidu Netdisk (SVIP10 multi-range / 3-step sliced upload) and Google Drive inside Google's
Colab cloud runtime — consuming zero local disk space, zero home bandwidth, and zero VPN traffic.
Also tracks persisted Colab jobs in SQLite and reconciles execution receipts written back to
Google Drive (`04_Colab_Jobs/manifests/<job_id>.json` or `<target_dir>/_sync_manifest.json`).

SECURITY INVARIANT:
Never embeds plaintext cookies or tokens inside generated notebooks. Credentials are always
loaded at runtime from Colab Secrets (`google.colab.userdata.get('BAIDU_COOKIE')`) or an
interactive hidden prompt (`getpass.getpass()`).
"""

from __future__ import annotations

import asyncio
import json
import posixpath
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..db import execute, fetch_all, fetch_one, get_settings_map
from .drive_hub import resolve_safe_subpath
from .win_runtime import sanitize_windows_filename

COLAB_JOBS_SUBDIR = "04_Colab_Jobs"
COLAB_MANIFESTS_SUBDIR = "manifests"
_SAFE_JOB_ID_RE = re.compile(r"^[\w\-]{3,64}$")


def _code_cell(lines: list[str]) -> dict[str, Any]:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": [ln if ln.endswith("\n") else ln + "\n" for ln in lines],
    }


def _md_cell(lines: list[str]) -> dict[str, Any]:
    return {
        "cell_type": "markdown",
        "metadata": {},
        "source": [ln if ln.endswith("\n") else ln + "\n" for ln in lines],
    }


def ensure_colab_dirs(hub_root: str | Path) -> dict[str, Path]:
    """Ensure `<hub_root>/04_Colab_Jobs/` and `manifests/` exist on Google Drive Hub."""
    jobs_dir = Path(hub_root) / COLAB_JOBS_SUBDIR
    manifests_dir = jobs_dir / COLAB_MANIFESTS_SUBDIR
    jobs_dir.mkdir(parents=True, exist_ok=True)
    manifests_dir.mkdir(parents=True, exist_ok=True)
    return {"jobs_dir": jobs_dir, "manifests_dir": manifests_dir}


def compute_drive_relative_path(target: str | Path, library_root: str | Path) -> str:
    """Return a POSIX relative path within Google Drive (`MyDrive`) if `target` sits under `library_root`."""
    lib_str = str(library_root or "").strip()
    if not lib_str:
        return ""
    try:
        lib_res = Path(lib_str).resolve()
        tgt_res = Path(target).resolve()
        if tgt_res == lib_res:
            return ""
        if tgt_res.is_relative_to(lib_res):
            return tgt_res.relative_to(lib_res).as_posix()
    except OSError:
        return ""
    return ""


def _build_transfer_script(
    *,
    direction: str,
    source_paths: list[str],
    target_dir: str,
    preserve_tree: bool,
    skip_existing: bool,
    workers: int,
    parallel_ranges: int,
    job_id: str = "",
    title: str = "",
    daily_limit_gb: int = 700,
    exclude_patterns: list[str] | None = None,
    receipt_drive_rel_path: str = "",
    auto_disconnect: bool = True,
) -> str:
    clean_excludes = [str(p).strip() for p in (exclude_patterns or []) if str(p).strip()]
    cfg_literal = json.dumps(
        json.dumps(
            {
                "job_id": (job_id or "").strip(),
                "title": (title or "").strip(),
                "direction": direction,
                "source_paths": source_paths,
                "target_dir": target_dir,
                "preserve_tree": bool(preserve_tree),
                "skip_existing": bool(skip_existing),
                "workers": max(1, min(int(workers), 8)),
                "parallel_ranges": max(1, min(int(parallel_ranges), 8)),
                "daily_limit_gb": max(0, int(daily_limit_gb)),
                "exclude_patterns": clean_excludes,
                "receipt_drive_rel_path": (receipt_drive_rel_path or "").strip().lstrip("/\\"),
                "auto_disconnect": bool(auto_disconnect),
            },
            ensure_ascii=False,
        ),
        ensure_ascii=False,
    )
    from colab_cloud_relay.notebook_builder import get_baidu_engine_core_source

    core_engine_src = get_baidu_engine_core_source()
    return (
        "# NotebookLM-Fleet · Google Colab Ultra Cloud Relay (Zero Local Bandwidth / Zero VPN)\n"
        "# Canonical Baidu SVIP10 engine sourced from colab_cloud_relay.notebook_builder\n"
        + core_engine_src
        + f'''

CONFIG = json.loads({cfg_literal})

def write_receipt(stats: dict, drive_root: Path, dest_root: Path | None = None) -> None:
    payload = {{
        "job_id": CONFIG.get("job_id") or "",
        "title": CONFIG.get("title") or "",
        "direction": CONFIG["direction"],
        "target_dir": CONFIG["target_dir"],
        "completed": stats["completed"],
        "skipped": stats["skipped"],
        "failed": stats["failed"],
        "bytes": stats["bytes"],
        "elapsed_sec": stats["elapsed_sec"],
        "paused_for_daily_limit": bool(stats.get("paused_for_daily_limit", False)),
        "verified_count": int(stats.get("verified_count") or 0),
        "verification_passed": bool(stats.get("verification_passed", True)),
        "verification_errors": list(stats.get("verification_errors") or [])[:50],
        "auto_disconnected": bool(stats.get("auto_disconnected", False)),
        "errors": list(stats.get("errors") or [])[:200],
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }}
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    if dest_root is not None:
        dest_root.mkdir(parents=True, exist_ok=True)
        (dest_root / "_sync_manifest.json").write_text(encoded, encoding="utf-8")
    rel_receipt = (CONFIG.get("receipt_drive_rel_path") or "").strip().lstrip("/\\\\")
    if rel_receipt:
        rp = drive_root / rel_receipt
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(encoded, encoding="utf-8")


async def run_colab_sync(cookie_header: str, drive_root: Path = Path("/content/drive/MyDrive")) -> dict:
    cli = ColabBaiduClient(cookie_header)
    t0 = time.time()
    stats = {{
        "completed": 0,
        "skipped": 0,
        "failed": 0,
        "bytes": 0,
        "paused_for_daily_limit": False,
        "verified_count": 0,
        "verification_passed": True,
        "verification_errors": [],
        "auto_disconnected": False,
        "errors": [],
    }}
    verified_targets = []
    limit_gb = int(CONFIG.get("daily_limit_gb") or 0)
    limit_bytes = limit_gb * (1024 ** 3) if limit_gb > 0 else 0
    dest_root: Path | None = None
    try:
        if CONFIG["direction"] == "baidu_to_gdrive":
            sub = str(CONFIG["target_dir"]).strip().strip("/\\\\") or "百度网盘同步"
            dest_root = drive_root.joinpath(*(safe_seg(s) for s in re.split(r"[/\\\\]+", sub) if s))
            dest_root.mkdir(parents=True, exist_ok=True)
            q: asyncio.Queue = asyncio.Queue(maxsize=64)

            async def _worker() -> None:
                while True:
                    job = await q.get()
                    try:
                        if job is None:
                            return
                        item, dest = job
                        if limit_bytes > 0 and stats["bytes"] >= limit_bytes:
                            if not stats["paused_for_daily_limit"]:
                                stats["paused_for_daily_limit"] = True
                                print(f"⏸️ 已达到本轮单日写入保护阈值 ({{limit_gb}} GB)，暂停新增下载；明天重跑本脚本将自动跳过已完成文件！")
                            continue
                        sz = int(item.get("size") or 0)
                        if CONFIG["skip_existing"] and dest.exists() and (sz == 0 or dest.stat().st_size == sz):
                            stats["skipped"] += 1
                            verified_targets.append((dest, sz))
                            continue
                        nbytes = await cli.download_to_drive(item, dest, CONFIG["parallel_ranges"])
                        stats["completed"] += 1
                        stats["bytes"] += nbytes
                        verified_targets.append((dest, sz or nbytes))
                        print(f"[OK] {{dest.relative_to(drive_root)}} ({{nbytes/1048576:.2f}} MB)")
                    except Exception as exc:
                        stats["failed"] += 1
                        stats["errors"].append(f"{{job[0].get('path') if job else ''}}: {{exc}}")
                        print(f"[ERR] {{exc}}")
                    finally:
                        q.task_done()

            workers = [asyncio.create_task(_worker()) for _ in range(CONFIG["workers"])]
            for src in CONFIG["source_paths"]:
                if stats["paused_for_daily_limit"] or (limit_bytes > 0 and stats["bytes"] >= limit_bytes):
                    stats["paused_for_daily_limit"] = True
                    break
                nsrc = norm_pan(src)
                base_name = safe_seg(posixpath.basename(nsrc.rstrip("/")) or "root")
                async for item in cli.iter_files(nsrc):
                    if stats["paused_for_daily_limit"] or (limit_bytes > 0 and stats["bytes"] >= limit_bytes):
                        stats["paused_for_daily_limit"] = True
                        break
                    ipath = norm_pan(item["path"])
                    fname = item.get("server_filename") or posixpath.basename(ipath)
                    if is_excluded(fname, ipath, CONFIG.get("exclude_patterns") or []):
                        stats["skipped"] += 1
                        continue
                    if not CONFIG["preserve_tree"] or ipath == nsrc:
                        dest = dest_root / safe_seg(fname)
                    else:
                        rel = posixpath.relpath(ipath, nsrc)
                        parts = [safe_seg(s) for s in rel.split("/") if s and s not in (".", "..")]
                        dest = dest_root.joinpath(base_name, *parts) if nsrc != "/" else dest_root.joinpath(*parts)
                    await q.put((item, dest))
            for _ in workers:
                await q.put(None)
            await asyncio.gather(*workers)
        else:
            target_pan = norm_pan(CONFIG["target_dir"] or "/NotebookLM_同步")
            await cli.mkdir_pan(target_pan)
            for raw_local in CONFIG["source_paths"]:
                rel = str(raw_local).strip().lstrip("/\\\\")
                src_p = Path(raw_local) if str(raw_local).startswith("/content/") else (drive_root / rel)
                if not src_p.exists():
                    stats["failed"] += 1
                    stats["errors"].append(f"Google Drive 路径不存在: {{src_p}}")
                    continue
                files = [src_p] if src_p.is_file() else [p for p in src_p.rglob("*") if p.is_file()]
                for fp in files:
                    if is_excluded(fp.name, fp.as_posix(), CONFIG.get("exclude_patterns") or []):
                        stats["skipped"] += 1
                        continue
                    rel_part = fp.name if not CONFIG["preserve_tree"] or src_p.is_file() else f"{{src_p.name}}/{{fp.relative_to(src_p).as_posix()}}"
                    r_dest = norm_pan(posixpath.join(target_pan, rel_part))
                    await cli.mkdir_pan(posixpath.dirname(r_dest))
                    nbytes = await cli.upload_from_drive(fp, r_dest)
                    stats["completed"] += 1
                    stats["bytes"] += nbytes
                    print(f"[UP OK] {{r_dest}} ({{nbytes/1048576:.2f}} MB)")
    finally:
        await cli.client.aclose()
    if verified_targets:
        try:
            if hasattr(os, "sync"):
                os.sync()
        except Exception:
            pass
        await asyncio.sleep(2)
        ver_errs = []
        ok_cnt = 0
        for v_dest, v_sz in verified_targets:
            if not v_dest.exists() or v_dest.name.endswith((".bdpart", ".part")):
                ver_errs.append(f"校验失败: {{v_dest}}")
            elif v_sz > 0 and v_dest.stat().st_size != v_sz:
                ver_errs.append(f"大小不匹配 {{v_dest.name}}: 期望 {{v_sz}}, 实际 {{v_dest.stat().st_size}}")
            else:
                ok_cnt += 1
        stats["verified_count"] = ok_cnt
        stats["verification_errors"] = ver_errs[:50]
        stats["verification_passed"] = len(ver_errs) == 0
        if ver_errs:
            stats["failed"] += len(ver_errs)
            stats["errors"].extend(ver_errs)
    stats["elapsed_sec"] = round(time.time() - t0, 1)
    will_dc = bool(CONFIG.get("auto_disconnect", True))
    stats["auto_disconnected"] = will_dc
    write_receipt(stats, drive_root, dest_root)
    try:
        if hasattr(os, "sync"):
            os.sync()
    except Exception:
        pass
    if will_dc:
        print("🔌 [省算力自动切断] 传输与完整性校验已完成，5 秒后调用 runtime.unassign() 释放计算单元...")
        await asyncio.sleep(5)
        try:
            from google.colab import runtime
            runtime.unassign()
        except Exception as exc:
            print(f"ℹ️ 跳过自动切断 ({{exc}})")
    return stats
'''
    )


def generate_colab_notebook(
    *,
    direction: str = "baidu_to_gdrive",
    source_paths: list[str],
    target_dir: str = "百度网盘同步",
    preserve_tree: bool = True,
    skip_existing: bool = True,
    workers: int = 4,
    parallel_ranges: int = 4,
    job_id: str = "",
    title: str = "",
    daily_limit_gb: int = 700,
    exclude_patterns: list[str] | None = None,
    receipt_drive_rel_path: str = "",
    auto_disconnect: bool = True,
) -> dict[str, Any]:
    """Build a ready-to-run Google Colab (.ipynb) notebook and script with zero embedded secrets."""
    cleaned_sources = [s.strip() for s in source_paths if s and s.strip()]
    if not cleaned_sources:
        raise ValueError("请至少提供一个待同步路径。")
    if direction not in ("baidu_to_gdrive", "gdrive_to_baidu"):
        raise ValueError("direction 必须是 baidu_to_gdrive 或 gdrive_to_baidu")

    script_text = _build_transfer_script(
        direction=direction,
        source_paths=cleaned_sources,
        target_dir=target_dir,
        preserve_tree=preserve_tree,
        skip_existing=skip_existing,
        workers=workers,
        parallel_ranges=parallel_ranges,
        job_id=job_id,
        title=title,
        daily_limit_gb=daily_limit_gb,
        exclude_patterns=exclude_patterns,
        receipt_drive_rel_path=receipt_drive_rel_path,
        auto_disconnect=auto_disconnect,
    )
    dir_label = "百度网盘 SVIP10 ➔ Google 云盘" if direction == "baidu_to_gdrive" else "Google 云盘 ➔ 百度网盘"
    src_preview = "\n".join(f"- `{p}`" for p in cleaned_sources)
    header_title = f"{title.strip()} · " if title and title.strip() else ""
    job_line = f"- **任务编号**：`{job_id}`\n" if job_id else ""
    limit_line = f"- **单轮写入保护**：`{daily_limit_gb} GB`（自动跳过已存在文件，超限后次日直接续传）\n" if daily_limit_gb > 0 and direction == "baidu_to_gdrive" else ""

    cells = [
        _md_cell(
            [
                f"# NotebookLM-Fleet · {header_title}Google Colab Ultra 云端零流量迁移（{dir_label}）\n",
                "\n",
                "> **适用人群**：Google AI Ultra（含 Colab 1000 积分）+ 百度网盘 SVIP10  \n",
                "> **核心优势**：全程在 Google 云端机房直写你的 Google Drive，**0 本机硬盘占用 · 0 VPN 流量消耗 · 关掉本地电脑也能跑**\n",
                "\n",
                job_line + f"- **迁移方向**：`{direction}`\n",
                f"- **目标目录**：`{target_dir}`\n",
                limit_line + "- **待迁移清单**：\n",
                src_preview + "\n",
                "\n",
                "### 使用前 10 秒准备（安全不落盘任何密码）\n",
                "1. 在本页顶部点 **NotebookLM-Fleet → 🔑 复制百度 Cookie**；\n",
                "2. 打开 Colab 左侧边栏的 **🔑 Secrets（密钥）**，新增一项名称为 `BAIDU_COOKIE`，粘贴刚才复制的内容并开启开关（未设也可在下方运行时手动粘贴隐藏输入）；\n",
                "3. 建议（Ultra 用户）：右上角选择 **CPU + 高内存 + 后台运行**（几乎不耗 1000 积分），点击「代码执行程序 → 全部运行」即可高速搬运；完成后回本地 **Colab 云端直传** 模块会自动抓取运行回执！",
            ]
        ),
        _code_cell(
            [
                "# 第 1 步：安装高速依赖并挂载 Google 云盘（Google 机房内网直连极快）",
                "!pip install -q httpx",
                "from google.colab import drive",
                "drive.mount('/content/drive')",
                "import shutil",
                "usage = shutil.disk_usage('/content/drive/MyDrive')",
                "print(f'✅ Google Drive 已挂载，可用空间: {usage.free / (1024**3):.1f} GB')",
            ]
        ),
        _code_cell(
            [
                "# 第 2 步：安全读取百度网盘 Cookie（优先读取 Colab Secrets: BAIDU_COOKIE）",
                "import getpass",
                "BAIDU_COOKIE = ''",
                "try:",
                "    from google.colab import userdata",
                "    BAIDU_COOKIE = (userdata.get('BAIDU_COOKIE') or '').strip()",
                "except Exception:",
                "    pass",
                "if not BAIDU_COOKIE:",
                "    BAIDU_COOKIE = getpass.getpass('未检测到 Secret BAIDU_COOKIE，请在此粘贴百度 Cookie 字符串（输入不可见）: ').strip()",
                "assert 'BDUSS=' in BAIDU_COOKIE or len(BAIDU_COOKIE) > 20, 'Cookie 无效，请回到 NotebookLM-Fleet 复制完整 BAIDU_COOKIE'",
                "print('✅ 已加载百度凭据（内存中临时使用，不写入笔记本文件）')",
            ]
        ),
        _code_cell(script_text.splitlines()),
        _code_cell(
            [
                "# 第 3 步：执行高速流式迁移、写出回执清单并打印汇总",
                "summary = await run_colab_sync(BAIDU_COOKIE)",
                "print('=== 迁移完成汇总 ===', summary)",
                "print('👉 下一步：打开 https://notebooklm.google.com/ -> Add source -> Google Drive 即可直接载入本次同步的资料！')",
            ]
        ),
    ]

    notebook = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
            "colab": {"name": f"NotebookLM_Fleet_Sync_{direction}.ipynb", "provenance": []},
        },
        "cells": cells,
    }
    return {
        "notebook": notebook,
        "script_preview": script_text,
        "cell_count": len(cells),
        "direction": direction,
        "target_dir": target_dir,
        "source_count": len(cleaned_sources),
    }


def save_colab_notebook_to_hub(
    notebook: dict[str, Any], hub_root: str | Path, prefix: str = "colab_sync"
) -> Path:
    """Save generated `.ipynb` into `<hub_root>/04_Colab_Jobs/` so Google Drive syncs it immediately."""
    dirs = ensure_colab_dirs(hub_root)
    base = dirs["jobs_dir"]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_pre = sanitize_windows_filename(prefix, max_len=48) or "colab_sync"
    target = base / f"{safe_pre}_{stamp}.ipynb"
    target.write_text(json.dumps(notebook, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def resolve_colab_job_file(hub_root: str | Path, filename: str) -> Path:
    """Safely resolve a `.ipynb` filename strictly inside `<hub_root>/04_Colab_Jobs/`."""
    raw = (filename or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or not raw.endswith(".ipynb"):
        raise ValueError("非法的 Colab 笔记本文件名")
    if not re.fullmatch(r"[\w.\-\u4e00-\u9fff()（）]+", raw):
        raise ValueError("文件名包含不允许的字符")
    jobs_dir = (Path(hub_root) / COLAB_JOBS_SUBDIR).resolve()
    target = (jobs_dir / raw).resolve()
    if not target.is_relative_to(jobs_dir) or not target.is_file():
        raise FileNotFoundError(f"Colab 任务文件不存在: {raw}")
    return target


def _extract_config_from_notebook(nb: dict[str, Any]) -> dict[str, Any]:
    for cell in nb.get("cells") or []:
        if cell.get("cell_type") != "code":
            continue
        src = "".join(cell.get("source") or [])
        m = re.search(r"CONFIG\s*=\s*json\.loads\((.+)\)", src)
        if m:
            try:
                raw_inner = json.loads(m.group(1))
                parsed = json.loads(raw_inner) if isinstance(raw_inner, str) else raw_inner
                if isinstance(parsed, dict):
                    return parsed
            except Exception:  # noqa: BLE001
                return {}
    return {}


def list_colab_notebook_files(hub_root: str | Path) -> list[dict[str, Any]]:
    """List generated `.ipynb` files in `<hub_root>/04_Colab_Jobs/` newest first."""
    jobs_dir = Path(hub_root) / COLAB_JOBS_SUBDIR
    if not jobs_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for p in jobs_dir.glob("*.ipynb"):
        try:
            st = p.stat()
            cfg: dict[str, Any] = {}
            try:
                nb = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(nb, dict):
                    cfg = _extract_config_from_notebook(nb)
            except Exception:  # noqa: BLE001
                cfg = {}
            entries.append(
                {
                    "filename": p.name,
                    "path": str(p),
                    "size_bytes": int(st.st_size),
                    "modified_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "mtime": st.st_mtime,
                    "job_id": cfg.get("job_id") or "",
                    "direction": cfg.get("direction") or "",
                    "target_dir": cfg.get("target_dir") or "",
                    "download_url": f"/api/colab/files/{quote(p.name)}/download",
                }
            )
        except OSError:
            continue
    entries.sort(key=lambda x: x["mtime"], reverse=True)
    for item in entries:
        item.pop("mtime", None)
    return entries


def read_colab_receipt(
    hub_root: str | Path,
    library_root: str | Path,
    *,
    job_id: str = "",
    target_dir: str = "",
    direction: str = "baidu_to_gdrive",
) -> dict[str, Any] | None:
    """Read cloud execution receipt from `04_Colab_Jobs/manifests/<job_id>.json` or target `_sync_manifest.json`."""
    candidates: list[Path] = []
    clean_id = (job_id or "").strip()
    if clean_id and _SAFE_JOB_ID_RE.fullmatch(clean_id):
        manifests_dir = (Path(hub_root) / COLAB_JOBS_SUBDIR / COLAB_MANIFESTS_SUBDIR).resolve()
        candidate = (manifests_dir / f"{clean_id}.json").resolve()
        if candidate.is_relative_to(manifests_dir):
            candidates.append(candidate)

    if direction == "baidu_to_gdrive" and target_dir and str(library_root or "").strip():
        clean_sub = target_dir.strip().strip("/\\")
        if clean_sub:
            try:
                tgt_dir = resolve_safe_subpath(library_root, clean_sub)
                candidates.append(tgt_dir / "_sync_manifest.json")
            except ValueError:
                pass

    for c in candidates:
        try:
            if c.is_file():
                data = json.loads(c.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    # When reading target _sync_manifest.json for a tracked job_id, ensure no mismatching job_id.
                    rec_id = str(data.get("job_id") or "").strip()
                    if clean_id and rec_id and rec_id != clean_id and c.name == "_sync_manifest.json":
                        continue
                    data["manifest_path"] = str(c)
                    data["manifest_mtime"] = datetime.fromtimestamp(c.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                    return data
        except Exception:  # noqa: BLE001
            continue
    return None


def delete_colab_notebook_file(hub_root: str | Path, filename: str) -> bool:
    """Safely delete a `.ipynb` file inside `<hub_root>/04_Colab_Jobs/`."""
    target = resolve_colab_job_file(hub_root, filename)
    target.unlink()
    return True


def _serialize_colab_job(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    try:
        out["source_paths"] = json.loads(out.pop("source_paths_json", "[]") or "[]")
    except json.JSONDecodeError:
        out["source_paths"] = []
    try:
        out["manifest"] = json.loads(out.pop("manifest_json", "{}") or "{}")
    except json.JSONDecodeError:
        out["manifest"] = {}
    out["preserve_tree"] = bool(out.get("preserve_tree", 1))
    out["skip_existing"] = bool(out.get("skip_existing", 1))
    fname = out.get("filename") or ""
    out["download_url"] = f"/api/colab/files/{quote(fname)}/download" if fname else None
    return out


async def _apply_receipt_to_job(
    row: dict[str, Any], hub_root: str, library_root: str
) -> dict[str, Any]:
    receipt = await asyncio.to_thread(
        read_colab_receipt,
        hub_root,
        library_root,
        job_id=row.get("job_id") or "",
        target_dir=row.get("target_dir") or "",
        direction=row.get("direction") or "baidu_to_gdrive",
    )
    if not receipt:
        return row

    completed = int(receipt.get("completed") or 0)
    skipped = int(receipt.get("skipped") or 0)
    failed = int(receipt.get("failed") or 0)
    nbytes = int(receipt.get("bytes") or 0)
    elapsed = float(receipt.get("elapsed_sec") or 0.0)
    if receipt.get("paused_for_daily_limit"):
        new_status = "paused_daily_limit"
    elif failed > 0:
        new_status = "partial_failed" if completed > 0 else "failed"
    else:
        new_status = "completed"

    manifest_str = json.dumps(receipt, ensure_ascii=False)
    await execute(
        """
        UPDATE colab_jobs
           SET status = ?,
               manifest_json = ?,
               completed_files = ?,
               skipped_files = ?,
               failed_files = ?,
               transferred_bytes = ?,
               elapsed_sec = ?,
               updated_at = datetime('now', 'localtime')
         WHERE job_id = ?
        """,
        (new_status, manifest_str, completed, skipped, failed, nbytes, elapsed, row["job_id"]),
    )
    updated = await fetch_one("SELECT * FROM colab_jobs WHERE job_id = ?", (row["job_id"],))
    return updated or row


async def create_and_save_colab_job(
    *,
    direction: str = "baidu_to_gdrive",
    source_paths: list[str],
    target_dir: str = "",
    title: str = "",
    preserve_tree: bool = True,
    skip_existing: bool = True,
    workers: int | None = None,
    parallel_ranges: int | None = None,
    daily_limit_gb: int | None = None,
    exclude_patterns: list[str] | None = None,
    save_to_gdrive: bool = True,
    auto_disconnect: bool = True,
) -> dict[str, Any]:
    """Generate a Colab transfer notebook, save to `04_Colab_Jobs/`, and persist job metadata."""
    settings = await get_settings_map()
    hub_root = settings.get("drive_hub_root") or "./data/NLM_Hub"
    lib_root_str = (settings.get("drive_library_root") or "").strip()

    default_target = (
        settings.get("baidupan_default_gdrive_subdir", "百度网盘同步")
        if direction == "baidu_to_gdrive"
        else settings.get("baidupan_default_upload_dir", "/NotebookLM_同步")
    )
    resolved_target = (target_dir or "").strip() or default_target

    resolved_workers = int(workers if workers is not None else (settings.get("colab_default_workers") or 4))
    resolved_ranges = int(
        parallel_ranges if parallel_ranges is not None else (settings.get("colab_default_parallel_ranges") or 4)
    )
    resolved_limit_gb = int(
        daily_limit_gb if daily_limit_gb is not None else (settings.get("colab_daily_limit_gb") or 700)
    )

    sources = [s.strip() for s in source_paths if s and s.strip()]
    if direction == "gdrive_to_baidu" and lib_root_str:
        lib_root = Path(lib_root_str).resolve()
        converted: list[str] = []
        for p_raw in sources:
            if ":" in p_raw or p_raw.startswith("\\\\"):
                try:
                    p_res = Path(p_raw).resolve()
                    if p_res.is_relative_to(lib_root):
                        converted.append(p_res.relative_to(lib_root).as_posix())
                        continue
                except Exception:  # noqa: BLE001
                    pass
            converted.append(p_raw)
        sources = converted

    job_id = "CB-" + uuid.uuid4().hex[:10]
    dirs = await asyncio.to_thread(ensure_colab_dirs, hub_root)
    receipt_file = dirs["manifests_dir"] / f"{job_id}.json"
    receipt_rel = compute_drive_relative_path(receipt_file, lib_root_str)
    if not receipt_rel:
        receipt_rel = f"{Path(hub_root).name}/{COLAB_JOBS_SUBDIR}/{COLAB_MANIFESTS_SUBDIR}/{job_id}.json"

    auto_title = (title or "").strip()
    if not auto_title and sources:
        first_seg = posixpath.basename(sources[0].replace("\\", "/").rstrip("/")) or sources[0]
        suffix = f" 等{len(sources)}项" if len(sources) > 1 else ""
        auto_title = f"{first_seg}{suffix}"

    gen = generate_colab_notebook(
        direction=direction,
        source_paths=sources,
        target_dir=resolved_target,
        preserve_tree=preserve_tree,
        skip_existing=skip_existing,
        workers=resolved_workers,
        parallel_ranges=resolved_ranges,
        job_id=job_id,
        title=auto_title,
        daily_limit_gb=resolved_limit_gb,
        exclude_patterns=exclude_patterns,
        receipt_drive_rel_path=receipt_rel,
        auto_disconnect=auto_disconnect,
    )

    prefix = f"colab_{direction}"
    saved_path: Path | None = None
    filename = ""
    drive_rel = ""
    if save_to_gdrive:
        saved_path = await asyncio.to_thread(save_colab_notebook_to_hub, gen["notebook"], hub_root, prefix)
        filename = saved_path.name
        drive_rel = compute_drive_relative_path(saved_path, lib_root_str)

    await execute(
        """
        INSERT INTO colab_jobs (
            job_id, title, direction, status, source_paths_json, target_dir,
            preserve_tree, skip_existing, workers, parallel_ranges, daily_limit_gb,
            filename, saved_path, drive_relative_path
        ) VALUES (?, ?, ?, 'generated', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            auto_title,
            direction,
            json.dumps(sources, ensure_ascii=False),
            resolved_target,
            1 if preserve_tree else 0,
            1 if skip_existing else 0,
            max(1, min(resolved_workers, 8)),
            max(1, min(resolved_ranges, 8)),
            max(0, resolved_limit_gb),
            filename,
            str(saved_path) if saved_path else "",
            drive_rel,
        ),
    )
    row = await fetch_one("SELECT * FROM colab_jobs WHERE job_id = ?", (job_id,))
    job_dict = _serialize_colab_job(row) if row else {"job_id": job_id}

    return {
        "ok": True,
        "job_id": job_id,
        "job": job_dict,
        "direction": direction,
        "target_dir": resolved_target,
        "source_count": gen["source_count"],
        "cell_count": gen["cell_count"],
        "filename": filename,
        "saved_path": str(saved_path) if saved_path else None,
        "drive_relative_path": drive_rel,
        "download_url": f"/api/colab/files/{quote(filename)}/download" if filename else None,
        "colab_url": "https://colab.research.google.com/",
        "notebook": gen["notebook"],
        "script_preview": gen["script_preview"],
    }


async def list_colab_jobs_with_reconcile(
    *, limit: int = 40, reconcile: bool = True
) -> dict[str, Any]:
    """Return persisted Colab jobs (reconciling Drive receipts) and hub `.ipynb` files."""
    settings = await get_settings_map()
    hub_root = settings.get("drive_hub_root") or "./data/NLM_Hub"
    lib_root = settings.get("drive_library_root") or ""
    rows = await fetch_all(
        "SELECT * FROM colab_jobs ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (max(1, min(int(limit), 200)),),
    )
    result_rows: list[dict[str, Any]] = []
    for r in rows:
        if reconcile and r.get("status") in ("generated", "paused_daily_limit"):
            r = await _apply_receipt_to_job(r, hub_root, lib_root)
        result_rows.append(_serialize_colab_job(r))
    hub_files = await asyncio.to_thread(list_colab_notebook_files, hub_root)
    return {"jobs": result_rows, "hub_files": hub_files}


async def reconcile_colab_job_receipt(job_id: str) -> dict[str, Any]:
    """Force-refresh a specific Colab job from its Google Drive manifest receipt."""
    row = await fetch_one("SELECT * FROM colab_jobs WHERE job_id = ?", (job_id,))
    if not row:
        raise KeyError(f"Colab 任务不存在: {job_id}")
    settings = await get_settings_map()
    hub_root = settings.get("drive_hub_root") or "./data/NLM_Hub"
    lib_root = settings.get("drive_library_root") or ""
    updated = await _apply_receipt_to_job(row, hub_root, lib_root)
    return _serialize_colab_job(updated)


async def get_colab_job_detail(job_id: str) -> dict[str, Any]:
    """Return full metadata, manifest receipt, and extracted Python script preview for a Colab job."""
    job = await reconcile_colab_job_receipt(job_id)
    settings = await get_settings_map()
    hub_root = settings.get("drive_hub_root") or "./data/NLM_Hub"
    script_preview = ""
    fname = job.get("filename") or ""
    if fname:
        try:
            fp = resolve_colab_job_file(hub_root, fname)
            nb = json.loads(fp.read_text(encoding="utf-8"))
            for cell in nb.get("cells") or []:
                src = "".join(cell.get("source") or [])
                if "run_colab_sync" in src and "ColabBaiduClient" in src:
                    script_preview = src
                    break
        except Exception:  # noqa: BLE001
            script_preview = ""
    job["script_preview"] = script_preview
    return job


async def delete_colab_job_record(job_id: str, *, delete_file: bool = False) -> dict[str, Any]:
    """Delete a persisted Colab job record and optionally unlink its `.ipynb` file."""
    row = await fetch_one("SELECT * FROM colab_jobs WHERE job_id = ?", (job_id,))
    if not row:
        raise KeyError(f"Colab 任务不存在: {job_id}")
    file_deleted = False
    if delete_file and row.get("filename"):
        settings = await get_settings_map()
        hub_root = settings.get("drive_hub_root") or "./data/NLM_Hub"
        try:
            file_deleted = await asyncio.to_thread(delete_colab_notebook_file, hub_root, row["filename"])
        except FileNotFoundError:
            file_deleted = False
    await execute("DELETE FROM colab_jobs WHERE job_id = ?", (job_id,))
    return {"ok": True, "job_id": job_id, "file_deleted": file_deleted}
