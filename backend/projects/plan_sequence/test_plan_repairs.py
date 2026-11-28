"""Corrections for plan mistakes that guarantee a failed step (live runs 2026-11-27)."""

import tempfile
import unittest
from pathlib import Path

from projects.plan_sequence.contracts import names_a_website, repair_plan_mistakes
from projects.plan_sequence.verifier import verify_done_condition


def step(step_id, tools, condition, inputs=("task",)):
    return {"id": step_id, "goal": step_id, "tools_allowed": list(tools), "done_condition": condition, "inputs": list(inputs)}


class PlanRepairTests(unittest.TestCase):
    def test_web_tools_are_dropped_when_the_request_names_no_website(self):
        plan = {"steps": [step("research", ["browse_public_page", "scrape_public_page"], {"type": "file_contains", "path": "notes.md", "pattern": "competitors"})]}
        fixed = repair_plan_mistakes(plan, task="Build a nice website for my restaurant", folder_open=True, permission_mode="full-access")
        self.assertEqual(fixed["steps"][0]["tools_allowed"], ["propose_project_patch"], "left with no tool, it gets the writer")

    def test_web_tools_stay_when_the_request_names_a_site(self):
        plan = {"steps": [step("read", ["scrape_public_page"], {"type": "no_error"})]}
        fixed = repair_plan_mistakes(plan, task="Summarise https://example.com/menu", folder_open=False, permission_mode="auto-review")
        self.assertEqual(fixed["steps"][0]["tools_allowed"], ["scrape_public_page"])

    def test_the_image_tool_is_dropped_when_the_result_is_not_an_image(self):
        plan = {"steps": [
            step("summary", ["generate_local_image"], {"type": "file_contains", "path": "summary.md", "pattern": "key point"}),
            step("hero", ["generate_local_image"], {"type": "file_exists", "path": "hero.png"}),
        ]}
        fixed = repair_plan_mistakes(plan, task="Write summary.md", folder_open=False, permission_mode="auto-review")
        self.assertEqual(fixed["steps"][0]["tools_allowed"], ["save_text_artifact"])
        self.assertEqual(fixed["steps"][1]["tools_allowed"], ["generate_local_image"])

    def test_a_read_only_step_checks_that_the_file_exists_not_guessed_text(self):
        plan = {"steps": [step("read", ["read_project_file"], {"type": "file_contains", "path": "resume.txt", "pattern": "John Doe"})]}
        fixed = repair_plan_mistakes(plan, task="Turn resume.txt into resume.html", folder_open=True, permission_mode="full-access")
        self.assertEqual(fixed["steps"][0]["done_condition"]["type"], "file_exists")
        self.assertEqual(fixed["steps"][0]["tools_allowed"], ["read_project_file"])

    def test_a_listing_step_keeps_its_tools(self):
        plan = {"steps": [step("find", ["list_project_files"], {"type": "file_exists", "path": "src/main.py"})]}
        fixed = repair_plan_mistakes(plan, task="Explain src/main.py", folder_open=True, permission_mode="auto-review")
        self.assertEqual(fixed["steps"][0]["tools_allowed"], ["list_project_files"])

    def test_inputs_that_name_no_earlier_step_are_dropped(self):
        plan = {"steps": [
            step("outline", ["save_text_artifact"], {"type": "file_exists", "path": "outline.md"}),
            step("page", ["save_text_artifact"], {"type": "file_exists", "path": "index.html"}, inputs=["content_outline.md", "outline"]),
        ]}
        fixed = repair_plan_mistakes(plan, task="Build a website", folder_open=False, permission_mode="auto-review")
        self.assertEqual(fixed["steps"][1]["inputs"], ["outline"])

    def test_a_website_is_a_url_or_host_name_not_a_file_name(self):
        self.assertTrue(names_a_website("Read https://example.com/a"))
        self.assertTrue(names_a_website("What is new on docs.python.org?"))
        self.assertFalse(names_a_website("Read notes.md and write summary.md"))
        self.assertFalse(names_a_website("Build index.html and styles.css"))


class MoreRepairTests(unittest.TestCase):
    def test_image_steps_are_left_out_when_no_image_engine_runs(self):
        plan = {"steps": [
            step("page", ["propose_project_patch"], {"type": "file_exists", "path": "index.html"}),
            step("hero", ["generate_local_image"], {"type": "file_exists", "path": "hero.jpg"}),
            step("check", ["read_project_file"], {"type": "file_exists", "path": "index.html"}, inputs=["hero"]),
        ]}
        fixed = repair_plan_mistakes(plan, task="Build a website", folder_open=True, permission_mode="full-access", image_available=False)
        self.assertEqual([s["id"] for s in fixed["steps"]], ["page", "check"])
        self.assertEqual(fixed["steps"][1]["inputs"], ["task"])

    def test_a_step_meant_to_change_files_must_write(self):
        from projects.plan_sequence.runner import step_must_write, wrote_something
        fix = step("fix", ["propose_project_patch", "read_project_file"], {"type": "no_error"})
        self.assertTrue(step_must_write(fix))
        self.assertFalse(wrote_something({"tool_calls": [{"tool": "read_project_file", "ok": True}]}), "a read is not a change")
        self.assertTrue(wrote_something({"tool_calls": [{"tool": "propose_project_patch", "ok": True}]}))
        self.assertFalse(step_must_write(step("read", ["read_project_file"], {"type": "no_error"})))


class OfficeFileTests(unittest.TestCase):
    def test_a_pdf_step_gets_the_document_tool_even_with_a_folder_open(self):
        from projects.plan_sequence.contracts import repair_artifact_tools, repair_folder_writes

        plan = {"steps": [
            step("word", ["create_office_document", "read_project_file"], {"type": "file_exists", "path": "resume.docx"}),
            step("pdf", ["propose_project_patch", "read_project_file"], {"type": "file_exists", "path": "resume.pdf"}),
            step("deck", ["save_text_artifact"], {"type": "file_exists", "path": "deck.pptx"}),
        ]}
        fixed = repair_folder_writes(repair_artifact_tools(plan), task="Resume in Word and PDF", folder_open=True, permission_mode="full-access")
        self.assertEqual([s["tools_allowed"] for s in fixed["steps"]],
                         [["create_office_document", "read_project_file"], ["create_office_document", "read_project_file"], ["create_office_document"]])


class RequestedFormatAndEmptyFolderTests(unittest.TestCase):
    def test_a_requested_pdf_takes_over_an_unrequested_word_step(self):
        from projects.plan_sequence.contracts import repair_requested_formats

        plan = {"steps": [
            step("read", ["read_project_file"], {"type": "file_exists", "path": "sales.csv"}),
            step("report", ["create_office_document"], {"type": "file_exists", "path": "sales_report.docx"}),
        ]}
        plan["steps"][1]["goal"] = "Write sales_report.docx with the totals"
        fixed = repair_requested_formats(plan, task="Read sales.csv and make a PDF report with the totals")
        self.assertEqual(fixed["steps"][1]["done_condition"]["path"], "sales_report.pdf")
        self.assertEqual(fixed["steps"][1]["goal"], "Write sales_report.pdf with the totals")

    def test_word_and_pdf_both_stay_when_both_are_asked_for(self):
        from projects.plan_sequence.contracts import repair_requested_formats

        plan = {"steps": [
            step("word", ["create_office_document"], {"type": "file_exists", "path": "resume.docx"}),
            step("pdf", ["create_office_document"], {"type": "file_exists", "path": "resume.pdf"}),
        ]}
        fixed = repair_requested_formats(plan, task="Create a resume in Word and PDF format")
        self.assertEqual([s["done_condition"]["path"] for s in fixed["steps"]], ["resume.docx", "resume.pdf"])

    def test_reading_steps_are_left_out_in_an_empty_folder(self):
        from projects.plan_sequence.contracts import repair_empty_folder

        plan = {"steps": [
            step("search", ["search_project"], {"type": "no_error"}),
            step("read", ["read_project_file"], {"type": "no_error"}, inputs=["search"]),
            step("draft", ["propose_project_patch", "read_project_file"], {"type": "file_exists", "path": "slides.md"}, inputs=["read"]),
            step("deck", ["create_office_document"], {"type": "file_exists", "path": "deck.pptx"}, inputs=["draft"]),
        ]}
        fixed = repair_empty_folder(plan, folder_has_files=False)
        self.assertEqual([s["id"] for s in fixed["steps"]], ["draft", "deck"])
        self.assertEqual(fixed["steps"][0]["inputs"], ["task"])
        self.assertEqual(fixed["steps"][0]["tools_allowed"], ["propose_project_patch"])
        full = {"steps": [step("read", ["read_project_file"], {"type": "no_error"}), step("write", ["save_text_artifact"], {"type": "file_exists", "path": "a.md"})]}
        self.assertEqual(len(repair_empty_folder(full, folder_has_files=True)["steps"]), 2, "a folder with files keeps its reading steps")


class PatternListTests(unittest.TestCase):
    def check(self, text, pattern):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "page.html").write_text(text, encoding="utf-8")
            return verify_done_condition({"type": "file_contains", "path": "page.html", "pattern": pattern}, workspace=root, step_result={"tool_calls": [], "values": {}, "errors": []})

    def test_a_pattern_that_lists_tags_or_words_passes_when_each_is_present(self):
        page = '<!DOCTYPE html>\n<html lang="en"><head><title>Home</title></head>\n<body><nav>Home | Menu | About | Contact</nav></body></html>\n'
        self.assertTrue(self.check(page, "<html><head><body>")["passed"])
        self.assertTrue(self.check(page, "home menu about contact")["passed"])
        missing = self.check(page, "home menu booking")
        self.assertFalse(missing["passed"])
        self.assertIn("“booking”", missing["detail"])

    def test_the_folder_with_the_file_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace, task_folder = Path(tmp, "ws"), Path(tmp, "task")
            workspace.mkdir(); task_folder.mkdir()
            (workspace / "resume.txt").write_text("Kan Chan\n", encoding="utf-8")
            result = verify_done_condition({"type": "file_contains", "path": "resume.txt", "pattern": "Jane"}, workspace=workspace, artifact_dir=task_folder, step_result={"tool_calls": [], "values": {}, "errors": []})
            self.assertIn("does not contain", result["detail"])

class BudgetClampTests(unittest.TestCase):
    def test_out_of_range_budgets_are_clamped_not_rejected(self):
        from projects.plan_sequence.contracts import repair_plan_mistakes, validate_sequence_plan
        plan = {"task": "t", "steps": [
            {"id": "a", "goal": "List files", "tools_allowed": ["list_project_files"], "budget_seconds": 15, "budget_tokens": 100000, "done_condition": {"type": "no_error"}},
            {"id": "b", "goal": "List again", "tools_allowed": ["list_project_files"], "budget_seconds": 5000, "done_condition": {"type": "no_error"}, "inputs": ["a"]},
        ]}
        fixed = validate_sequence_plan(repair_plan_mistakes(plan, task="t", folder_open=False, permission_mode="auto-review"))
        self.assertEqual(fixed["steps"][0]["budget_seconds"], 30)
        self.assertEqual(fixed["steps"][0]["budget_tokens"], 16000)
        self.assertEqual(fixed["steps"][1]["budget_seconds"], 900)

class NamedFolderTests(unittest.TestCase):
    def test_paths_go_into_the_named_folder(self):
        from projects.plan_sequence.contracts import OPENCLAW_STEP_TOOL, repair_named_folder
        task = "Create a Node.js project in a folder named wordcount, then run npm test."
        plan = {"task": task, "steps": [
            {"id": "pkg", "goal": "Create package.json", "tools_allowed": ["propose_project_patch"], "done_condition": {"type": "file_exists", "path": "package.json"}},
            {"id": "test", "goal": "Run npm test", "tools_allowed": [OPENCLAW_STEP_TOOL], "done_condition": {"type": "command_exit_0"}},
            {"id": "ok", "goal": "x", "tools_allowed": ["propose_project_patch"], "done_condition": {"type": "file_exists", "path": "wordcount/index.js"}},
        ]}
        fixed = repair_named_folder(plan, task=task)
        self.assertEqual(fixed["steps"][0]["done_condition"]["path"], "wordcount/package.json")
        self.assertEqual(fixed["steps"][0]["goal"], "Create wordcount/package.json")
        self.assertIn('workdir "wordcount"', fixed["steps"][1]["instructions"])
        self.assertEqual(fixed["steps"][2]["done_condition"]["path"], "wordcount/index.js")
        self.assertIs(repair_named_folder(plan, task="Write a poem"), plan)

class FetchOnlyTests(unittest.TestCase):
    def test_a_fetch_step_is_not_checked_for_a_file(self):
        from projects.plan_sequence.contracts import repair_plan_mistakes
        task = "Find the latest LTS version of Node.js on nodejs.org and write it to node_lts.md."
        plan = {"task": task, "steps": [
            {"id": "fetch", "goal": "Fetch the releases page", "tools_allowed": ["scrape_public_page"], "done_condition": {"type": "file_exists", "path": "node_lts_raw.html"}},
            {"id": "write", "goal": "Write node_lts.md", "tools_allowed": ["save_text_artifact"], "done_condition": {"type": "file_exists", "path": "node_lts.md"}, "inputs": ["fetch"]},
        ]}
        fixed = repair_plan_mistakes(plan, task=task, folder_open=True, permission_mode="full-access")
        self.assertEqual(fixed["steps"][0]["done_condition"], {"type": "no_error"})
        self.assertEqual(fixed["steps"][1]["done_condition"]["type"], "file_exists")



if __name__ == "__main__":
    unittest.main()
