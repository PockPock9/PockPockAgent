"""Is the OpenClaw installation complete? A damaged install looks like a failed step, not a broken program.

On the owner's PC (2026-11-29) an update left 819 of OpenClaw's 19,010 files missing; every OpenClaw step then
failed with "Cannot find module ...session-transcript.worker.js" and the run looked like a planning failure.
OpenClaw ships ``dist/postinstall-inventory.json``, the list of every file its package should contain. This module
finds the installed package and checks that list:

- files missing with a full path of 260 characters or more are reported separately: Windows does not write them
  unless long paths are enabled (``LongPathsEnabled``), and the core features work without them;
- any other missing file means the install is damaged: OpenClaw steps are not planned and the status says how to
  repair it.

The result is cached until the inventory file changes. Any error reading it reports "unknown", never "damaged".
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

WINDOWS_PATH_LIMIT = 260
_lock = threading.Lock()
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def candidate_packages() -> list[Path]:
    """Where a global npm install of OpenClaw can be. The Microsoft Store app's openclaw.exe is not one."""
    found: list[Path] = []
    node = shutil.which("node")
    if node:
        prefix = Path(node).resolve().parent
        found.append(prefix / "node_modules" / "openclaw")  # Windows: npm's global prefix is node's folder
        found.append(prefix.parent / "lib" / "node_modules" / "openclaw")  # macOS / Linux
    if os.name == "nt" and os.environ.get("APPDATA"):
        found.append(Path(os.environ["APPDATA"]) / "npm" / "node_modules" / "openclaw")
    override = os.environ.get("POCKPOCK_OPENCLAW_PACKAGE", "").strip()
    if override:
        found.insert(0, Path(override))
    return [path for path in dict.fromkeys(found) if (path / "package.json").is_file()]


def _npm_root() -> Path | None:
    npm = shutil.which("npm")
    if not npm:
        return None
    try:
        done = subprocess.run([npm, "root", "-g"], capture_output=True, text=True, timeout=20,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
    except (OSError, subprocess.SubprocessError):
        return None
    root = done.stdout.strip()
    return Path(root) / "openclaw" if done.returncode == 0 and root else None


def check_package(package: Path) -> dict[str, Any]:
    """Missing files of one installed OpenClaw package, against its own inventory."""
    inventory = package / "dist" / "postinstall-inventory.json"
    try:
        data = json.loads(inventory.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "unknown", "path": str(package), "detail": "OpenClaw's file list could not be read."}
    entries = data if isinstance(data, list) else (data.get("files") or data.get("entries") or []) if isinstance(data, dict) else []
    names = [item if isinstance(item, str) else (item.get("path") or item.get("file")) for item in entries if isinstance(item, (str, dict))]
    names = [name for name in names if isinstance(name, str) and name]
    if not names:
        return {"state": "unknown", "path": str(package), "detail": "OpenClaw's file list is empty."}
    missing = [name for name in names if not (package / name).exists()]
    long_paths = [name for name in missing if sys.platform == "win32" and len(str(package / name)) >= WINDOWS_PATH_LIMIT]
    damaged = [name for name in missing if name not in long_paths]
    result: dict[str, Any] = {
        "state": "damaged" if damaged else "ok",
        "path": str(package),
        "files": len(names),
        "missing": len(damaged),
        "long_path_missing": len(long_paths),
        "examples": damaged[:5],
    }
    if damaged:
        result["detail"] = (
            f"OpenClaw's installation is damaged: {len(damaged)} of its {len(names)} files are missing "
            f"(for example {damaged[0]}). Repair it in Setup (Install or repair components), or reinstall it with "
            "npm install -g openclaw --force."
        )
    elif long_paths:
        result["detail"] = (
            f"{len(long_paths)} OpenClaw files could not be installed because their paths are longer than Windows "
            "allows. Turn on Windows long paths, then reinstall OpenClaw."
        )
    return result


def check_install() -> dict[str, Any]:
    """The first installed OpenClaw package's check, cached until its inventory changes."""
    packages = candidate_packages()
    if not packages:
        root = _npm_root()
        packages = [root] if root and (root / "package.json").is_file() else []
    if not packages:
        return {"state": "unknown", "detail": "The OpenClaw package was not found."}
    package = packages[0]
    inventory = package / "dist" / "postinstall-inventory.json"
    try:
        stamp = inventory.stat().st_mtime
    except OSError:
        stamp = -1.0
    key = str(package)
    with _lock:
        cached = _cache.get(key)
        if cached and cached[0] == stamp:
            return cached[1]
    result = check_package(package)
    with _lock:
        _cache[key] = (stamp, result)
    return result
