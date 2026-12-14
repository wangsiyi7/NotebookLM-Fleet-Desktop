"""公开交付的安装脚本、文档链接和依赖来源必须可核对。"""

import hashlib
import re
import tomllib
from pathlib import Path

from app import __version__

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "wangsiyi7/NotebookLM-Fleet-Desktop"


def test_agent_install_integrity_and_version():
    manual = (ROOT / "INSTALL_FOR_AGENTS.md").read_text("utf-8")
    home = (ROOT / "README.md").read_text("utf-8")
    path = ROOT / "scripts/install_portable.ps1"
    script = path.read_text("utf-8-sig")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert f"$expected = '{digest}'" in manual
    assert f"$Version = '{__version__}'" in script
    assert f"$Repository = '{REPOSITORY}'" in script
    for name in ("ExpectedZip", "ExpectedExe"):
        match = re.search(rf"\${name} = '([a-f0-9]{{64}})'", script)
        assert match and match.group(1) in manual
    url = f"https://raw.githubusercontent.com/{REPOSITORY}/v{__version__}/"
    assert url + "scripts/install_portable.ps1" in manual
    assert url + "INSTALL_FOR_AGENTS.md" in home
    for suffix in ("Setup-win64.exe", "portable-win64.zip"):
        filename = f"NotebookLM-Fleet-v{__version__}-{suffix}"
        assert f"/releases/download/v{__version__}/{filename}" in home


def test_repository_document_links_exist():
    for name in ("README.md", "INSTALL_FOR_AGENTS.md", "SECURITY.md", "CONTRIBUTING.md",
                 "docs/ARCHITECTURE.md", "docs/VERIFICATION.md", "docs/WINDOWS_BUILD.md"):
        doc = ROOT / name
        text = doc.read_text("utf-8")
        paths = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'<img src="([^"]+)"', text)
        for url in paths:
            if url.startswith(("https://", "#")):
                continue
            local = (doc.parent / url.partition("#")[0]).resolve()
            assert local.is_relative_to(ROOT) and local.exists(), (name, url)


def test_required_ecosystem_sources_are_pinned():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    locked = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))["package"]
    for package in ("notebooklm-unified-api", "colab-cloud-relay"):
        source = project["tool"]["uv"]["sources"][package]
        assert source["git"].startswith("https://github.com/")
        assert re.fullmatch("[a-f0-9]{40}", source["rev"])
        entry = next(p for p in locked if p["name"] == package)
        assert entry["source"]["git"].endswith("#" + source["rev"])
