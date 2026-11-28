"""What OpenClaw can really use on this PC, for PockPock's planner.

PockPock plans OpenClaw steps, so it must know which tools, skills and MCP tools exist here, not assume them:
on the owner's PC (2026-11-28) there was no web_search tool, the playwright-mcp server was unreachable while
PockPock's MCP hub was stopped, and 27 of 62 skills were ready. Before planning, the gateway asks OpenClaw
(``gateway_turn.mjs`` capabilities mode: ``tools.effective`` for the main session and ``skills.status``, both
read-only, no model runs) and passes a short summary to the planner.

Any failure returns None and the planner falls back to the general playbook. Results are cached for five minutes.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

CACHE_SECONDS = 300
PROBE_TIMEOUT_SECONDS = 45
MAX_SKILLS = 30
# Tools a plan step may name, with what they mean for planning; anything else OpenClaw has is listed by id only.
KEY_TOOLS = {
    "exec": "shell commands",
    "process": "long or background commands",
    "read": "read files",
    "write": "write files",
    "edit": "edit files",
    "apply_patch": "patch files",
    "web_fetch": "read a URL",
    "web_search": "search the web",
    "browser": "a real browser",
    "computer": "desktop control (mouse, keyboard, screenshots)",
    "pdf": "read PDFs",
    "view_image": "look at images",
    "ask_user": "ask the user (for example to sign in)",
    "deep_research": "multi-source research",
}


@dataclass
class Capabilities:
    tools: list[str] = field(default_factory=list)
    mcp_tools: list[str] = field(default_factory=list)
    unavailable_mcp: list[str] = field(default_factory=list)
    skills: list[tuple[str, str]] = field(default_factory=list)

    def has(self, tool: str) -> bool:
        return tool in self.tools

    def relevant_skills(self, task: str, limit: int = 8) -> list[tuple[str, str]]:
        """The ready skills whose name or description shares words with ``task``, best first."""
        words = {word for word in re.findall(r"[a-z0-9]+", task.lower()) if len(word) > 2}
        scored = []
        for index, (name, description) in enumerate(self.skills):
            text = set(re.findall(r"[a-z0-9]+", f"{name.replace('-', ' ')} {description}".lower()))
            score = len(words & text)
            if score:
                scored.append((-score, index))
        return [self.skills[index] for _, index in sorted(scored)[:limit]]

    def summary(self, task: str = "") -> str:
        """A short note for the planner prompt: the tools that matter, what is missing, MCP, and the ready skills
        that fit ``task`` (all ready skills, up to a limit, when no task is given)."""
        parts = []
        known = [f"{name} ({meaning})" for name, meaning in KEY_TOOLS.items() if name in self.tools]
        if known:
            parts.append("OpenClaw on this PC has: " + ", ".join(known) + ".")
        missing = [name for name in ("web_search", "browser", "computer") if name not in self.tools]
        if missing:
            parts.append("It does NOT have: " + ", ".join(missing) + (
                " (to search the web, fetch https://html.duckduckgo.com/html/?q=<words> with web_fetch"
                + (", or use the browser" if "browser" in self.tools else "") + ")" if "web_search" in missing else ""
            ) + ".")
        if self.mcp_tools:
            parts.append("MCP tools: " + ", ".join(self.mcp_tools[:20]) + ".")
        if self.unavailable_mcp:
            parts.append("MCP servers not reachable now (do not plan with them): " + ", ".join(self.unavailable_mcp) + ".")
        skills = self.relevant_skills(task) if task else self.skills[:MAX_SKILLS]
        if skills:
            parts.append("Ready skills that may fit: " + "; ".join(f"{name}: {description}" for name, description in skills) + ".")
        return " ".join(parts)[:3500]


def parse(event: dict[str, Any]) -> Capabilities | None:
    """Build Capabilities from the helper's ``capabilities_result`` event; None when OpenClaw gave no tool list."""
    tools_payload = event.get("tools")
    if not isinstance(tools_payload, dict) or not isinstance(tools_payload.get("groups"), list):
        return None
    blocked: set[str] = set()
    access = tools_payload.get("toolAccess")
    if isinstance(access, dict) and isinstance(access.get("tools"), list):
        for item in access["tools"]:
            if isinstance(item, dict) and item.get("status") not in (None, "available"):
                blocked.add(str(item.get("id")))
    caps = Capabilities()
    for group in tools_payload["groups"]:
        if not isinstance(group, dict) or not isinstance(group.get("tools"), list):
            continue
        for tool in group["tools"]:
            if not isinstance(tool, dict) or not isinstance(tool.get("id"), str):
                continue
            name = tool["id"]
            if name in blocked:
                continue
            if tool.get("source") == "mcp" or group.get("source") == "mcp":
                caps.mcp_tools.append(name)
            else:
                caps.tools.append(name)
    for notice in tools_payload.get("notices") or []:
        if isinstance(notice, dict) and str(notice.get("id", "")).startswith("mcp-server-diagnostic"):
            caps.unavailable_mcp.extend(str(server) for server in notice.get("servers") or [] if str(server) not in caps.unavailable_mcp)
    skills_payload = event.get("skills")
    if isinstance(skills_payload, dict) and isinstance(skills_payload.get("skills"), list):
        for skill in skills_payload["skills"]:
            if not isinstance(skill, dict) or not isinstance(skill.get("name"), str):
                continue
            if skill.get("eligible") is not True or skill.get("disabled") is True or skill.get("modelVisible") is False:
                continue
            description = " ".join(str(skill.get("description") or "").split())[:90]
            caps.skills.append((skill["name"], description))
    return caps


class CapabilityCache:
    """Asks the bridge at most every five minutes; a failed probe is not cached for long."""

    def __init__(self, bridge: Any):
        self._bridge = bridge
        self._lock = threading.Lock()
        self._value: tuple[float, Capabilities | None] | None = None

    def get(self) -> Capabilities | None:
        with self._lock:
            now = time.monotonic()
            if self._value and now - self._value[0] < (CACHE_SECONDS if self._value[1] else 30):
                return self._value[1]
            try:
                event = self._bridge.request_capabilities(PROBE_TIMEOUT_SECONDS)
                value = parse(event) if isinstance(event, dict) else None
            except Exception:  # noqa: BLE001 - planning goes on with the general playbook
                value = None
            self._value = (now, value)
            return value
