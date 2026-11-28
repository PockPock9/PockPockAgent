"""Automatic planning falls back when the chosen planner model cannot be loaded (2026-11-28: qwen3.6:35b-a3b
crashed in Ollama's CUDA runner on every load), and skips that model for a while afterwards."""

import asyncio
import unittest
from unittest import mock

import app
from fastapi import HTTPException

from test_plan_sequence import _payload, _valid_plan

LOAD_ERROR = "The planner model failed (HTTP 500): llama-server process has terminated: exit status 0xc0000409"


class FallbackTests(unittest.TestCase):
    def setUp(self):
        app._UNLOADABLE.clear()

    def tearDown(self):
        app._UNLOADABLE.clear()

    def _run(self, payload, fake):
        with mock.patch.object(app, "_request_model_json", fake):
            return asyncio.run(app.plan_sequence(payload))

    def test_automatic_planner_falls_back_and_remembers(self):
        calls = []

        async def fake(model, messages, **kwargs):
            calls.append(model)
            if model == "qwen3.6:35b-a3b":
                raise HTTPException(status_code=502, detail=LOAD_ERROR)
            return _valid_plan()

        result = self._run(_payload(planner_model="auto"), fake)
        self.assertEqual(result["selected_model"], "qwen3.5:9b")
        self.assertIn("could not be loaded", result["reason"])
        self.assertEqual(calls, ["qwen3.6:35b-a3b", "qwen3.5:9b"])
        # The next plan skips the broken model at once.
        calls.clear()
        self._run(_payload(planner_model="auto"), fake)
        self.assertEqual(calls, ["qwen3.5:9b"])

    def test_a_named_planner_is_not_replaced(self):
        async def fake(model, messages, **kwargs):
            raise HTTPException(status_code=502, detail=LOAD_ERROR)

        with self.assertRaises(HTTPException):
            self._run(_payload(planner_model="qwen3.6:35b-a3b"), fake)

    def test_browser_tools_are_offered_only_when_the_service_runs(self):
        prompts = []

        async def fake(model, messages, **kwargs):
            prompts.append(messages[0]["content"])
            return _valid_plan()

        async def down():
            return False

        with mock.patch.object(app, "browser_runtime_running", down):
            self._run(_payload(planner_model="auto"), fake)
        self.assertNotIn("browse_public_page", prompts[-1])
        self.assertIn("scrape_public_page", prompts[-1])

    def test_a_timeout_is_not_a_load_failure(self):
        self.assertFalse(app.model_failed_to_load(HTTPException(status_code=502, detail="The planner model failed (HTTP 500): read timed out")))
        self.assertTrue(app.model_failed_to_load(HTTPException(status_code=502, detail=LOAD_ERROR)))


if __name__ == "__main__":
    unittest.main()
