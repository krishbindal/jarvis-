"""Pointer approval belongs to one observed destination."""
from contextlib import nullcontext
import sys
import threading
import unittest
from unittest.mock import Mock, patch

from core.command_control import command_scope
from executor.agent_tools import click
from executor.keyboard_focus import PointerTarget, Window, WindowsFocus


class PointerInputTests(unittest.TestCase):
    def setUp(self):
        self.focus = Mock()
        self.target = PointerTarget(Window(13, 8), 10, 20)
        self.focus.at_point.return_value = self.target
        self.focus.describe.return_value = ("Editor", False)
        self.enterContext(patch("executor.agent_tools.keyboard_focus", return_value=nullcontext(self.focus)))
        self.mouse = self.enterContext(patch("executor.agent_tools.get_desktop_input")).return_value
        self.mouse.position.return_value = (110, 120)
        self.approve = self.enterContext(patch("core.action_policy.check_action", return_value=None))

    def test_no_target_or_own_window_cannot_request_consent(self):
        self.focus.at_point.side_effect = [None, self.target]
        self.focus.describe.return_value = ("JARVIS", True)
        for _ in range(2):
            self.assertEqual(click()["status"], "target_unavailable")
        self.approve.assert_not_called()
        self.mouse.click.assert_not_called()

    def test_changed_window_process_or_relative_location_prevents_dispatch(self):
        for changed in (None, PointerTarget(Window(13, 9), 10, 20), PointerTarget(Window(13, 8), 10, 25)):
            self.focus.at_point.side_effect = [self.target, changed]
            self.assertEqual(click()["status"], "target_changed")
        self.mouse.moveTo.assert_not_called()
        self.mouse.click.assert_not_called()

    def test_hover_and_cursor_changes_after_approval_abort(self):
        self.focus.at_point.side_effect = [self.target, self.target, None, self.target, self.target]
        self.assertEqual(click()["status"], "target_changed")
        self.mouse.position.side_effect = [(110, 120), (210, 120)]
        self.assertEqual(click()["status"], "target_changed")
        self.mouse.click.assert_not_called()

    def test_stop_while_restoring_cursor(self):
        stop = threading.Event()
        self.mouse.moveTo.side_effect = lambda *args: stop.set()
        with command_scope(stop):
            self.assertEqual(click()["status"], "cancelled")
        self.mouse.click.assert_not_called()

    def test_windows_uses_hit_window_pid_and_client_position(self):
        gui, process = Mock(), Mock()
        gui.WindowFromPoint.return_value = 13
        gui.ScreenToClient.return_value = (10, 20)
        process.GetWindowThreadProcessId.return_value = (17, 8)
        with patch.dict(sys.modules, win32gui=gui, win32process=process):
            self.assertEqual(WindowsFocus().at_point(110, 120), self.target)
        gui.ScreenToClient.assert_called_once_with(13, (110, 120))
