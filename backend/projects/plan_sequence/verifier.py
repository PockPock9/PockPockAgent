"""Code-first verifier for Plan-and-Sequence done-conditions (P2).

The verifier checks a step's done-condition against the real state — files
on disk and the recorded step result — never against the model's claim
that it succeeded. It runs no model calls and executes no shell commands;
it only reads files and the step result the runner recorded.

``verify_done_condition`` never raises for bad input: any malformed
condition, path, or step result is reported as ``passed=False`` with a
``detail`` explaining why.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .contracts import DoneCondition

__all__ = ["verify_done_condition"]


def _coerce_condition(condition: Any) -> dict[str, Any] | None:
    """Normalise a dict or :class:`DoneCondition` to a plain dict.

    Returns ``None`` when the condition is not a dict or a DoneCondition.
    """
    if isinstance(condition, DoneCondition):
        return condition.model_dump(mode="json")
    if isinstance(condition, dict):
        return condition
    return None


def _fail(detail: str, evidence: str = "") -> dict[str, Any]:
    return {"passed": False, "evidence": evidence, "detail": detail}


def _resolve_inside(workspace: Path, path: str) -> Path | None:
    """Resolve ``path`` against ``workspace``; ``None`` if it escapes.

    Mirrors the workspace rule in ``projects.agent_tools.workspace``:
    the resolved path must stay inside the resolved workspace root, so
    ``..`` segments, absolute paths outside the workspace, and symlinks
    pointing outside are all rejected.
    """
    try:
        root = workspace.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    try:
        candidate = Path(path)
        target = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
        target.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return None
    return target


def _tool_calls(step_result: dict | None) -> list | None:
    """The recorded tool calls, or ``None`` when the shape is unusable."""
    if not isinstance(step_result, dict):
        return None
    calls = step_result.get("tool_calls", [])
    if not isinstance(calls, list):
        return None
    return calls


def _values(step_result: dict | None) -> dict | None:
    if not isinstance(step_result, dict):
        return None
    values = step_result.get("values", {})
    if not isinstance(values, dict):
        return None
    return values


def read_text_any(path: Path) -> str:
    """A text file as UTF-8, or UTF-16 when it starts with a byte-order mark: Windows PowerShell's ">" writes
    UTF-16, so an OpenClaw step's correct "FizzBuzz" output.txt did not "contain" FizzBuzz (2026-11-28)."""
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


_LOCAL_REF = re.compile(r"""(?:src|href)\s*=\s*["']([^"'#?]+)""", re.I)
_EXTERNAL_REF = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//|\{\{|\$)", re.I)


def missing_local_references(html_files: list[Path]) -> dict[str, list[str]]:
    """Local files that pages link to (src= / href=) and that do not exist, per page.

    Two scenario websites passed every step while index.html linked to styles.css, script.js and
    placeholder.jpg that were never written (2026-11-28)."""
    missing: dict[str, list[str]] = {}
    for page in html_files:
        try:
            text = read_text_any(page)
        except OSError:
            continue
        refs = []
        for ref in _LOCAL_REF.findall(text):
            ref = ref.strip()
            if not ref or _EXTERNAL_REF.match(ref):
                continue
            if not (page.parent / ref).exists() and ref not in refs:
                refs.append(ref)
        if refs:
            missing[str(page)] = refs
    return missing


def _links_resolve(condition: dict) -> dict:
    pages = [Path(item) for item in condition.get("files") or []]
    missing = missing_local_references([page for page in pages if page.exists()])
    if not missing:
        return {"passed": True, "evidence": "every local link resolves", "detail": "every local link resolves"}
    listed = "; ".join(f"{Path(page).name} links to {', '.join(refs[:6])}" for page, refs in missing.items())
    return _fail(f"missing linked files: {listed}"[:300])


TEXT_SUFFIXES = (".txt", ".md", ".csv", ".json", ".html", ".htm", ".log", ".xml", ".yaml", ".yml")
SKIP_DIRS = frozenset({"node_modules", ".git", ".venv", "venv", "__pycache__", ".openclaw", "dist", "build"})


def find_elsewhere(folder: Path | None, expected: str, since: float, limit: int = 4000) -> list[str]:
    """Files named like ``expected`` (a relative path) that were written under ``folder`` since ``since`` but not at
    ``expected`` itself, as relative POSIX paths ending with ``expected``. An OpenClaw step told to "initialize a
    Python project directory" created animexin_crawler/requirements.txt while the check looked for requirements.txt
    in the task folder, and failed three times (owner's run, 2026-11-28)."""
    if folder is None or not folder.is_dir() or not expected:
        return []
    want = expected.replace("\\", "/").lstrip("./")
    found: list[str] = []
    seen = 0
    for path in folder.rglob(Path(want).name):
        seen += 1
        if seen > limit:
            break
        try:
            relative = path.relative_to(folder).as_posix()
            if relative == want or any(part in SKIP_DIRS for part in path.relative_to(folder).parts[:-1]):
                continue
            if relative.endswith("/" + want) and relative.count("/") - want.count("/") <= 2 and path.is_file() and path.stat().st_mtime >= since:
                found.append(relative)
        except OSError:
            continue
    return sorted(found)


def utf16_to_utf8(folder: Path | None, since: float, limit: int = 2000) -> list[str]:
    """Rewrite as UTF-8 the text files under ``folder`` changed since ``since`` (a time.time()) that are UTF-16 with a
    byte-order mark. An OpenClaw step saved status.txt with PowerShell's ">" (UTF-16) although its message said to
    use UTF-8 (live run 2026-11-28); PockPock fixes the file instead of trusting a small model to remember.
    Returns the relative paths changed. Large trees and dependency folders are skipped."""
    if folder is None or not folder.is_dir():
        return []
    changed: list[str] = []
    seen = 0
    for path in folder.rglob("*"):
        seen += 1
        if seen > limit:
            break
        if any(part in SKIP_DIRS for part in path.relative_to(folder).parts[:-1]):
            continue
        try:
            if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES or path.stat().st_mtime < since or path.stat().st_size > 5_000_000:
                continue
            data = path.read_bytes()
            if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                path.write_bytes(data.decode("utf-16", errors="replace").encode("utf-8"))
                changed.append(path.relative_to(folder).as_posix())
        except OSError:
            continue
    return changed


def verify_done_condition(
    condition: Any,
    *,
    workspace: Path | None,
    step_result: dict | None,
    artifact_dir: Path | None = None,
) -> dict:
    """Check one done-condition against files and the recorded step result.

    File conditions look in ``workspace`` and then in ``artifact_dir``, the run's task folder where the
    artifact tools save files. With a folder open the two differ, and a step that saved its file with
    save_text_artifact could never pass a check against the open folder alone.

    Returns ``{"passed": bool, "evidence": str, "detail": str}``. Never
    raises for bad input.
    """
    try:
        if isinstance(condition, dict) and condition.get("type") == "links_resolve":
            # Internal check of the runner's own "fix the links" step; never written by a planner.
            return _links_resolve(condition)
        roots = [root for root in (workspace, artifact_dir) if root is not None]
        if not roots:
            return _verify(condition, workspace=None, step_result=step_result)
        result: dict = {}
        best: dict = {}
        for root in dict.fromkeys(Path(item).resolve() for item in roots):
            result = _verify(condition, workspace=root, step_result=step_result)
            if result.get("passed"):
                return result
            # Report the folder where the file is ("does not contain ...") rather than another folder's
            # "file does not exist" (resume.txt existed but the check said it did not, 2026-11-27).
            if not best or (str(best.get("detail", "")).startswith("file does not exist") and not str(result.get("detail", "")).startswith("file does not exist")):
                best = result
        return best or result
    except Exception as exc:  # Defensive: the verifier must never raise.
        return _fail(f"verifier error: {exc}")


def _verify(condition: Any, *, workspace: Path | None, step_result: dict | None) -> dict:
    cond = _coerce_condition(condition)
    if cond is None:
        return _fail("invalid done-condition: expected a dict or DoneCondition")
    cond_type = cond.get("type")
    if not isinstance(cond_type, str) or not cond_type:
        return _fail("invalid done-condition: missing type")

    if cond_type in ("file_exists", "file_contains"):
        path = cond.get("path")
        if not isinstance(path, str) or not path.strip():
            return _fail(f"done-condition '{cond_type}' requires a path")
        if workspace is None:
            return _fail("no workspace")
        target = _resolve_inside(Path(workspace), path)
        if target is None:
            return _fail(f"path escapes the workspace: {path}")
        if cond_type == "file_exists":
            if target.is_file():
                return {
                    "passed": True,
                    "evidence": f"file exists: {path}",
                    "detail": f"file exists: {path}",
                }
            return _fail(f"file does not exist: {path}")
        # file_contains
        pattern = cond.get("pattern")
        if not isinstance(pattern, str) or pattern == "":
            return _fail("done-condition 'file_contains' requires a pattern")
        if not target.is_file():
            return _fail(f"file does not exist: {path}")
        try:
            text = read_text_any(target)
        except OSError as exc:
            return _fail(f"could not read file: {path}: {exc}")
        # Case is ignored: the planner writes the pattern before the text exists, and a step that wrote
        # "Release date: Friday" for the pattern "release date" did the work (live validation 2026-11-22).
        wanted = pattern.casefold()
        # A pattern that is one HTML opening tag ("<html>", "<nav>") also matches the tag with attributes
        # (<html lang="en">): a page written correctly failed its check three times (runs 2026-11-27).
        tag = re.fullmatch(r"<([a-z][a-z0-9-]*)>", wanted.strip())
        tag_re = re.compile(rf"<{re.escape(tag.group(1))}[\s>/]", re.IGNORECASE) if tag else None
        for line in text.splitlines():
            if wanted in line.casefold() or (tag_re is not None and tag_re.search(line)):
                return {
                    "passed": True,
                    "evidence": line[:200],
                    "detail": f"file contains pattern: {path}",
                }
        # A planner writes the pattern before the file exists and often lists what should be in it
        # ("home menu about contact", "<html><head><body>"). Such a pattern passes when every tag, or
        # every word of 3+ letters, is somewhere in the file (live runs 2026-11-27).
        parts = re.findall(r"<[a-z][a-z0-9-]*>", wanted) or [word for word in re.findall(r"[^\W_]{3,}", wanted)]
        if len(parts) > 1:
            lowered = text.casefold()
            missing = [part for part in parts if not (
                re.search(rf"<{re.escape(part[1:-1])}[\s>/]", lowered) if part.startswith("<") else re.search(rf"\b{re.escape(part)}", lowered)
            )]
            if not missing:
                return {"passed": True, "evidence": f"contains {', '.join(parts)}"[:200], "detail": f"file contains every part of the pattern: {path}"}
            return _fail(f"{path} does not contain {', '.join(f'“{part}”' for part in missing[:5])}")
        return _fail(f"{path} does not contain “{pattern[:80]}”")

    if cond_type == "command_exit_0":
        calls = _tool_calls(step_result)
        if calls is None:
            return _fail("invalid step result: tool_calls must be a list")
        exit_codes = [
            call.get("exit_code")
            for call in calls
            if isinstance(call, dict) and call.get("exit_code") is not None
        ]
        if not exit_codes:
            return _fail("no command result recorded")
        if any(not isinstance(code, int) or isinstance(code, bool) or code != 0 for code in exit_codes):
            return _fail(
                "command failed: "
                + ", ".join(str(code) for code in exit_codes if code != 0)
            )
        return {
            "passed": True,
            "evidence": "all recorded commands exited 0",
            "detail": "all recorded commands exited 0",
        }

    if cond_type == "value_equals":
        field = cond.get("field")
        expected = cond.get("expected")
        if not isinstance(field, str) or not field:
            return _fail("done-condition 'value_equals' requires a field")
        if expected is None:
            return _fail("done-condition 'value_equals' requires an expected value")
        values = _values(step_result)
        if values is None:
            return _fail("invalid step result: values must be a dict")
        actual = values.get(field)
        if actual is None:
            return _fail(f"value missing for field: {field}")
        if str(actual) == str(expected):
            return {
                "passed": True,
                "evidence": f"{field} == {expected}",
                "detail": f"{field} == {expected}",
            }
        return _fail(f"value mismatch for field '{field}': got {actual!r}, expected {expected!r}")

    if cond_type == "no_error":
        calls = _tool_calls(step_result)
        if calls is None:
            return _fail("invalid step result: tool_calls must be a list")
        errors = step_result.get("errors", []) if isinstance(step_result, dict) else []
        if not isinstance(errors, list):
            return _fail("invalid step result: errors must be a list")
        if errors:
            return _fail(f"errors recorded: {'; '.join(str(e) for e in errors)[:200]}")
        failed = [
            call.get("tool", "?")
            for call in calls
            if isinstance(call, dict) and not call.get("ok", False)
        ]
        if failed:
            return _fail(f"tool call(s) failed: {', '.join(str(name) for name in failed)}")
        return {
            "passed": True,
            "evidence": "no errors recorded",
            "detail": "no errors recorded",
        }

    return _fail(f"unknown done-condition type: {cond_type}")
