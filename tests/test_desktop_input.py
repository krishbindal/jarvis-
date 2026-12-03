"""Desktop input is optional during startup and resolved per action."""
import sys
import unittest
from unittest.mock import Mock, patch

from executor import agent_tools, desktop_input


class DesktopInputTests(unittest.TestCase):
    def test_missing_foreground_evidence_is_unavailable(self):
        with (
            patch.object(agent_tools, "get_active_process_name", return_value="Unknown"),
            patch.object(agent_tools, "get_active_window_title", return_value="Unknown"),
        ):
            self.assertFalse(agent_tools.get_active_app()["success"])

    def test_foreground_window_only_is_reported(self):
        with (
            patch.object(agent_tools, "get_active_process_name", return_value="Unknown"),
            patch.object(agent_tools, "get_active_window_title", return_value="Editor"),
        ):
            result = agent_tools.get_active_app()
        self.assertTrue(result["success"])
        self.assertEqual(result["output"]["window"], "Editor")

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
        with (
            patch.dict(sys.modules, {"pyautogui": backend}),
            patch.dict(desktop_input.os.environ, {"DISPLAY": ":1"}),
        ):
            response = agent_tools.press_key("ctrl+s")
        self.assertTrue(response["success"])
        backend.hotkey.assert_called_once_with("ctrl", "s")
