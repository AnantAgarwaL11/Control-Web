import asyncio
import base64
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from app import workflow_storage
from app.workflow_replay import WorkflowReplayError, build_run_summary, replay_structured_workflow


def _fake_png_b64() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), color="red").save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


FAKE_PNG_B64 = _fake_png_b64()

from datetime import date
from app.workflow_replay import _format_today_like


class FormatTodayLikeTests(unittest.TestCase):
    def setUp(self):
        import app.workflow_replay as wr
        self._orig_today = wr._today
        wr._today = lambda: date(2026, 6, 22)

    def tearDown(self):
        import app.workflow_replay as wr
        wr._today = self._orig_today

    def test_iso_format(self):
        self.assertEqual(_format_today_like("2025-01-09"), ("2026-06-22", True))

    def test_day_first_slash_unambiguous(self):
        self.assertEqual(_format_today_like("25/01/2025"), ("22/06/2026", True))

    def test_month_first_slash_unambiguous(self):
        self.assertEqual(_format_today_like("01/25/2025"), ("06/22/2026", True))

    def test_ambiguous_slash_defaults_to_day_first(self):
        self.assertEqual(_format_today_like("01/09/2025"), ("22/06/2026", True))

    def test_day_first_dash(self):
        self.assertEqual(_format_today_like("25-01-2025"), ("22-06-2026", True))

    def test_month_first_dash_unambiguous(self):
        self.assertEqual(_format_today_like("01-25-2025"), ("06-22-2026", True))

    def test_day_month_name_year(self):
        self.assertEqual(_format_today_like("9 January 2025"), ("22 June 2026", True))

    def test_month_name_day_year(self):
        self.assertEqual(_format_today_like("January 9, 2025"), ("June 22, 2026", True))

    def test_unrecognized_falls_back_to_iso(self):
        self.assertEqual(_format_today_like("not-a-date"), ("2026-06-22", False))

    def test_empty_falls_back_to_iso(self):
        self.assertEqual(_format_today_like(""), ("2026-06-22", False))


class FakeMCP:
    """Minimal MCP stub: list_tools + call_tool, scripted by test."""

    def __init__(self, action_results: dict[str, dict]):
        self.action_results = action_results
        self.calls: list[tuple[str, dict]] = []

    async def list_tools(self):
        return [{"name": "new_page"}, {"name": "evaluate_script"}, {"name": "take_screenshot"}]

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        if name == "new_page":
            return {"content": []}
        if name == "take_screenshot":
            return {"content": [{"type": "image", "data": FAKE_PNG_B64}]}
        if name == "evaluate_script":
            # args["function"] embeds the action JSON; match by a marker we control via action id
            for action_id, result in self.action_results.items():
                if f'"id": "{action_id}"' in args["function"]:
                    import json as _json
                    return {"content": [{"type": "text", "text": _json.dumps(result)}]}
            return {"content": [{"type": "text", "text": "{}"}]}
        return {"content": []}


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path("test_workflows.json")
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        self._orig_file = workflow_storage.WORKFLOWS_FILE
        workflow_storage.WORKFLOWS_FILE = self.tmp_path

    def tearDown(self):
        workflow_storage.WORKFLOWS_FILE = self._orig_file
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        tmp = self.tmp_path.with_suffix(".tmp")
        if tmp.exists():
            tmp.unlink()

    def test_merged_navigation_does_not_open_new_page(self):
        workflow = {
            "id": "wf1",
            "startUrl": "https://bolofy.com/",
            "actions": [
                {"id": "nav1", "action": "navigation", "value": "https://bolofy.com/", "mergeWithPrevious": False},
                {"id": "click1", "action": "click", "selector": "a.contact", "selectorAlternates": []},
                {"id": "nav2", "action": "navigation", "value": "https://bolofy.com/#contact", "mergeWithPrevious": True},
            ],
        }
        workflow_storage.save_workflows([workflow])
        mcp = FakeMCP({"click1": {"ok": True, "selector": "a.contact", "message": "click completed"}})

        result = asyncio.run(replay_structured_workflow(mcp, workflow))

        self.assertTrue(result["ok"])
        new_page_calls = [c for c in mcp.calls if c[0] == "new_page"]
        self.assertEqual(len(new_page_calls), 1)  # only the initial startUrl open

    def test_successful_action_marked_verified_and_persisted(self):
        workflow = {
            "id": "wf1",
            "startUrl": "https://bolofy.com/",
            "actions": [
                {"id": "click1", "action": "click", "selector": "a.contact", "selectorAlternates": [], "status": "untested"},
            ],
        }
        workflow_storage.save_workflows([workflow])
        mcp = FakeMCP({"click1": {"ok": True, "selector": "a.contact", "message": "click completed"}})

        asyncio.run(replay_structured_workflow(mcp, workflow))

        saved = workflow_storage.load_workflows()[0]
        self.assertEqual(saved["actions"][0]["status"], "verified")
        self.assertEqual(saved["health"]["verified"], 1)
        self.assertEqual(saved["lastRunMode"], "deterministic")

    def test_failed_action_marked_failed_and_persisted_before_raising(self):
        workflow = {
            "id": "wf1",
            "startUrl": "https://bolofy.com/",
            "actions": [
                {"id": "click1", "action": "click", "selector": "a.missing", "selectorAlternates": [], "status": "untested"},
            ],
        }
        workflow_storage.save_workflows([workflow])
        mcp = FakeMCP({"click1": {"ok": False, "error": "Element not found", "selector": ""}})

        with self.assertRaises(WorkflowReplayError):
            asyncio.run(replay_structured_workflow(mcp, workflow))

        saved = workflow_storage.load_workflows()[0]
        self.assertEqual(saved["actions"][0]["status"], "failed")
        self.assertEqual(saved["lastRunMode"], "failed")


class HealingTests(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path("test_workflows.json")
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        self._orig_file = workflow_storage.WORKFLOWS_FILE
        workflow_storage.WORKFLOWS_FILE = self.tmp_path

    def tearDown(self):
        workflow_storage.WORKFLOWS_FILE = self._orig_file
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        tmp = self.tmp_path.with_suffix(".tmp")
        if tmp.exists():
            tmp.unlink()

    def test_healed_step_updates_selector_and_continues(self):
        from app import workflow_replay

        workflow = {
            "id": "wf1",
            "startUrl": "https://bolofy.com/",
            "actions": [
                {"id": "fill1", "action": "fill", "selector": "#name-old", "selectorAlternates": [], "value": "Anchal", "status": "untested"},
                {"id": "click1", "action": "click", "selector": "button.send", "selectorAlternates": [], "status": "untested"},
            ],
        }
        workflow_storage.save_workflows([workflow])

        # fill1 fails on its recorded selector; click1 succeeds normally.
        mcp = FakeMCP({
            "fill1": {"ok": False, "error": "Element not found", "selector": ""},
            "click1": {"ok": True, "selector": "button.send", "message": "click completed"},
        })

        async def fake_heal(mcp_arg, action, workflow_arg):
            return {"ok": True, "selector": "#name-new", "selectorType": "id", "selectorAlternates": ["#name-old"]}

        original_heal = workflow_replay._heal_action
        workflow_replay._heal_action = fake_heal
        try:
            result = asyncio.run(replay_structured_workflow(mcp, workflow))
        finally:
            workflow_replay._heal_action = original_heal

        self.assertTrue(result["ok"])
        saved = workflow_storage.load_workflows()[0]
        healed_action = saved["actions"][0]
        self.assertEqual(healed_action["status"], "healed")
        self.assertEqual(healed_action["selector"], "#name-new")
        self.assertIn("#name-old", healed_action["selectorAlternates"])
        self.assertEqual(healed_action["healInfo"]["previousSelector"], "#name-old")
        self.assertEqual(saved["actions"][1]["status"], "verified")
        self.assertEqual(saved["health"], {"verified": 1, "healed": 1, "failed": 0, "untested": 0, "total": 2})


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path("test_workflows.json")
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        self._orig_file = workflow_storage.WORKFLOWS_FILE
        workflow_storage.WORKFLOWS_FILE = self.tmp_path

    def tearDown(self):
        workflow_storage.WORKFLOWS_FILE = self._orig_file
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        tmp = self.tmp_path.with_suffix(".tmp")
        if tmp.exists():
            tmp.unlink()

    def test_on_progress_called_once_per_action_with_correct_counts(self):
        workflow = {
            "id": "wf1",
            "startUrl": "https://bolofy.com/",
            "actions": [
                {"id": "click1", "action": "click", "selector": "a.contact", "selectorAlternates": []},
                {"id": "click2", "action": "click", "selector": "a.about", "selectorAlternates": []},
            ],
        }
        workflow_storage.save_workflows([workflow])
        mcp = FakeMCP({
            "click1": {"ok": True, "selector": "a.contact", "message": "click completed"},
            "click2": {"ok": True, "selector": "a.about", "message": "click completed"},
        })

        calls: list[tuple[int, int, str]] = []
        asyncio.run(replay_structured_workflow(mcp, workflow, on_progress=lambda i, t, d: calls.append((i, t, d))))

        # One call for opening the start page (index 0) plus one per action.
        self.assertEqual([c[0] for c in calls], [0, 1, 2])
        self.assertTrue(all(c[1] == 2 for c in calls))


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path("test_workflows.json")
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        self._orig_file = workflow_storage.WORKFLOWS_FILE
        workflow_storage.WORKFLOWS_FILE = self.tmp_path

    def tearDown(self):
        workflow_storage.WORKFLOWS_FILE = self._orig_file
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        tmp = self.tmp_path.with_suffix(".tmp")
        if tmp.exists():
            tmp.unlink()

    def _workflow_with_checkpoint(self):
        return {
            "id": "wf1",
            "startUrl": "https://bolofy.com/",
            "actions": [
                {
                    "id": "click1", "action": "click", "selector": "a.contact", "selectorAlternates": [],
                    "status": "untested",
                    "checkpoint": {
                        "id": "cp-1",
                        "region": {"xPct": 0, "yPct": 0, "wPct": 50, "hPct": 50},
                        "referenceImage": FAKE_PNG_B64,
                        "timing": "before",
                    },
                },
            ],
        }

    def test_checkpoint_mismatch_marks_failed_and_skips_healing(self):
        workflow = self._workflow_with_checkpoint()
        workflow_storage.save_workflows([workflow])
        mcp = FakeMCP({"click1": {"ok": True, "selector": "a.contact", "message": "click completed"}})

        with patch("app.checkpoint_verify.verify_checkpoint") as mock_verify:
            async def fake_verify(*args, **kwargs):
                return False, "different logged-in account"
            mock_verify.side_effect = fake_verify

            with self.assertRaises(WorkflowReplayError) as ctx:
                asyncio.run(replay_structured_workflow(mcp, workflow))

        self.assertTrue(ctx.exception.is_checkpoint_failure)
        # The action under test should never have been executed (no evaluate_script for click1).
        click_calls = [c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "click1"' in c[1]["function"]]
        self.assertEqual(len(click_calls), 0)
        saved = workflow_storage.load_workflows()[0]
        self.assertEqual(saved["actions"][0]["status"], "failed")

    def test_checkpoint_match_allows_step_to_run(self):
        workflow = self._workflow_with_checkpoint()
        workflow_storage.save_workflows([workflow])
        mcp = FakeMCP({"click1": {"ok": True, "selector": "a.contact", "message": "click completed"}})

        with patch("app.checkpoint_verify.verify_checkpoint") as mock_verify:
            async def fake_verify(*args, **kwargs):
                return True, "same account"
            mock_verify.side_effect = fake_verify

            result = asyncio.run(replay_structured_workflow(mcp, workflow))

        self.assertTrue(result["ok"])
        saved = workflow_storage.load_workflows()[0]
        self.assertEqual(saved["actions"][0]["status"], "verified")


class DynamicTodayTests(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path("test_workflows.json")
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        self._orig_file = workflow_storage.WORKFLOWS_FILE
        workflow_storage.WORKFLOWS_FILE = self.tmp_path
        import app.workflow_replay as wr
        self._orig_today = wr._today
        wr._today = lambda: date(2026, 6, 22)

    def tearDown(self):
        import app.workflow_replay as wr
        wr._today = self._orig_today
        workflow_storage.WORKFLOWS_FILE = self._orig_file
        if self.tmp_path.exists():
            self.tmp_path.unlink()

    def _workflow_with_dynamic_date(self):
        return {
            "id": "wf-dyn",
            "label": "Dynamic date wf",
            "startUrl": "https://example.com",
            "actions": [
                {
                    "id": "a1",
                    "action": "fill",
                    "selector": "#due",
                    "label": "Due date",
                    "value": "09/01/2025",
                    "valueMode": "dynamic_today",
                },
            ],
        }

    def test_replay_substitutes_current_date_not_training_value(self):
        wf = self._workflow_with_dynamic_date()
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        result = asyncio.run(replay_structured_workflow(mcp, wf))
        self.assertTrue(result["ok"])
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn('"value": "22/06/2026"', fill_call[1]["function"])
        self.assertNotIn('"value": "09/01/2025"', fill_call[1]["function"])

    def test_stored_template_value_is_not_overwritten(self):
        wf = self._workflow_with_dynamic_date()
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        asyncio.run(replay_structured_workflow(mcp, wf))
        self.assertEqual(wf["actions"][0]["value"], "09/01/2025")
        self.assertEqual(wf["actions"][0]["valueMode"], "dynamic_today")

    def test_summary_shows_resolved_date_not_training_value(self):
        wf = self._workflow_with_dynamic_date()
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        result = asyncio.run(replay_structured_workflow(mcp, wf))
        self.assertIn("22/06/2026", result["summary"])
        self.assertNotIn("09/01/2025", result["summary"])

    def test_unrecognized_format_logs_warning_but_still_runs(self):
        wf = self._workflow_with_dynamic_date()
        wf["actions"][0]["value"] = "not-a-date"
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        result = asyncio.run(replay_structured_workflow(mcp, wf))
        self.assertTrue(result["ok"])
        warnings = [log for log in result["trace"] if log.get("status") == "warning"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("Could not detect date format", warnings[0]["message"])

    def test_static_value_mode_unaffected(self):
        wf = self._workflow_with_dynamic_date()
        wf["actions"][0]["valueMode"] = "static"
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        result = asyncio.run(replay_structured_workflow(mcp, wf))
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn('"value": "09/01/2025"', fill_call[1]["function"])
        self.assertIn("09/01/2025", result["summary"])


class FramePathReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path("test_workflows.json")
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        self._orig_file = workflow_storage.WORKFLOWS_FILE
        workflow_storage.WORKFLOWS_FILE = self.tmp_path

    def tearDown(self):
        workflow_storage.WORKFLOWS_FILE = self._orig_file
        if self.tmp_path.exists():
            self.tmp_path.unlink()

    def _workflow_with_framed_fill(self, frame_path):
        return {
            "id": "wf-frame",
            "label": "Framed wf",
            "startUrl": "https://example.com",
            "actions": [
                {
                    "id": "a1",
                    "action": "fill",
                    "selector": "#due",
                    "label": "Due date",
                    "value": "hello",
                    "framePath": frame_path,
                },
            ],
        }

    def test_script_defines_frame_resolution_helpers(self):
        wf = self._workflow_with_framed_fill(["iframe#iInnerIframe"])
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        asyncio.run(replay_structured_workflow(mcp, wf))
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn("function resolveFrameDocument(framePath)", fill_call[1]["function"])
        self.assertIn("function allSameOriginDocuments()", fill_call[1]["function"])

    def test_byxpath_accepts_document_parameter(self):
        wf = self._workflow_with_framed_fill(["iframe#iInnerIframe"])
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        asyncio.run(replay_structured_workflow(mcp, wf))
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn("function byXPath(xpath, doc)", fill_call[1]["function"])

    def test_frame_path_is_embedded_in_generated_script(self):
        wf = self._workflow_with_framed_fill(["iframe#iInnerIframe"])
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        asyncio.run(replay_structured_workflow(mcp, wf))
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn('"framePath": ["iframe#iInnerIframe"]', fill_call[1]["function"])

    def test_empty_frame_path_still_serializes(self):
        wf = self._workflow_with_framed_fill([])
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#due"}})
        result = asyncio.run(replay_structured_workflow(mcp, wf))
        self.assertTrue(result["ok"])
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn('"framePath": []', fill_call[1]["function"])


class AIPromptValueModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path("test_workflows.json")
        if self.tmp_path.exists():
            self.tmp_path.unlink()
        self._orig_file = workflow_storage.WORKFLOWS_FILE
        workflow_storage.WORKFLOWS_FILE = self.tmp_path

    def tearDown(self):
        workflow_storage.WORKFLOWS_FILE = self._orig_file
        if self.tmp_path.exists():
            self.tmp_path.unlink()

    def _workflow_with_ai_prompt_fill(self):
        return {
            "id": "wf-ai",
            "label": "AI prompt wf",
            "startUrl": "https://example.com",
            "actions": [
                {
                    "id": "a1",
                    "action": "fill",
                    "selector": "#ref",
                    "label": "Order Ref",
                    "value": "make up a unique 6-digit order reference",
                    "valueMode": "ai_prompt",
                },
            ],
        }

    def test_generated_value_used_in_script_and_summary(self):
        from app import workflow_replay
        wf = self._workflow_with_ai_prompt_fill()
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#ref"}})

        async def fake_generate(action):
            return "482910"

        original = workflow_replay._generate_ai_value
        workflow_replay._generate_ai_value = fake_generate
        try:
            result = asyncio.run(replay_structured_workflow(mcp, wf))
        finally:
            workflow_replay._generate_ai_value = original

        self.assertTrue(result["ok"])
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn('"value": "482910"', fill_call[1]["function"])
        self.assertIn("482910", result["summary"])
        self.assertNotIn("make up a unique 6-digit order reference", result["summary"])

    def test_generation_called_only_once_per_run(self):
        from app import workflow_replay
        wf = self._workflow_with_ai_prompt_fill()
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#ref"}})
        call_count = {"n": 0}

        async def fake_generate(action):
            call_count["n"] += 1
            return f"value-{call_count['n']}"

        original = workflow_replay._generate_ai_value
        workflow_replay._generate_ai_value = fake_generate
        try:
            result = asyncio.run(replay_structured_workflow(mcp, wf))
        finally:
            workflow_replay._generate_ai_value = original

        self.assertEqual(call_count["n"], 1)
        self.assertIn("value-1", result["summary"])

    def test_stale_cached_value_from_previous_run_is_not_reused(self):
        from app import workflow_replay
        wf = self._workflow_with_ai_prompt_fill()
        # Simulate a value cached (and persisted) by an earlier run.
        wf["actions"][0]["_lastResolvedValue"] = "stale-from-last-run"
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#ref"}})

        async def fake_generate(action):
            return "fresh-value"

        original = workflow_replay._generate_ai_value
        workflow_replay._generate_ai_value = fake_generate
        try:
            result = asyncio.run(replay_structured_workflow(mcp, wf))
        finally:
            workflow_replay._generate_ai_value = original

        self.assertTrue(result["ok"])
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn('"value": "fresh-value"', fill_call[1]["function"])
        self.assertNotIn("stale-from-last-run", fill_call[1]["function"])

    def test_generation_failure_fails_step_without_healing(self):
        from app import workflow_replay
        wf = self._workflow_with_ai_prompt_fill()
        mcp = FakeMCP({})

        async def fake_generate(action):
            raise RuntimeError("AI provider unavailable")

        heal_calls = {"n": 0}

        async def fake_heal(mcp_arg, action, workflow_arg):
            heal_calls["n"] += 1
            return {"ok": False, "error": "should not be called"}

        original_generate = workflow_replay._generate_ai_value
        original_heal = workflow_replay._heal_action
        workflow_replay._generate_ai_value = fake_generate
        workflow_replay._heal_action = fake_heal
        try:
            with self.assertRaises(WorkflowReplayError) as ctx:
                asyncio.run(replay_structured_workflow(mcp, wf))
        finally:
            workflow_replay._generate_ai_value = original_generate
            workflow_replay._heal_action = original_heal

        self.assertEqual(heal_calls["n"], 0)
        self.assertIn("AI value generation failed", str(ctx.exception))

    def test_static_value_mode_does_not_call_ai(self):
        from app import workflow_replay
        wf = self._workflow_with_ai_prompt_fill()
        wf["actions"][0]["valueMode"] = "static"
        wf["actions"][0]["value"] = "literal-value"
        mcp = FakeMCP({"a1": {"ok": True, "selector": "#ref"}})

        async def fail_if_called(action):
            raise AssertionError("_generate_ai_value should not be called for static values")

        original = workflow_replay._generate_ai_value
        workflow_replay._generate_ai_value = fail_if_called
        try:
            result = asyncio.run(replay_structured_workflow(mcp, wf))
        finally:
            workflow_replay._generate_ai_value = original

        self.assertTrue(result["ok"])
        fill_call = next(c for c in mcp.calls if c[0] == "evaluate_script" and '"id": "a1"' in c[1]["function"])
        self.assertIn('"value": "literal-value"', fill_call[1]["function"])


class SummaryTests(unittest.TestCase):
    def test_summary_all_verified(self):
        actions = [
            {"action": "navigation", "value": "https://x.com", "status": "verified"},
            {"action": "fill", "label": "Username", "value": "bob", "status": "verified"},
            {"action": "click", "label": "Login", "status": "verified"},
        ]
        summary = build_run_summary("My Workflow", actions)
        self.assertIn('Ran "My Workflow" — 3/3 steps completed successfully.', summary)
        self.assertIn("All steps verified — no AI healing or fallback needed.", summary)
        self.assertIn("Fill Username with bob", summary)

    def test_summary_with_healed_and_failed_steps(self):
        actions = [
            {"action": "click", "label": "Login", "status": "verified"},
            {
                "action": "click", "label": "Submit", "status": "healed",
                "healInfo": {"previousSelector": "#old", "newSelector": "#new"},
            },
            {"action": "click", "label": "Confirm", "status": "failed"},
        ]
        summary = build_run_summary("My Workflow", actions)
        self.assertIn('Ran "My Workflow" — 1/3 verified, 1 healed, 1 failed.', summary)
        self.assertIn("needed AI healing — selector updated from #old to #new", summary)
        self.assertIn('Step "Click "Confirm"" failed.', summary)

    def test_sensitive_value_is_masked_in_summary(self):
        actions = [{"action": "fill", "label": "Password", "value": "secret123", "sensitive": True, "status": "verified"}]
        summary = build_run_summary("My Workflow", actions)
        self.assertNotIn("secret123", summary)
        self.assertIn("••••••••", summary)


if __name__ == "__main__":
    unittest.main()
