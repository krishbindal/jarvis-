"""Use real temporary files and simulated Windows launch APIs."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from automation.planner import build_automation_plan
from core import action_registry as registry
from core.command_control import command_scope
from core.command_router import route_command
from core.target_safety import inspect_open_target
from executor import agent_tools, system_executor as system


class WindowsLaunchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(system, "IS_WINDOWS", True))
        self.enterContext(patch.object(system, "open_registered_app", return_value=None))
        self.enterContext(patch.object(system, "_program_directories", return_value=[self.root]))
        self.enterContext(patch.object(system, "_windows_system_directory", return_value=self.root))
        self.browser_path = self.enterContext(patch.object(system, "windows_browser_path", return_value=None))
        self.open = self.enterContext(patch.object(system, "_native_open"))
        self.approve = self.enterContext(patch("core.target_safety.check_action", return_value=None))

    def link(self, name):
        path = self.root / (name + ".lnk")
        path.parent.mkdir(exist_ok=True)
        path.write_text("fixture")
        return path

    def test_unknown_typo_or_partial_name_does_not_launch(self):
        self.link("Photo Editor")
        for name in ["photo editr", "photo", "nonexistent"]:
            result = registry.execute_action("open_app", name)
            self.assertEqual(result["status"], "clarification_required")
        self.open.assert_not_called()
        self.approve.assert_not_called()

    def test_duplicate_names_never_choose_the_first_or_last(self):
        self.link("personal/Photo Editor")
        self.link("shared/photo editor")
        self.assertEqual(system.open_app("Photo Editor")["status"], "clarification_required")
        self.open.assert_not_called()

    def test_resolved_shortcut_needs_one_confirmation_and_respects_stop(self):
        path = self.link("Microsoft Edge")
        self.approve.return_value = {"success": False, "status": "approval_required"}
        self.assertFalse(agent_tools.open_app("edge")["success"])
        self.approve.assert_called_once_with("open_executable", str(path))
        self.open.assert_not_called()
        self.approve.return_value = None
        stopped = threading.Event()
        self.approve.side_effect = lambda *_: stopped.set()
        with command_scope(stopped):
            self.assertEqual(system.open_app("msedge")["status"], "cancelled")
        self.open.assert_not_called()
        self.approve.side_effect = None
        result = registry.execute_action("open_app", "edge")
        self.assertEqual(result["status"], "app_launch_requested")
        self.assertEqual(result["app_used"], "msedge")
        self.open.assert_called_once_with(str(path))

    def test_installed_browser_can_continue_after_observation_and_never_retries_a_denial(self):
        self.link("Google Chrome")
        browser = self.root / "chrome.exe"
        browser.touch()
        self.browser_path.return_value = browser
        self.approve.return_value = {"success": False, "status": "approval_required"}
        self.assertEqual(system.open_app("chrome")["status"], "approval_required")
        self.approve.assert_called_once_with("open_executable", str(browser))
        self.open.assert_not_called()
        self.approve.return_value = None
        with patch.object(system, "launch_result", return_value={"status": "app_window_observed"}) as observe:
            self.assertEqual(system.open_app("Google Chrome")["status"], "app_window_observed")
            observe.assert_called_once_with("chrome", executable=browser)
        self.open.assert_called_once_with(str(browser))
        self.open.reset_mock()
        def replace(*_):
            browser.write_bytes(b"changed")
        self.approve.side_effect = replace
        self.assertEqual(system.open_app("chrome")["status"], "target_changed")
        self.open.assert_not_called()

    def test_replaced_shortcut_and_launch_failure_never_fall_back(self):
        path = self.link("Photo Editor")
        def change_shortcut(*_):
            path.write_text("changed target")
        self.approve.side_effect = change_shortcut
        self.assertEqual(system.open_app("Photo Editor")["status"], "target_changed")
        self.open.assert_not_called()
        self.approve.side_effect = None
        self.open.side_effect = OSError("private details")
        result = system.open_app("Photo Editor")
        self.assertFalse(result["success"])
        self.assertNotIn("private details", str(result))
        self.open.assert_called_once_with(str(path))

    def test_builtin_uses_system_directory_even_with_a_shadow_shortcut(self):
        self.link("Calculator")
        trusted = self.root / "calc.exe"
        trusted.touch()
        self.assertTrue(system.open_app("calculator")["success"])
        self.open.assert_called_once_with(str(trusted))
        self.approve.assert_not_called()

    def test_network_paths_and_alternate_streams_rejected_before_inspection(self):
        for target in (r"\\server\share\file.txt", "//server/share/x", "C:/Temp/report:stream.txt"):
            self.assertFalse(inspect_open_target(target, "file")[0])
            self.assertFalse(system.open_app(target)["success"])
            self.assertFalse(registry.execute_action("open_folder", target)["success"])
        self.open.assert_not_called()

    def test_preserve_literal_path_and_never_run_a_script_as_editor_fallback(self):
        script = self.root / "Jarvis  and Please.py"
        script.write_text("fixture")
        text = f'Open "{script}" in VS Code'
        step = route_command(text)
        self.assertEqual(step["action"], "open_dynamic")
        self.assertEqual(step["target"], str(script))
        self.assertEqual(step["extra"], {"resolved_type": "file", "app": "code"})
        with (
            patch("automation.planner._call_provider") as provider,
            patch.object(registry, "_native_open") as native,
            patch.object(registry, "_code_executable", return_value="editor"),
            patch.object(registry.subprocess, "Popen", side_effect=OSError) as editor,
        ):
            self.assertFalse(build_automation_plan(text).steps)
            provider.assert_not_called()
            result = registry.execute_action(step["action"], step["target"], step["extra"])
            self.assertFalse(result["success"])
            editor.assert_called_once_with(["editor", str(script)])
            native.assert_not_called()

    def test_windows_path_with_domain_like_directory_is_never_a_url(self):
        path = r"C:\Work\example.com\Annual  Report.pdf"
        step = route_command("Open " + path)
        self.assertEqual(step["target"], path)
        self.assertEqual(step["extra"], {"resolved_type": "file"})
