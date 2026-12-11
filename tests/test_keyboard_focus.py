"""Verify destination selection, consent, focus loss and input evidence."""
from contextlib import nullcontext
import os
import sys
import threading
import unittest
from unittest.mock import Mock, patch

from automation.executor import _execute_step
from automation.plan import AutomationStep
from core.command_control import command_scope
from executor.agent_tools import press_key, type_text
from executor.keyboard_focus import Window, WindowsFocus


class KeyboardFocusTests(unittest.TestCase):
    def setUp(self):
        self.first = Window(12, 4)
        self.second = Window(17, 6)
        self.focus = Mock()
        self.focus.current.return_value = self.first
        self.focus.describe.return_value = ("Editor", False)
        self.enterContext(patch("executor.agent_tools.keyboard_focus", return_value=nullcontext(self.focus)))
        self.keys = self.enterContext(patch("executor.agent_tools.get_desktop_input"))
        self.keys.return_value.platformModule.keyboardMapping = {"ctrl": 37, "a": 38, "s": 39, "+": 21, "x": 53}
        self.approval = self.enterContext(patch("core.action_policy.check_action", return_value=None))
        self.enterContext(patch("executor.keyboard_focus.REFOCUS_TIMEOUT", 0))

    def test_automation_does_not_type_into_a_different_window_after_confirmation(self):
        def approve(*args):
            self.focus.current.return_value = self.second
        self.approval.side_effect = approve
        result = _execute_step(AutomationStep(action="type", target="ABC"))
        self.approval.assert_called_once_with("automation:type", {"Window": "Editor (0xc)", "Text": "ABC"})
        self.keys.assert_not_called()
        self.assertEqual((result["status"], result["characters_sent"]), ("focus_changed", 0))

    def test_missing_destination_prevents_approval_and_keyboard_access(self):
        self.focus.current.return_value = None
        self.assertEqual(type_text("ABC")["status"], "focus_unavailable")
        self.approval.assert_not_called()
        self.keys.assert_not_called()

    def test_assistant_window_requires_an_external_selection_before_approval(self):
        self.focus.current.side_effect = [self.first, self.second, self.second, self.second]
        self.focus.describe.side_effect = [("JARVIS", True), ("Notes", False)]
        with patch("core.action_policy.ActionApprovalManager.prompt_for_keyboard_window", return_value=True) as prompt:
            result = type_text("A")
        prompt.assert_called_once()
        self.assertTrue(result["success"])
        self.approval.assert_called_once_with("automation:type", {"Window": "Notes (0x11)", "Text": "A"})

    def test_stop_while_waiting_for_user_selection_never_requests_approval(self):
        stop = threading.Event()
        self.focus.describe.return_value = ("JARVIS", True)
        def stop_on_prompt():
            stop.set()
            return True

        with command_scope(stop), patch("core.action_policy.ActionApprovalManager.prompt_for_keyboard_window",
                                        side_effect=stop_on_prompt):
            result = type_text("ABC")
        self.assertEqual(result["status"], "cancelled")
        self.approval.assert_not_called()
        self.keys.assert_not_called()

    def test_loss_of_observation_mid_write_preserves_partial_count(self):
        self.focus.current.side_effect = [self.first, self.first, self.first, OSError("window destroyed")]
        result = type_text("ABC")
        self.assertEqual((result["status"], result["characters_sent"]), ("focus_unavailable", 1))
        self.keys.return_value.press.assert_called_once_with("A", _pause=False)

    def test_keyboard_failure_does_not_report_zero_after_partial_dispatch(self):
        self.keys.return_value.press.side_effect = [None, RuntimeError("backend unavailable")]
        result = type_text("ABC")
        self.assertEqual((result["status"], result["characters_sent"]), ("error", 1))
        self.assertFalse(result["success"])

    def test_malformed_or_unmapped_shortcut_cannot_partially_dispatch(self):
        for invalid in ("", "ctrl+", "+x", "x++missing"):
            with self.subTest(invalid=invalid):
                self.assertEqual(press_key(invalid)["status"], "invalid_shortcut")
        self.approval.assert_not_called()
        keyboard = self.keys.return_value
        self.assertEqual(press_key("x+missing")["status"], "unsupported_key")
        keyboard.keyDown.assert_not_called()
        keyboard.keyUp.assert_not_called()

    def test_zero_keycode_and_windows_failure_sentinels_refuse_the_whole_chord(self):
        keyboard = self.keys.return_value
        for code in (0, -1, 65535, 4294967295):
            with self.subTest(keycode=code):
                keyboard.platformModule.keyboardMapping["f24"] = code
                self.assertEqual(press_key("x+f24")["status"], "unsupported_key")
                keyboard.keyDown.assert_not_called()

    def test_shortcut_releases_modifier_if_focus_changes_mid_chord(self):
        keyboard = self.keys.return_value
        keyboard.keyDown.side_effect = lambda *args, **kwargs: setattr(self.focus.current, "return_value", self.second)
        result = press_key("Control+A")
        self.approval.assert_called_once_with("automation:press_key", {"Window": "Editor (0xc)", "Shortcut": "ctrl+a"})
        self.assertEqual(result["status"], "focus_changed")
        keyboard.keyDown.assert_called_once_with("ctrl", _pause=False)
        keyboard.keyUp.assert_called_once_with("ctrl", _pause=False)

    def test_shortcut_attempts_all_releases_on_backend_failure(self):
        keyboard = self.keys.return_value
        keyboard.keyDown.side_effect = [None, RuntimeError("partial key event")]
        keyboard.keyUp.side_effect = [RuntimeError("release failed"), None]
        result = press_key("ctrl++")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "release_unverified")
        self.assertEqual([c.args for c in keyboard.keyUp.call_args_list], [("+",), ("ctrl",)])

    def test_shortcut_stop_after_modifier_releases_it_and_skips_last_key(self):
        stop = threading.Event()
        keyboard = self.keys.return_value
        keyboard.keyDown.side_effect = lambda *args, **kwargs: stop.set()
        with command_scope(stop):
            result = press_key("ctrl+s")
        self.assertEqual(result["status"], "cancelled")
        keyboard.keyDown.assert_called_once_with("ctrl", _pause=False)
        keyboard.keyUp.assert_called_once_with("ctrl", _pause=False)

    def test_win32_identity_requires_window_and_process(self):
        gui, process = Mock(), Mock()
        with patch.dict(sys.modules, {"win32gui": gui, "win32process": process}):
            gui.GetForegroundWindow.side_effect = [0, 12, 12]
            process.GetWindowThreadProcessId.side_effect = [(1, 0), (1, os.getpid())]
            reader = WindowsFocus()
            self.assertIsNone(reader.current())
            self.assertIsNone(reader.current())
            self.assertEqual(reader.current(), Window(12, os.getpid()))
            with patch("utils.system_context.get_active_process_name", return_value="JARVIS"):
                self.assertEqual(reader.describe(Window(12, os.getpid())), ("JARVIS", True))
