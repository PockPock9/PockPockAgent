"""The planner offers OpenClaw steps only when the gateway says OpenClaw can run them."""

import unittest

import app


class OpenClawOfferTests(unittest.TestCase):
    def test_the_prompt_explains_openclaw_steps_only_when_offered(self):
        tools = ["read_project_file", "save_text_artifact"]
        without = app.build_sequence_plan_prompt("Build a Flutter app", tools, None, "full-access")
        offered = app.build_sequence_plan_prompt("Build a Flutter app", tools + [app.OPENCLAW_STEP_TOOL], None, "full-access", openclaw=True)
        self.assertNotIn("openclaw_agent hands", without)
        self.assertIn("openclaw_agent hands a whole step to OpenClaw", offered)
        # The planner is told to brief OpenClaw with exact commands and to split long jobs into checked steps.
        self.assertIn("give the exact commands in order", offered)
        self.assertIn("split a long job", offered)
        self.assertIn("Write instructions for every step", offered)
        self.assertIn("Writing, reading and editing files never need it", offered)

    def test_the_prompt_carries_live_capabilities_and_playbook_notes(self):
        tools = ["read_project_file", app.OPENCLAW_STEP_TOOL]
        caps = "OpenClaw on this PC has: exec (shell commands). It does NOT have: web_search."
        prompt = app.build_sequence_plan_prompt("Create a Flutter app and run its tests", tools, None, "auto-review", openclaw=True, openclaw_capabilities=caps)
        self.assertIn(caps, prompt)
        self.assertIn("Plan OpenClaw steps only with these.", prompt)
        self.assertIn("[scaffold]", prompt)
        self.assertNotIn("Playbook for OpenClaw", app.build_sequence_plan_prompt("Create a Flutter app", ["read_project_file"], None, "auto-review"))

    def test_automatic_planner_is_not_the_step_model(self):
        auto = app.SequencePlanRequest(task="x", capable_models=["m"], default_model="m", planner_model="auto", preferred_model="qwen3.5:9b")
        self.assertIsNone(app.requested_planner(auto))
        chosen = app.SequencePlanRequest(task="x", capable_models=["m"], default_model="m", planner_model="big", preferred_model="qwen3.5:9b")
        self.assertEqual(app.requested_planner(chosen), "big")
        one_model = app.SequencePlanRequest(task="x", capable_models=["m"], default_model="m", preferred_model="qwen3.5:9b")
        self.assertEqual(app.requested_planner(one_model), "qwen3.5:9b")

    def test_the_request_defaults_to_no_openclaw(self):
        payload = app.SequencePlanRequest(task="x", capable_models=["m"], default_model="m")
        self.assertFalse(payload.openclaw_available)


if __name__ == "__main__":
    unittest.main()
