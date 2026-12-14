"""Browser profile labels and connection reports. No browser databases are opened."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..adapters import browser_takeover

EMAIL = re.compile(
    r"(?=.{3,254}\Z)(?=[^@]{1,64}@)[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.ASCII | re.I
)
VENDORS = {"edge": "Microsoft/Edge", "chrome": "Google/Chrome"}


def scan_profiles(local_appdata: Path | None = None) -> list[dict[str, Any]]:
    local = local_appdata or (Path(os.environ["LOCALAPPDATA"]) if os.getenv("LOCALAPPDATA") else None)
    browsers = []
    for kind, vendor in VENDORS.items():
        finder = browser_takeover.find_edge_executable if kind == "edge" else browser_takeover.find_chrome_executable
        executable = finder()
        profiles = []
        status = "missing"
        if local is not None:
            try:
                path = local / vendor / "User Data" / "Local State"
                if path.is_file() and path.stat().st_size <= 32 * 1024 * 1024:
                    with path.open("r", encoding="utf-8-sig") as stream:
                        cache = json.load(stream).get("profile", {}).get("info_cache", {})
                    if not isinstance(cache, dict):
                        raise ValueError
                    status = "ok"
                    for directory, item in cache.items():
                        if not isinstance(item, dict):
                            continue
                        name = str(item.get("name") or item.get("gaia_name") or directory)[:160]
                        email = str(item.get("user_name") or "").strip().lower()
                        profiles.append({
                            "directory": directory[:160], "name": name, "initial": name[:1].upper(),
                            "email": email if EMAIL.fullmatch(email) else None,
                        })
            except (OSError, ValueError, AttributeError, RecursionError):
                status = "unreadable"
        browsers.append({
            "browser_kind": kind, "executable": str(executable) if executable else None,
            "profiles": profiles, "state": status, "extensions_url": f"{kind}://extensions/",
        })
    return browsers


def connection_status(browsers: list[dict[str, Any]], links: list[dict[str, Any]], interval: int) -> None:
    now = datetime.now(timezone.utc)
    for item in browsers:
        rows = [l for l in links if l["browser_kind"] == item["browser_kind"]]
        item.update(connected=False, last_seen=rows[0]["last_seen"] if rows else None,
                    detected_count=0, connected_profiles=0)
        for link in rows:
            if (now - datetime.fromisoformat(link["last_seen"])).total_seconds() <= (2 * interval + 1) * 60:
                item["connected"] = True
                item["connected_profiles"] += 1
                item["detected_count"] += link["detected_count"]
