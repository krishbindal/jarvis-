"""Generated Python is staged inertly and never imported automatically."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import config
from core.action_policy import get_action_approvals, needs_approval
from core.action_registry import execute_action
import skills
from skills import forge_skill, genesis_agent, skill_staging
from skills.skill_staging import extract_skill_name, stage_skill_candidate

GOOD = "SKILL_NAME = 'safe_example'\nSKILL_DESCRIPTION = 'test'\n"


class SkillGenerationSafetyTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(root).resolve()
        self.folder = self.root / "pending"
        self.enterContext(patch.object(skill_staging, "DEFAULT_STAGING_DIR", self.folder))
        self.enterContext(patch.object(config, "ENABLE_SKILL_GENERATION", True))
        self.enterContext(patch.object(config, "GROQ_API_KEY", "fixture"))
        self.query = self.enterContext(patch.object(forge_skill, "query_ai", return_value=GOOD))
        self.ask = self.enterContext(patch.object(get_action_approvals(), "request", return_value=True))

    def test_literal_name_extraction_is_nonexecuting(self):
        self.assertEqual(extract_skill_name(GOOD), "safe_example")
        for bad in ("SKILL_NAME = get_secret()", GOOD * 2, GOOD + " " * 20000, GOOD + "def :"):
            self.assertIsNone(extract_skill_name(bad))
            self.assertFalse(stage_skill_candidate(bad, "safe_example")["success"])
        self.ask.assert_not_called()

    def test_rejects_traversal_reserved_names_and_alternate_destinations(self):
        for name in ("../escape", "nul", "com1", "a/b"):
            self.assertFalse(stage_skill_candidate(f"SKILL_NAME = {name!r}", name)["success"])
        self.assertFalse(stage_skill_candidate(GOOD, "safe_example", self.root / "skills")["success"])
        self.ask.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_redirect_during_review_cannot_stage_in_linked_folder(self):
        other = self.root / "other"
        other.mkdir()

        def redirect(*_):
            try:
                self.folder.symlink_to(other, target_is_directory=True)
            except OSError:
                self.skipTest("Directory symlink creation unavailable")
            return True

        self.ask.side_effect = redirect
        self.assertFalse(stage_skill_candidate(GOOD, "safe_example")["success"])
        self.assertEqual(list(other.iterdir()), [])

    def test_stages_inert_candidate_not_in_live_skills(self):
        self.assertTrue(needs_approval("stage_skill"))
        result = stage_skill_candidate(GOOD, "safe_example")
        self.assertEqual(result["status"], "pending_review")
        candidate = self.folder / "safe_example.py.pending"
        self.assertEqual(candidate.read_bytes(), GOOD.encode())
        self.assertNotIn("safe_example", sys.modules)
        self.assertFalse(stage_skill_candidate(GOOD + "#changed", "safe_example")["success"])
        self.assertEqual(candidate.read_bytes(), GOOD.encode())

    def test_requires_explicit_generation_opt_in(self):
        config.ENABLE_SKILL_GENERATION = False
        for result in (genesis_agent.execute("do x"), forge_skill.execute("do x"),
                       stage_skill_candidate(GOOD, "safe_example")):
            self.assertEqual(result["status"], "disabled")
        self.query.assert_not_called()
        self.ask.assert_not_called()

    def test_direct_and_routed_provider_requests_require_review(self):
        self.ask.return_value = False
        for module in (forge_skill, genesis_agent):
            for result in (module.execute("do x"), execute_action("skill:" + module.SKILL_NAME, "do x")):
                self.assertEqual(result["status"], "approval_required", result)
        self.query.assert_not_called()
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.ask.call_count, 4)
        for call in self.ask.call_args_list:
            self.assertIn("do x", call.args[1].details)

    def test_review_provider_input_then_refuse_generated_code(self):
        self.ask.side_effect = [True, False]
        result = execute_action("skill:forge", "", {"requirements": "private task", "approved": True})
        self.assertEqual(result["status"], "approval_required", result)
        sent, save = self.ask.call_args_list
        self.assertEqual(sent.args[0], "skill:forge")
        self.assertIn(self.query.call_args.args[0], json.loads(sent.args[1].details))
        self.assertEqual(save.args[0], "stage_skill")
        self.assertEqual(json.loads(save.args[1].details)["source"], GOOD.strip())
        self.assertFalse(self.folder.exists())

    def test_substitute_plugin_receives_only_snapshot_of_reviewed_arguments(self):
        handler = Mock(return_value={"success": True})
        extra = {"nested": ["approved value"]}

        def approve(action, preview):
            self.assertEqual(action, "skill:forge")
            self.assertIn("approved value", preview.details)
            extra["nested"].clear()
            return True

        self.ask.side_effect = approve
        with patch.dict(skills._loaded_skills, {"forge": {"execute": handler}}):
            self.assertTrue(skills.execute_skill("forge", "task", extra)["success"])
            self.assertFalse(skills.execute_skill("forge", "task", {"object": object()})["success"])
        handler.assert_called_once_with("task", {"nested": ["approved value"]})
        self.ask.assert_called_once()
