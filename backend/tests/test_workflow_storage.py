import json
import unittest
from pathlib import Path

from app import workflow_storage


class WorkflowStorageTests(unittest.TestCase):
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

    def test_save_and_load_round_trip(self):
        workflow_storage.save_workflows([{"id": "1", "label": "Test"}])
        self.assertEqual(workflow_storage.load_workflows(), [{"id": "1", "label": "Test"}])

    def test_save_writes_no_leftover_tmp_file(self):
        workflow_storage.save_workflows([{"id": "1"}])
        self.assertFalse(self.tmp_path.with_suffix(".tmp").exists())

    def test_load_missing_file_returns_empty_list(self):
        self.assertEqual(workflow_storage.load_workflows(), [])

    def test_compute_health_summary_counts_statuses(self):
        actions = [
            {"status": "verified"},
            {"status": "verified"},
            {"status": "healed"},
            {"status": "failed"},
            {"status": "untested"},
            {},  # no status -> untested
        ]
        summary = workflow_storage.compute_health_summary(actions)
        self.assertEqual(summary, {"verified": 2, "healed": 1, "failed": 1, "untested": 2, "total": 6})

    def test_update_workflow_run_result(self):
        workflow_storage.save_workflows([{"id": "wf1", "actions": [{"id": "a1", "status": "untested"}]}])
        actions = [{"id": "a1", "status": "verified"}]
        updated = workflow_storage.update_workflow_run_result("wf1", actions, "deterministic", "2026-06-12T00:00:00Z")
        self.assertEqual(updated["health"]["verified"], 1)
        self.assertEqual(updated["lastRunMode"], "deterministic")
        self.assertEqual(updated["lastRunAt"], "2026-06-12T00:00:00Z")
        # Persisted
        reloaded = workflow_storage.load_workflows()[0]
        self.assertEqual(reloaded["actions"][0]["status"], "verified")

    def test_update_workflow_run_result_missing_workflow_returns_none(self):
        workflow_storage.save_workflows([])
        self.assertIsNone(workflow_storage.update_workflow_run_result("missing", [], "deterministic", "now"))

    def test_update_action_resets_status_and_clears_heal_info(self):
        workflow_storage.save_workflows([{
            "id": "wf1",
            "actions": [{"id": "a1", "selector": "#old", "status": "healed", "healInfo": {"previousSelector": "#x"}}],
        }])
        updated = workflow_storage.update_action("wf1", "a1", {"selector": "#new"})
        action = updated["actions"][0]
        self.assertEqual(action["selector"], "#new")
        self.assertEqual(action["status"], "untested")
        self.assertNotIn("healInfo", action)
        self.assertEqual(updated["health"]["untested"], 1)

    def test_update_action_missing_action_returns_none(self):
        workflow_storage.save_workflows([{"id": "wf1", "actions": []}])
        self.assertIsNone(workflow_storage.update_action("wf1", "missing", {"selector": "#new"}))

    def test_delete_action_removes_and_recomputes_health(self):
        workflow_storage.save_workflows([{
            "id": "wf1",
            "actions": [{"id": "a1", "status": "verified"}, {"id": "a2", "status": "failed"}],
        }])
        updated = workflow_storage.delete_action("wf1", "a2")
        self.assertEqual([a["id"] for a in updated["actions"]], ["a1"])
        self.assertEqual(updated["actionCount"], 1)
        self.assertEqual(updated["health"], {"verified": 1, "healed": 0, "failed": 0, "untested": 0, "total": 1})

    def test_delete_action_missing_returns_none(self):
        workflow_storage.save_workflows([{"id": "wf1", "actions": [{"id": "a1"}]}])
        self.assertIsNone(workflow_storage.delete_action("wf1", "missing"))

    def test_move_action_up_swaps_with_previous(self):
        workflow_storage.save_workflows([{
            "id": "wf1",
            "actions": [{"id": "a1"}, {"id": "a2"}, {"id": "a3"}],
        }])
        updated = workflow_storage.move_action("wf1", "a2", "up")
        self.assertEqual([a["id"] for a in updated["actions"]], ["a2", "a1", "a3"])

    def test_move_action_down_swaps_with_next(self):
        workflow_storage.save_workflows([{
            "id": "wf1",
            "actions": [{"id": "a1"}, {"id": "a2"}, {"id": "a3"}],
        }])
        updated = workflow_storage.move_action("wf1", "a2", "down")
        self.assertEqual([a["id"] for a in updated["actions"]], ["a1", "a3", "a2"])

    def test_move_action_up_at_top_is_a_noop(self):
        workflow_storage.save_workflows([{
            "id": "wf1",
            "actions": [{"id": "a1"}, {"id": "a2"}],
        }])
        updated = workflow_storage.move_action("wf1", "a1", "up")
        self.assertEqual([a["id"] for a in updated["actions"]], ["a1", "a2"])

    def test_move_action_down_at_bottom_is_a_noop(self):
        workflow_storage.save_workflows([{
            "id": "wf1",
            "actions": [{"id": "a1"}, {"id": "a2"}],
        }])
        updated = workflow_storage.move_action("wf1", "a2", "down")
        self.assertEqual([a["id"] for a in updated["actions"]], ["a1", "a2"])

    def test_move_action_missing_returns_none(self):
        workflow_storage.save_workflows([{"id": "wf1", "actions": [{"id": "a1"}]}])
        self.assertIsNone(workflow_storage.move_action("wf1", "missing", "up"))


if __name__ == "__main__":
    unittest.main()
