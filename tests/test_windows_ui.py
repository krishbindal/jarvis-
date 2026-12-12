"""Exercise the uiautomation 2.0.29 public API contract with isolated controls."""
from contextlib import nullcontext
import sys
from threading import Event
import unittest
from unittest.mock import Mock, patch

from automation.executor import execute_automation_plan
from automation.planner import build_automation_plan
from brain.agent_planner import plan_steps
from core.action_registry import execute_action
from core.app import JarvisApp
from core.command_control import command_scope
from core.command_router import route_command
from core.context_state import ContextState
from executor.agent_tools import click_element, get_ui_tree
from executor.keyboard_focus import Window
from utils.events import EventBus
from tests.windows_ui_fixture import Control


class WindowsControlTests(unittest.TestCase):
    def setUp(self):
        self.button = Control("Save and Close", control_id="saveBtn")
        self.root = Control("Editor", Control("Panel", self.button))
        self.auto = Mock(spec=["UIAutomationInitializerInThread", "GetForegroundControl", "ControlFromHandle",
                               "PatternId", "ControlsAreSame"])
        self.auto.UIAutomationInitializerInThread.side_effect = nullcontext
        self.auto.PatternId.InvokePattern = 10000
        self.auto.ControlFromHandle.return_value = self.root
        self.auto.ControlsAreSame.side_effect = lambda a, b: a is b
        self.enterContext(patch.dict(sys.modules, uiautomation=self.auto))
        self.focus = Mock()
        self.focus.current.return_value = Window(23, 42)
        self.focus.describe.return_value = ("Editor", False)
        self.enterContext(patch("executor.windows_ui.keyboard_focus", return_value=nullcontext(self.focus)))
        self.enterContext(patch("executor.keyboard_focus.REFOCUS_TIMEOUT", 0))
        self.approve = self.enterContext(patch("core.action_policy.check_action", return_value=None))
        self.mouse = self.enterContext(patch("executor.agent_tools.get_desktop_input"))
        self.addCleanup(self.mouse.assert_not_called)

    def test_nested_control_uses_exact_id_and_one_approval(self):
        self.assertEqual(get_ui_tree()["output"][-1]["id"], "saveBtn")
        self.approve.reset_mock()
        result = execute_action("click_element", "saveBtn")
        self.assertEqual(result["status"], "submitted")
        self.button.pattern.Invoke.assert_called_once_with()
        self.approve.assert_called_once_with("click_element", {
            "Window": "Editor (0x17)", "Control": "ButtonControl Save and Close", "AutomationId": "saveBtn",
        })

    def test_worker_selects_named_control_offline_and_preserves_quoted_connector(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context, app._interactions, app._events = ContextState(), Mock(), EventBus()
        results = []
        app._events.subscribe("command_result", results.append)
        with (
            patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
            patch.object(app, "_run_agent_loop") as agent, patch.object(app, "_run_automation_flow") as planner,
        ):
            app._process_command_threaded({"text": 'Please click "Save and Close".'})
        self.assertEqual(results[-1]["status"], "submitted")
        agent.assert_not_called()
        planner.assert_not_called()
        self.button.pattern.Invoke.assert_called_once()

    def test_explicit_targets_use_same_handler_across_planners(self):
        for command in ('Click element saveBtn', 'Click the saveBtn button', 'Click "saveBtn"'):
            with self.subTest(command=command):
                self.assertEqual(route_command(command)["action"], "click_element")
                steps, _ = plan_steps(command, {})
                self.assertEqual((steps[0]["tool"], steps[0]["input"]), ("click_element", "saveBtn"))
                self.assertTrue(execute_automation_plan(build_automation_plan(command))["success"])
        self.assertEqual(self.button.pattern.Invoke.call_count, 3)
        self.assertNotEqual(route_command("How do I click the Save button?")["action"], "click_element")

    def test_denial_blocks_both_direct_and_registered_invocation(self):
        self.approve.return_value = {"success": False, "status": "approval_required"}
        self.assertFalse(click_element("saveBtn")["success"])
        self.assertFalse(execute_action("click_element", "saveBtn", {"approved": True})["success"])
        self.assertEqual(self.approve.call_count, 2)
        self.button.pattern.Invoke.assert_not_called()

    def test_ambiguous_or_unsupported_target_never_reaches_consent(self):
        self.button.sibling = Control("saveBtn")
        self.assertEqual(click_element("saveBtn")["status"], "ambiguous_target")
        self.button.sibling = None
        self.button.pattern = None
        self.assertEqual(click_element("saveBtn")["status"], "unavailable")
        self.assertEqual(click_element("")["status"], "invalid_target")
        self.approve.assert_not_called()

    def test_new_control_with_identical_metadata_after_consent_is_rejected(self):
        clone = Control(self.button.Name, control_id="saveBtn")
        self.approve.side_effect = lambda *_: setattr(self.root, "first", clone)
        self.assertEqual(click_element("saveBtn")["status"], "target_changed")
        self.button.pattern.Invoke.assert_not_called()
        clone.pattern.Invoke.assert_not_called()

    def test_changed_control_properties_or_window_block_invocation(self):
        for field, updated in (("Name", "Delete"), ("runtime_id", 9), ("IsEnabled", False),
                               ("IsOffscreen", True), ("IsPassword", True)):
            with self.subTest(field=field):
                old = getattr(self.button, field)
                self.approve.side_effect = lambda *_: setattr(self.button, field, updated)
                self.assertFalse(click_element("saveBtn")["success"])
                setattr(self.button, field, old)
        self.approve.side_effect = lambda *_: setattr(self.focus.current, "return_value", Window(23, 47))
        self.assertEqual(click_element("saveBtn")["status"], "focus_changed")
        self.button.pattern.Invoke.assert_not_called()

    def test_false_return_or_exception_cannot_cause_an_extra_click(self):
        for outcome in (False, None, OSError("ambiguous provider response")):
            with self.subTest(outcome=outcome):
                self.button.pattern.Invoke.reset_mock()
                self.button.pattern.Invoke.side_effect = [outcome]
                self.assertEqual(click_element("saveBtn")["status"], "unverified")
                self.button.pattern.Invoke.assert_called_once()

    def test_stop_at_last_check_aborts_invocation(self):
        stop = Event()
        def compare(*args):
            stop.set()
            return True
        self.auto.ControlsAreSame.side_effect = compare
        with command_scope(stop):
            self.assertEqual(click_element("saveBtn")["status"], "cancelled")
        self.button.pattern.Invoke.assert_not_called()

    def test_read_denial_precedes_tree_access(self):
        self.approve.return_value = {"success": False, "status": "approval_required"}
        self.assertFalse(execute_action("get_ui_tree")["success"])
        self.assertFalse(get_ui_tree()["success"])
        self.assertEqual(self.approve.call_count, 2)
        self.auto.ControlFromHandle.assert_not_called()

    def test_deep_duplicate_prevents_shallow_activation(self):
        duplicate = Control("saveBtn")
        for _ in range(10):
            duplicate = Control("Panel", duplicate)
        self.button.sibling = duplicate
        self.assertEqual(click_element("saveBtn")["status"], "ambiguous_target")
        self.approve.assert_not_called()

    def test_tree_skips_protected_subtrees_and_bounds_native_reads(self):
        secret = Control("protected", Control("nested text"))
        secret.IsPassword = True
        secret.GetFirstChildControl = Mock(side_effect=AssertionError("read protected control"))
        controls = [Control(str(i)) for i in range(300)]
        self.auto.ControlFromHandle.return_value = Control("Editor", secret, *controls)
        controls[80].GetNextSiblingControl = Mock(side_effect=AssertionError("unbounded walk"))
        result = get_ui_tree()
        self.assertEqual(len(result["output"]), 79)
        self.assertNotIn("protected", str(result))
        secret.GetFirstChildControl.assert_not_called()
        controls[80].GetNextSiblingControl.assert_not_called()

    def test_incomplete_search_never_accepts_first_match(self):
        self.root.first = Control("Panel", self.button, *(Control(str(i)) for i in range(300)))
        self.assertEqual(click_element("saveBtn")["status"], "search_limit")
        self.approve.assert_not_called()
