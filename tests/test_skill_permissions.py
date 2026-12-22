"""Verify skill policy at discovery, dispatch, direct and dashboard boundaries."""
import importlib
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

import skills
from core import skill_policy as policy
from core.action_registry import execute_action
from core.app import JarvisApp
from core.command_control import command_scope
from core.command_router import route_command
from core.context_state import ContextState
from scripts.windows_test_kit import safe_env
from utils.events import EventBus


class SkillPolicyTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(policy, "_session", set()))
        self.enterContext(patch.object(policy, "_DISABLED", frozenset()))
        self.enterContext(patch.object(policy, "_DENIED", frozenset()))
        self.ask = self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=False))
        self.app = JarvisApp.__new__(JarvisApp)
        self.app._events = EventBus()
        self.app._context = ContextState()
        self.app._interactions = Mock()
        self.results = []
        self.app._events.subscribe("command_result", self.results.append)

    def command(self, text, source="text", **extra):
        self.results.clear()
        self.app._process_command_threaded({"text": text, "source": source, **extra})
        return self.results[-1]

    def test_every_skill_entry_checks_capabilities_before_side_effects(self):
        self.assertEqual(set(policy.BUNDLED), skills.available_names())
        for name, manifest in policy.BUNDLED.items():
            entry = importlib.import_module("skills." + manifest.module).execute
            for cap in manifest.required_capabilities:
                with self.subTest(skill=name, capability=cap), patch.object(policy, "_DENIED", frozenset({cap})):
                    for result in (entry("test"), execute_action("skill:" + name, "test", {"approved": True})):
                        self.assertEqual(result["status"], "skill_blocked")
                        self.assertIn(cap, result["message"])
        self.ask.assert_not_called()

    def test_loose_python_file_is_never_imported(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "unreviewed.py").write_text("raise AssertionError('unexpected import')")
            with patch.object(skills, "SKILLS_DIR", path), patch.object(skills, "_loaded_skills", {}), patch(
                    "skills.importlib.import_module") as importer:
                self.assertEqual(skills.discover_skills(), {})
                importer.assert_not_called()
        for name in ("unreviewed", "skill:browser", "missing"):
            self.assertFalse(execute_action("skill:" + name, "test")["success"])
        self.ask.assert_not_called()

    def test_changed_module_and_mutated_discovery_copy_do_not_execute(self):
        replacement = Mock(return_value={"success": True})
        snapshot = skills.discover_skills()
        snapshot["browser"]["execute"] = replacement
        self.assertIsNot(skills._loaded_skills["browser"]["execute"], replacement)
        with patch("skills.browser_agent.execute", replacement):
            self.assertEqual(skills.execute_skill("browser", "test")["status"], "skill_unavailable")
        replacement.assert_not_called()

    def test_inventory_and_reversible_session_controls_skip_model_and_history(self):
        with patch("core.app.save_interaction") as save, patch.object(self.app, "_run_automation_flow") as planner:
            listing = self.command("Skill permissions")
            self.assertIn("shell:execute", listing["message"])
            self.assertEqual(self.command("Disable skill music")["status"], "approval_required")
            self.assertIsNone(policy.denial("music"))
            self.ask.return_value = True
            self.assertTrue(self.command("Disable skill music")["success"])
            self.assertIn("filesystem:write", self.ask.call_args.args[1].details)
            self.assertIn("music — Blocked", self.command("List skills")["message"])
            self.assertTrue(self.command("Enable skill music")["success"])
            self.assertIsNone(policy.denial("music"))
            save.assert_not_called()
            planner.assert_not_called()

    def test_startup_blocks_survive_session_requests_and_kit_environment(self):
        with patch.dict("os.environ", {"JARVIS_BLOCK_SKILLS": "browser", "JARVIS_ALLOW_CODE_EXECUTION": "1",
                                       "JARVIS_BLOCK_SKILL_CAPABILITIES": "network:request"}):
            env = safe_env(Path("."))
            self.assertNotIn("JARVIS_ALLOW_CODE_EXECUTION", env)
            self.assertEqual(env["JARVIS_BLOCK_SKILLS"], "browser")
            self.assertEqual(env["JARVIS_BLOCK_SKILL_CAPABILITIES"], "network:request")
        with patch.object(policy, "_DISABLED", frozenset({"browser"})):
            self.assertEqual(self.command("Enable skill browser")["status"], "skill_blocked")
        with patch.object(policy, "_DENIED", frozenset({"typo:network"})):
            for name in policy.BUNDLED:
                self.assertIn("unknown entries", policy.denial(name)["message"])
        self.ask.assert_not_called()

    def test_switch_cannot_be_requested_by_plans_or_late_replies(self):
        self.assertFalse(self.command("Disable skill browser", "autonomous")["success"])
        self.assertFalse(self.command("Disable skill browser", "voice", voice_reply_to=9)["success"])
        self.assertIn("error", self.app._validate_ai_steps([{"action": "manage_skill", "target": "enable browser"}]))
        self.ask.assert_not_called()
        stop = Event()
        self.ask.side_effect = lambda *_: stop.set() or True
        with command_scope(stop):
            self.assertEqual(self.command("Disable skill browser")["status"], "cancelled")
        self.assertIsNone(policy.denial("browser"))

    def test_disabled_cached_route_cannot_fall_back_to_planner(self):
        text = "play music jazz"
        self.assertEqual(route_command(text)["action"], "skill:music")
        policy._session.add("music")
        with patch.object(self.app, "_run_automation_flow") as automation, patch(
                "core.app.save_interaction"), patch("core.app.learn_from_interaction"):
            self.assertEqual(self.command(text)["status"], "skill_blocked")
        automation.assert_not_called()
        self.ask.assert_not_called()

    def test_blocked_step_rejects_entire_plan_before_earlier_action(self):
        steps = [{"action": "open_app", "target": "notepad"}, {"action": "skill:browser", "target": "search a"}]
        policy._session.add("browser")
        self.assertIn("error", self.app._validate_ai_steps(steps))
        with patch("core.app.execute_action") as run:
            result, history = self.app._execute_multi_step(steps, "open notepad then search a", {})
        self.assertEqual(result["status"], "skill_blocked")
        self.assertEqual(history, [])
        run.assert_not_called()

    def test_network_policy_includes_remote_speech(self):
        with patch.object(policy, "_DENIED", frozenset({"network:request"})), patch.object(
                policy.config, "ALLOW_CLOUD_TTS", True):
            self.assertIsNotNone(policy.denial("reminder"))
            self.assertIsNone(policy.denial("system_mechanic"))
