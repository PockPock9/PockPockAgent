"""The OpenClaw playbook: retrieval, the rules every OpenClaw step carries, failure fixes, live capabilities."""

import unittest

from projects.openclaw_bridge.bridge import SESSION_ID
from projects.openclaw_bridge.capabilities import parse
from projects.openclaw_bridge.step_delegate import step_session
from projects.plan_sequence import openclaw_playbook as playbook
from projects.plan_sequence.contracts import OPENCLAW_STEP_TOOL
from projects.plan_sequence.runner import build_openclaw_prompt, openclaw_retry

# The shape OpenClaw 2026.11.11 returned on the owner's PC (2026-11-28), trimmed.
LIVE_CAPABILITIES = {
    "type": "capabilities_result",
    "tools": {
        "agentId": "main",
        "profile": "full",
        "groups": [
            {"id": "core", "source": "core", "tools": [
                {"id": "exec", "source": "core"}, {"id": "process", "source": "core"}, {"id": "read", "source": "core"},
                {"id": "write", "source": "core"}, {"id": "web_fetch", "source": "core"}, {"id": "computer", "source": "core"},
                {"id": "gateway", "source": "core"},
            ]},
            {"id": "plugin", "source": "plugin", "tools": [{"id": "browser", "source": "plugin"}, {"id": "canvas", "source": "plugin"}]},
            {"id": "mcp", "source": "mcp", "tools": [{"id": "github__list_issues", "source": "mcp"}]},
        ],
        "toolAccess": {"tools": [{"id": "canvas", "status": "unavailable"}, {"id": "exec", "status": "available"}]},
        "notices": [{"id": "mcp-server-diagnostic:playwright-mcp", "servers": ["playwright-mcp"], "message": "fetch failed"}],
    },
    "skills": {"skills": [
        {"name": "flutter-project-init", "description": "Initialize Flutter project on Windows; runs flutter create", "eligible": True, "disabled": False},
        {"name": "weather", "description": "Current weather and forecasts", "eligible": True, "disabled": False},
        {"name": "apple-notes", "description": "Apple Notes", "eligible": False, "disabled": False},
    ]},
}


class SelectionTests(unittest.TestCase):
    def test_entries_fit_the_work(self):
        self.assertEqual(playbook.select("Create a new Flutter app called todo")[0].id, "scaffold")
        self.assertEqual(playbook.select("Sign in to the site and click the download button")[0].id, "browser")
        self.assertEqual(playbook.select("Start the dev server on localhost port 5173")[0].id, "dev-server")
        self.assertEqual(playbook.select("run pytest and report failing tests")[0].id, "tests")
        self.assertEqual(playbook.select(""), [])

    def test_worker_notes_carry_the_core_rules(self):
        notes = playbook.worker_notes("Run npm install in the project", windows=True)
        self.assertIn("awaitResults: true", notes)          # a command left running after 10 s was the top failure
        self.assertIn("dispatch_action", notes)              # deferred tools (browser) on local models
        self.assertIn("Out-File -Encoding utf8", notes)      # PowerShell > writes UTF-16
        self.assertNotIn("PowerShell", playbook.worker_notes("Run npm install", windows=False))

    def test_planner_notes_name_the_entries(self):
        notes = playbook.planner_notes("Build a Flutter app and run its tests")
        self.assertIn("[scaffold]", notes)
        self.assertIn("[tests]", notes)


class DiagnosisTests(unittest.TestCase):
    def test_known_failures_get_their_fix(self):
        self.assertIn("real tool call", playbook.diagnose("The model wrote a tool call as text instead of calling the tool.")[0])
        self.assertIn("process with action poll", playbook.diagnose("Command still running (sessionId abc)")[0])
        self.assertIn("dispatch_action", playbook.diagnose("unknown tool: browser")[0])
        self.assertIn("Get-Command", playbook.diagnose("flutter : The term 'flutter' is not recognized as the name of a cmdlet")[0])
        self.assertEqual(playbook.diagnose("all good"), [])

    def test_retry_message_includes_the_fix(self):
        step = {"id": "build", "goal": "Build the app", "tools_allowed": [OPENCLAW_STEP_TOOL], "done_condition": {"type": "command_exit_0"}}
        result = {"errors": [], "tool_calls": [{"tool": "openclaw:exec", "output": "npm run build (running: sessionId 7)"}]}
        text = openclaw_retry(step, "no command result recorded", result)
        self.assertIn("What went wrong last time", text)
        self.assertIn("process with action poll", text)

    def test_openclaw_prompt_has_the_playbook(self):
        step = {"id": "open-site", "goal": "Open the shop page and click Sign in", "tools_allowed": [OPENCLAW_STEP_TOOL],
                "done_condition": {"type": "file_exists", "path": "page.txt"}}
        prompt = build_openclaw_prompt(task="Check my order", step=step, capsule_text="")
        self.assertIn("dispatch_action with id \"browser\"", prompt)
        self.assertIn("awaitResults: true", prompt)


class CapabilityTests(unittest.TestCase):
    def test_parse_the_live_shape(self):
        caps = parse(LIVE_CAPABILITIES)
        self.assertIn("exec", caps.tools)
        self.assertIn("browser", caps.tools)
        self.assertNotIn("canvas", caps.tools)                # toolAccess says unavailable
        self.assertEqual(caps.mcp_tools, ["github__list_issues"])
        self.assertEqual(caps.unavailable_mcp, ["playwright-mcp"])
        self.assertEqual([name for name, _ in caps.skills], ["flutter-project-init", "weather"])

    def test_summary_says_what_is_missing_and_fits_the_task(self):
        summary = parse(LIVE_CAPABILITIES).summary("Create a Flutter app")
        self.assertIn("does NOT have: web_search", summary)
        self.assertIn("html.duckduckgo.com", summary)
        self.assertIn("not reachable now (do not plan with them): playwright-mcp", summary)
        self.assertIn("flutter-project-init", summary)
        self.assertNotIn("weather", summary)

    def test_no_tool_list_is_no_capabilities(self):
        self.assertIsNone(parse({"type": "capabilities_result", "tools": {"error": "x"}}))


class SessionTests(unittest.TestCase):
    def test_each_step_has_its_own_valid_session(self):
        first = step_session("a" * 32, "scaffold")
        self.assertEqual(first, "pockpock-steps-" + "a" * 16 + "-scaffold")
        self.assertNotEqual(first, step_session("a" * 32, "build"))
        self.assertRegex(step_session("b" * 32, "x" * 40), SESSION_ID)

class EncodingTests(unittest.TestCase):
    def test_utf16_files_from_a_step_become_utf8(self):
        import tempfile
        import time
        from pathlib import Path
        from projects.plan_sequence.verifier import utf16_to_utf8
        folder = Path(tempfile.mkdtemp())
        since = time.time() - 1
        (folder / "status.txt").write_bytes("200\r\n".encode("utf-16"))
        (folder / "node_modules").mkdir()
        (folder / "node_modules" / "keep.txt").write_bytes("x".encode("utf-16"))
        self.assertEqual(utf16_to_utf8(folder, since), ["status.txt"])
        self.assertEqual((folder / "status.txt").read_bytes(), b"200\r\n")
        self.assertEqual((folder / "node_modules" / "keep.txt").read_bytes()[:2], b"\xff\xfe")



if __name__ == "__main__":
    unittest.main()
