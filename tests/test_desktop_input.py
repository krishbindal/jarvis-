"""Desktop input is optional during startup and resolved per action."""
import sys
import unittest
from unittest.mock import Mock, patch

from executor import agent_tools, desktop_input
from tests.keyboard_fixture import stable_keyboard_focus


class DesktopInputTests(unittest.TestCase):
    def test_missing_foreground_evidence_is_unavailable(self):
        with patch.object(agent_tools, "get_foreground_observation", return_value=("Unknown", "Unknown")):
            self.assertFalse(agent_tools.get_active_app()["success"])

    def test_foreground_window_only_is_reported(self):
        with patch.object(agent_tools, "get_foreground_observation", return_value=("Editor", "Unknown")):
            result = agent_tools.get_active_app()
        self.assertTrue(result["success"])
        self.assertEqual(result["output"]["window"], "Editor")
        self.assertIn("process name is unavailable", result["message"])

    def test_foreground_answer_names_the_observed_process_without_reading_the_title_aloud(self):
        with patch.object(agent_tools, "get_foreground_observation", return_value=("Private notes.txt", "notepad.exe")):
            result = agent_tools.get_active_app()
        self.assertIn("notepad.exe", result["message"])
        self.assertNotIn("Private notes", result["message"])

    def test_win32_title_and_process_share_one_handle_and_missing_window_is_unknown(self):
        from utils import system_context as system
        with (
            patch.object(system, "_WIN32_AVAILABLE", True),
            patch.object(system, "win32gui") as gui, patch.object(system, "win32process") as process,
            patch.object(system, "psutil") as psutil,
        ):
            gui.GetForegroundWindow.side_effect = [17, 0]
            gui.GetWindowText.return_value = "Notes"
            process.GetWindowThreadProcessId.return_value = (1, 42)
            psutil.Process.return_value.name.return_value = "notepad.exe"
            self.assertEqual(system.get_foreground_observation(), ("Notes", "notepad.exe"))
            gui.GetWindowText.assert_called_once_with(17)
            process.GetWindowThreadProcessId.assert_called_once_with(17)
            self.assertEqual(system.get_foreground_observation(), ("Unknown", "Unknown"))
            self.assertEqual(gui.GetForegroundWindow.call_count, 2)

    def test_headless_linux_does_not_probe_the_backend(self):
        with (
            patch.object(desktop_input.sys, "platform", "linux"),
            patch.dict(desktop_input.os.environ, {"DISPLAY": ""}),
            patch.dict(sys.modules, {"pyautogui": None}),
        ):
            response = agent_tools.scroll(-100)
        self.assertFalse(response["success"])
        self.assertIn("X11 display", response["message"])

    def test_available_backend_receives_input(self):
        backend = Mock()
        backend.platformModule.keyboardMapping = {"ctrl": 37, "s": 39}
        with (
            stable_keyboard_focus(), patch("core.action_policy.check_action", return_value=None),
            patch.dict(sys.modules, {"pyautogui": backend}),
            patch.dict(desktop_input.os.environ, {"DISPLAY": ":1"}),
        ):
            response = agent_tools.press_key("ctrl+s")
        self.assertTrue(response["success"])
        self.assertEqual([c.args for c in backend.keyDown.call_args_list], [("ctrl",), ("s",)])
        self.assertEqual([c.args for c in backend.keyUp.call_args_list], [("s",), ("ctrl",)])
