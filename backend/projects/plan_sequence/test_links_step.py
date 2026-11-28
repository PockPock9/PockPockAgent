"""Pages that link to missing files get one more step; impossible value checks are relaxed (2026-11-28)."""

import tempfile
import unittest
from pathlib import Path

from projects.plan_sequence.contracts import validate_sequence_plan
from projects.plan_sequence.runner import SequenceRunner
from projects.plan_sequence.test_runner import FakeChat, FakeTools, _plan, _step
from projects.plan_sequence.ui_events import ui_events
from projects.plan_sequence.verifier import missing_local_references

PAGE = '<html><head><link rel="stylesheet" href="styles.css"><script src="script.js"></script></head><body><a href="https://x.org">x</a><a href="#top">top</a><img src="hero.jpg"></body></html>'


class MissingLinkTests(unittest.TestCase):
    def test_only_missing_local_files_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "index.html"
            page.write_text(PAGE, encoding="utf-8")
            (Path(tmp) / "script.js").write_text("// ok", encoding="utf-8")
            self.assertEqual(missing_local_references([page]), {str(page): ["styles.css", "hero.jpg"]})


class LinksStepTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_passed_plan_with_broken_links_gets_a_fix_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            plan = _plan([
                _step("outline", ["save_text_artifact"], {"type": "file_exists", "path": "notes.md"}),
                _step("page", ["save_text_artifact"], {"type": "file_contains", "path": "index.html", "pattern": "<html"}, inputs=["outline"]),
            ], task="Build a website")
            chat = FakeChat([
                {"content": "", "tool_calls": [{"name": "save_text_artifact", "arguments": {"filename": "notes.md", "content": "plan"}}]},
                {"content": "", "tool_calls": [{"name": "save_text_artifact", "arguments": {"filename": "index.html", "content": PAGE}}]},
                # The fix step: write the stylesheet and a page without the missing script and image.
                {"content": "", "tool_calls": [{"name": "save_text_artifact", "arguments": {"filename": "styles.css", "content": "body{}"}}]},
                {"content": "", "tool_calls": [{"name": "save_text_artifact", "arguments": {"filename": "index.html", "content": '<html><link href="styles.css"></html>'}}]},
            ])
            events = []
            runner = SequenceRunner(chat=chat, execute_tool=FakeTools(workspace), on_event=events.append)
            result = await runner.run(plan, workspace=workspace, artifact_dir=workspace, run_id="r", executor_model="m")
            self.assertEqual(result["status"], "completed")
            self.assertEqual([s["step_id"] for s in result["steps"]], ["outline", "page", "fix-missing-links"])
            self.assertEqual(missing_local_references([workspace / "index.html"]), {})
            shown = [item for event in events for item in ui_events(event, plan["steps"])]
            self.assertIn("Links checked: every linked file exists", [item.get("message") for item in shown])

    async def test_pages_without_broken_links_add_no_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            plan = _plan([
                _step("css", ["save_text_artifact"], {"type": "file_exists", "path": "styles.css"}),
                _step("page", ["save_text_artifact"], {"type": "file_exists", "path": "index.html"}, inputs=["css"]),
            ])
            chat = FakeChat([
                {"content": "", "tool_calls": [{"name": "save_text_artifact", "arguments": {"filename": "styles.css", "content": "body{}"}}]},
                {"content": "", "tool_calls": [{"name": "save_text_artifact", "arguments": {"filename": "index.html", "content": '<link href="styles.css">'}}]},
            ])
            result = await SequenceRunner(chat=chat, execute_tool=FakeTools(workspace)).run(plan, workspace=workspace, artifact_dir=workspace, run_id="r", executor_model="m")
            self.assertEqual(len(result["steps"]), 2)


class ValueCheckTests(unittest.TestCase):
    def test_a_value_no_tool_returns_becomes_no_error(self):
        plan = validate_sequence_plan(_plan([
            _step("draft", ["list_project_files"], {"type": "value_equals", "field": "content_draft", "expected": "drafted"}),
            _step("save", ["save_text_artifact"], {"type": "value_equals", "field": "saved", "expected": "true"}, inputs=["draft"]),
        ]))
        self.assertEqual(plan["steps"][0]["done_condition"]["type"], "no_error")
        self.assertEqual(plan["steps"][1]["done_condition"]["type"], "value_equals", "save_text_artifact does return saved")


if __name__ == "__main__":
    unittest.main()
