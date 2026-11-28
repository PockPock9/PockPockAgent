"""Plan-in-steps steps done by OpenClaw (openclaw_agent) and still checked in code."""

import asyncio
import contextlib
import queue
import tempfile
import unittest
from pathlib import Path

from projects.openclaw_bridge.step_delegate import make_openclaw_delegate, openclaw_model
from projects.plan_sequence.contracts import OPENCLAW_STEP_TOOL, validate_sequence_plan
from projects.plan_sequence.runner import SequenceRunner, build_openclaw_prompt
from projects.plan_sequence.test_runner import FakeChat, FakeTools, _plan, _step


class OpenClawStepRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_an_openclaw_step_is_delegated_then_checked_and_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            plan = _plan([
                _step("write", ["save_text_artifact"], {"type": "file_exists", "path": "notes.md"}),
                _step("scaffold", [OPENCLAW_STEP_TOOL], {"type": "file_exists", "path": "pubspec.yaml"}, inputs=["write"]),
            ], task="Make a Flutter app")
            prompts = []

            async def delegate(*, step, prompt, run_id, attempt, waiting):
                prompts.append(prompt)
                if attempt == 2:  # The first attempt "forgets" the file; the code check catches it.
                    (workspace / "pubspec.yaml").write_text("name: app\n")
                return {"tool_calls": [{"tool": "openclaw:exec", "ok": True}, {"tool": "openclaw_agent", "ok": True, "output": "done"}], "values": {}, "errors": []}

            chat = FakeChat([{"content": "", "tool_calls": [{"name": "save_text_artifact", "arguments": {"filename": "notes.md", "content": "x"}}]}])
            runner = SequenceRunner(chat=chat, execute_tool=FakeTools(workspace), delegate=delegate)
            result = await runner.run(plan, workspace=workspace, artifact_dir=workspace, run_id="r1", executor_model="qwen3.5:9b")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(len(prompts), 2, "the failed check sent the step back to OpenClaw")
            self.assertIn("pubspec.yaml", prompts[0])
            self.assertIn("file pubspec.yaml exists", prompts[1].lower().replace("the file ", "file "))
            self.assertEqual(len(chat.calls), 1, "the step model never ran the OpenClaw step")

    async def test_a_new_project_folder_is_adopted(self):
        # The owner's run (2026-11-28): "Initialize a Python project directory" made animexin_crawler/ and wrote
        # requirements.txt there, while the check looked for requirements.txt in the task folder; it failed 3 times.
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            plan = _plan([
                _step("setup", [OPENCLAW_STEP_TOOL], {"type": "file_exists", "path": "requirements.txt"}),
                _step("script", [OPENCLAW_STEP_TOOL], {"type": "file_contains", "path": "crawler.py", "pattern": "requests"}, inputs=["setup"]),
            ], task="Build a crawler for https://example.com")
            prompts = []

            async def delegate(*, step, prompt, run_id, attempt, waiting):
                prompts.append((step["id"], prompt))
                project = workspace / "animexin_crawler"
                project.mkdir(exist_ok=True)
                if step["id"] == "setup":
                    (project / "requirements.txt").write_text("requests\n")
                else:
                    (project / "crawler.py").write_text("import requests\n")
                return {"tool_calls": [{"tool": "openclaw:write", "ok": True}, {"tool": "openclaw_agent", "ok": True, "output": "done"}], "values": {}, "errors": []}

            runner = SequenceRunner(chat=FakeChat([]), execute_tool=FakeTools(workspace), delegate=delegate)
            result = await runner.run(plan, workspace=workspace, artifact_dir=workspace, run_id="r3", executor_model="qwen3.5:9b")
            self.assertEqual(result["status"], "completed")
            self.assertEqual([step_id for step_id, _ in prompts], ["setup", "script"], "no step was retried")
            self.assertIn('workdir "animexin_crawler"', prompts[1][1])

    async def test_a_file_in_two_places_is_named_in_the_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            plan = _plan([
                _step("a", ["list_project_files"], {"type": "no_error"}),
                _step("setup", [OPENCLAW_STEP_TOOL], {"type": "file_exists", "path": "requirements.txt"}, inputs=["a"]),
            ])
            prompts = []

            async def delegate(*, step, prompt, run_id, attempt, waiting):
                prompts.append(prompt)
                for name in ("one", "two"):
                    (workspace / name).mkdir(exist_ok=True)
                    (workspace / name / "requirements.txt").write_text("x\n")
                return {"tool_calls": [{"tool": "openclaw_agent", "ok": True, "output": "done"}], "values": {}, "errors": []}

            chat = FakeChat([{"content": "", "tool_calls": [{"name": "list_project_files", "arguments": {}}]}])
            runner = SequenceRunner(chat=chat, execute_tool=FakeTools(workspace), delegate=delegate)
            await runner.run(plan, workspace=workspace, artifact_dir=workspace, run_id="r4", executor_model="m")
            self.assertIn("one/requirements.txt, two/requirements.txt", prompts[1])

    async def test_without_openclaw_the_step_fails_with_a_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            plan = _plan([
                _step("a", ["list_project_files"], {"type": "no_error"}),
                _step("b", [OPENCLAW_STEP_TOOL], {"type": "no_error"}, inputs=["a"]),
            ])
            chat = FakeChat([{"content": "", "tool_calls": [{"name": "list_project_files", "arguments": {}}]}])
            result = await SequenceRunner(chat=chat, execute_tool=FakeTools(workspace)).run(plan, workspace=workspace, run_id="r2", executor_model="m")
            self.assertEqual(result["status"], "needs_replan")
            self.assertIn("OpenClaw is not available", result["failure"]["detail"])

    def test_openclaw_is_a_steps_only_tool(self):
        plan = validate_sequence_plan(_plan([
            _step("a", ["list_project_files"], {"type": "no_error"}),
            _step("b", [OPENCLAW_STEP_TOOL, "read_project_file"], {"type": "no_error"}, inputs=["a"]),
        ]))
        self.assertEqual(plan["steps"][1]["tools_allowed"], [OPENCLAW_STEP_TOOL])

    def test_the_prompt_names_only_this_step_and_its_check(self):
        prompt = build_openclaw_prompt(task="Build an app", step=_step("run", [OPENCLAW_STEP_TOOL], {"type": "command_exit_0"}), capsule_text="")
        self.assertIn("ONE step", prompt)
        self.assertIn("This step: Do step run", prompt)


class OutputFileTests(unittest.TestCase):
    def test_a_utf16_file_from_powershell_is_read(self):
        from projects.plan_sequence.verifier import verify_done_condition

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "output.txt").write_bytes("1\r\n2\r\nFizz\r\nFizzBuzz\r\n".encode("utf-16"))
            result = verify_done_condition({"type": "file_contains", "path": "output.txt", "pattern": "FizzBuzz"}, workspace=Path(tmp), step_result={"tool_calls": [], "values": {}, "errors": []})
        self.assertTrue(result["passed"], result)

    def test_fields_a_check_does_not_have_are_dropped(self):
        plan = validate_sequence_plan(_plan([
            _step("a", ["list_project_files"], {"type": "no_error"}),
            _step("b", [OPENCLAW_STEP_TOOL], {"type": "command_exit_0", "command": "python -m unittest"}, inputs=["a"]),
        ]))
        self.assertEqual(plan["steps"][1]["done_condition"]["type"], "command_exit_0")

    def test_a_step_that_expects_a_failure_is_not_checked_by_exit_0(self):
        see = _step("see", [OPENCLAW_STEP_TOOL], {"type": "command_exit_0"}, inputs=["a"])
        see["goal"] = "Run the unit tests to capture the current failure state and error messages."
        done = _step("done", [OPENCLAW_STEP_TOOL], {"type": "command_exit_0"}, inputs=["see"])
        done["goal"] = "Run the unit tests again to verify that all tests now pass."
        plan = validate_sequence_plan(_plan([_step("a", ["list_project_files"], {"type": "no_error"}), see, done]))
        self.assertEqual([s["done_condition"]["type"] for s in plan["steps"][1:]], ["no_error", "command_exit_0"])


class FakeTurn:
    def __init__(self, events):
        self.events = queue.Queue()
        for event in events:
            self.events.put(event)
        self.events.put(None)
        self.aborted = False

    def next_event(self, timeout):
        return self.events.get()

    def abort(self):
        self.aborted = True

    def close(self):
        self.closed = True


class FakeBridge:
    def __init__(self, events, ok=True, overlay=None):
        self.events, self.ok, self.started, self.overlay, self.selected = events, ok, [], overlay, []

    def available(self):
        return (self.ok, "")

    def select_tools(self, session, message):
        self.selected.append((session, message))
        return self.overlay

    def start_turn(self, session, message, mode, model, selection, folder):
        self.started.append((session, mode, model, folder, selection))
        return FakeTurn(self.events)


class DelegateTests(unittest.IsolatedAsyncioTestCase):
    async def test_events_are_relayed_and_only_the_last_exit_code_counts(self):
        events = [
            {"type": "tool", "phase": "start", "id": "1", "name": "exec", "title": "npm test"},
            {"type": "tool_detail", "id": "1", "command": "npm test", "exitCode": 1},
            {"type": "tool", "phase": "end", "id": "1", "name": "exec", "status": "failed", "error": "1 failing"},
            {"type": "approval", "id": "ap", "title": "Install packages"},
            {"type": "approval_resolved", "id": "ap", "decision": "allow-once"},
            {"type": "tool", "phase": "start", "id": "2", "name": "exec", "title": "npm test"},
            {"type": "tool_detail", "id": "2", "command": "npm test", "exitCode": 0},
            {"type": "final", "text": "Tests pass now."},
        ]
        bridge, emitted, waits = FakeBridge(events), [], []

        class Waiting:
            def __enter__(self): waits.append("in")
            def __exit__(self, *exc): waits.append("out")

        with tempfile.TemporaryDirectory() as tmp:
            delegate = make_openclaw_delegate(bridge, run_id="a" * 32, folder=Path(tmp), permission_mode="full-access", executor_model="qwen3.5:9b", emit=emitted.append)
            result = await delegate(step={"id": "test"}, prompt="run tests", run_id="a" * 32, attempt=1, waiting=Waiting)
        self.assertEqual(bridge.started[0][:3], ("pockpock-steps-" + "a" * 16 + "-test", "full", "qwen3.5:9b"))
        codes = [call.get("exit_code") for call in result["tool_calls"] if "exit_code" in call]
        self.assertEqual(codes, [0])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["tool_calls"][-1]["output"], "Tests pass now.")
        self.assertEqual(waits, ["in", "out"], "the step clock stops while the approval waits")
        self.assertIn("openclaw_approval", [e["type"] for e in emitted])

    def test_no_delegate_without_openclaw(self):
        self.assertIsNone(make_openclaw_delegate(FakeBridge([], ok=False), run_id="a" * 32, folder=Path("."), permission_mode="full-access", executor_model="m", emit=print))
        self.assertIsNone(make_openclaw_delegate(FakeBridge([]), run_id="a" * 32, folder=Path("."), permission_mode="unknown", executor_model="m", emit=print))

    def test_default_permission_asks_and_the_step_gets_its_tools(self):
        # One agent: OpenClaw steps also run in Default permission, where OpenClaw asks before each action,
        # and each step is offered the skills and MCP servers chosen for its own brief.
        overlay = {"toolOverrides": {"skills": {"weather": False}}}
        bridge = FakeBridge([{"type": "final", "text": "done"}], overlay=overlay)
        delegate = make_openclaw_delegate(bridge, run_id="b" * 32, folder=Path("."), permission_mode="default", executor_model="qwen3.5:9b", emit=lambda event: None)
        self.assertIsNotNone(delegate)
        asyncio.run(delegate(step={"id": "build"}, prompt="Run flutter test", run_id="b" * 32, attempt=1, waiting=contextlib.nullcontext))
        session, mode, model, _folder, selection = bridge.started[0]
        self.assertEqual(mode, "ask")
        self.assertEqual(model, "qwen3.5:9b")
        self.assertEqual(selection, overlay)
        self.assertEqual(bridge.selected, [(session, "Run flutter test")])
        self.assertIsNone(openclaw_model("nim/meta/llama-3.3-70b-instruct"))
        self.assertEqual(openclaw_model("huihui_ai/qwen3.5-abliterated:9b"), "huihui_ai/qwen3.5-abliterated:9b")

class BriefTests(unittest.TestCase):
    """The planner's step brief ("instructions") reaches the worker, and a long one is shortened, not rejected."""

    def test_brief_is_in_the_openclaw_and_step_prompts(self):
        step = {"id": "scaffold", "goal": "Create the Flutter project", "tools_allowed": [OPENCLAW_STEP_TOOL],
                "done_condition": {"type": "file_exists", "path": "todo_app/pubspec.yaml"},
                "instructions": "Run `flutter create todo_app`, then report the folder it made."}
        claw = build_openclaw_prompt(task="Build a todo app", step=step, capsule_text="")
        self.assertIn("How to do it (from the planner):", claw)
        self.assertIn("flutter create todo_app", claw)
        from projects.plan_sequence.runner import build_step_prompt
        self.assertIn("flutter create todo_app", build_step_prompt(task="t", step=step, capsule_text="", tool_specs=[]))
        del step["instructions"]
        self.assertNotIn("How to do it", build_openclaw_prompt(task="Build a todo app", step=step, capsule_text=""))

    def test_long_brief_is_shortened(self):
        plan = _plan([_step("one", ["list_project_files"], {"type": "no_error"}), _step("two", ["list_project_files"], {"type": "no_error"}, inputs=["one"])])
        plan["steps"][0]["instructions"] = "x" * 5000
        checked = validate_sequence_plan(plan)
        from projects.plan_sequence.contracts import MAX_INSTRUCTIONS_CHARS
        self.assertEqual(len(checked["steps"][0]["instructions"]), MAX_INSTRUCTIONS_CHARS)



if __name__ == "__main__":
    unittest.main()
