"""Verify the real dashboard routing path with synthetic browser installations."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from automation.planner import build_automation_plan
from core import action_registry, command_router
from core.app import JarvisApp
from core.app_names import BROWSER_APPS
from core.command_control import command_scope
from core.context_state import ContextState
from executor.browser_apps import windows_browser_path
from utils.events import EventBus


class BrowserChoiceTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {
            key: str(self.folder) for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
        }))
        self.enterContext(patch.object(action_registry, "IS_WINDOWS", True))
        self.approve = self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=True))
        self.native = self.enterContext(patch.object(action_registry, "_native_open"))
        self.launch = self.enterContext(patch.object(action_registry.subprocess, "Popen"))
        self.default = self.enterContext(patch.object(action_registry.webbrowser, "open"))
        self.enterContext(patch("core.app.save_interaction"))
        self.enterContext(patch("core.app.learn_from_interaction"))
        self.app = JarvisApp.__new__(JarvisApp)
        self.app._context, self.app._interactions = ContextState(), Mock()
        self.app._events, self.app._db = EventBus(), Mock()
        self.replies = []
        self.app._events.subscribe("command_result", self.replies.append)

    def send(self, command):
        before = len(self.replies)
        with patch("automation.planner._call_provider") as provider:
            self.app._process_command_threaded({"text": command, "source": "text"})
            provider.assert_not_called()
        self.assertEqual(len(self.replies), before + 1)
        return self.replies[-1]

    def install(self, relative):
        executable = self.folder / relative
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.touch()
        return executable

    def test_named_website_uses_requested_browser_and_reuses_it(self):
        chrome = str(self.install("Google/Chrome/Application/chrome.exe"))
        result = self.send("Open GitHub in Google Chrome")
        self.assertEqual(result["status"], "browser_open_requested", result)
        self.launch.assert_called_once_with([chrome, "https://www.github.com"])
        self.assertEqual(self.app._context.current_app, "chrome")
        self.launch.reset_mock()
        url = "https://example.org/MapLe?A=Please#Top"
        self.assertTrue(self.send("open " + url)["success"])
        self.launch.assert_called_once_with([chrome, url])
        self.native.assert_not_called()
        self.default.assert_not_called()

    def test_missing_browser_cannot_switch_to_edge_or_advance_the_plan(self):
        self.install("Microsoft/Edge/Application/msedge.exe")
        with patch("automation.executor.agent_tools.open_app") as next_action:
            result = self.send("open GitHub in Chrome then open notepad")
            self.assertFalse(result["success"])
            self.assertEqual(len(result["steps"]), 1)
            self.assertEqual(result["steps"][0]["status"], "open_failed")
            next_action.assert_not_called()
        self.assertFalse(self.app._context.has_active_context())
        self.launch.assert_not_called()
        self.default.assert_not_called()
        self.native.assert_not_called()

    def test_named_browser_launch_failure_is_final(self):
        self.install("Mozilla Firefox/firefox.exe")
        self.launch.side_effect = OSError("sensitive path")
        result = self.send("Open https://example.org/Guide in Firefox")
        self.assertFalse(result["success"])
        self.assertNotIn("sensitive path", str(result))
        self.launch.assert_called_once()
        self.native.assert_not_called()
        self.default.assert_not_called()

    def test_windows_browser_consent_is_bound_to_destination_and_binary(self):
        chrome = self.install("Google/Chrome/Application/chrome.exe")
        url = "https://example.org/Docs?part=1"
        self.approve.return_value = False
        result = action_registry.execute_action("open_url", url, {"app": "chrome"})
        self.assertEqual(result["status"], "approval_required")
        self.approve.assert_called_once_with("open_executable", {"Browser": str(chrome), "Destination": url})

        def replace(*args):
            chrome.write_text("replacement")
            return True
        self.approve.side_effect = replace
        result = action_registry.execute_action("open_url", url, {"app": "chrome"})
        self.assertEqual(result["status"], "target_changed")
        self.native.assert_not_called()
        self.launch.assert_not_called()
        self.default.assert_not_called()

    def test_invalid_browser_cannot_run_a_program_or_fall_back(self):
        for name in ("powershell", "code", "custom.exe", ["chrome"]):
            result = action_registry.execute_action("open_url", "https://example.org", {"app": name})
            self.assertFalse(result["success"])
        self.native.assert_not_called()
        self.launch.assert_not_called()
        self.default.assert_not_called()

    def test_browser_installation_lookup_and_stop_before_dispatch(self):
        for browser in BROWSER_APPS:
            self.assertIsNone(windows_browser_path(browser))
        stop = threading.Event()
        def resolve(name):
            stop.set()
            return self.folder / "browser.exe"
        with command_scope(stop), patch.object(action_registry, "windows_browser_path", side_effect=resolve):
            result = action_registry.execute_action("open_dynamic", "https://example.org", {"app": "edge"})
        self.assertEqual(result["status"], "cancelled")
        self.launch.assert_not_called()
        self.native.assert_not_called()

    def test_website_without_browser_and_windows_folder_take_separate_routes(self):
        self.assertEqual(self.send("Open YouTube")["status"], "browser_open_requested")
        self.native.assert_called_once_with("https://www.youtube.com")
        self.native.reset_mock()
        with patch.dict(command_router._FOLDER_MAP, {"downloads": str(self.folder)}), \
                patch.object(command_router.route_cache, "get", return_value=None), \
                patch.object(command_router.route_cache, "put"):
            self.assertTrue(self.send("Open Downloads")["success"])
            self.native.assert_called_once_with(str(self.folder))
        self.launch.assert_not_called()

    def test_app_intents_and_browser_context(self):
        switched = build_automation_plan("Open Chrome then open GitHub in Firefox then search maple trees")
        self.assertEqual([step.app for step in switched.steps], ["chrome", "firefox", "firefox"])
        for name in ("Instagram", "Spotify", "WhatsApp", "Netflix"):
            self.assertEqual(build_automation_plan("open " + name).steps[0].action, "open_app")
        for name, expected in (("Edge", "msedge"), ("Google Chrome", "chrome"), ("Notepad", "")):
            plan = build_automation_plan(f"Open {name} then search maple trees")
            self.assertEqual(plan.steps[1].app, expected)
