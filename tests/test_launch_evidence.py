"""Windows foreground evidence with controlled Win32 process and window responses."""
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
import sys

from automation.executor import execute_automation_plan
from automation.plan import AutomationPlan, AutomationStep
from core.app import JarvisApp
from core.context_state import ContextState
from core.command_control import command_scope
from executor import launch_evidence as evidence
from executor.keyboard_focus import Window
from utils.events import EventBus

APP_ID = "Example.Instagram_0123456789abc!App"


class LaunchEvidenceTests(TestCase):
    def setUp(self):
        self.gui = Mock()
        self.gui.IsIconic.return_value = False
        self.gui.IsWindowVisible.return_value = True
        self.enterContext(patch.dict(sys.modules, win32gui=self.gui))
        self.enterContext(patch.object(evidence, "sys", Mock(platform="win32")))
        self.clock = self.enterContext(patch.object(evidence, "time"))
        self.clock.monotonic.return_value = 0
        self.focus = self.enterContext(patch.object(evidence.WindowsFocus, "current", return_value=Window(7, 25)))
        self.identity = self.enterContext(patch.object(evidence, "_package_id", return_value=APP_ID))

    def launch(self):
        return evidence.launch_result("Instagram", package_id=APP_ID)

    def test_matching_id_twice_then_foreground_may_be_used_as_context(self):
        self.identity.side_effect = [None, APP_ID, APP_ID]
        plan = AutomationPlan("launch", [AutomationStep("open_app", "Instagram")])
        ctx = ContextState()
        with patch("automation.executor.agent_tools.open_app", return_value=self.launch()):
            observed = execute_automation_plan(plan, ctx)
        self.assertEqual(observed["status"], "app_window_observed")
        self.assertEqual(ctx.current_app, "instagram")
        self.assertEqual(self.clock.sleep.call_count, 2)
        self.gui.GetWindowText.assert_not_called()

    def test_ambiguous_visibility_or_process_only_reports_request(self):
        for missing in ("minimized", "invisible", "unrelated", "denied", "unstable"):
            with self.subTest(missing):
                self.gui.IsIconic.return_value = missing == "minimized"
                self.gui.IsWindowVisible.return_value = missing != "invisible"
                self.identity.return_value = "other" if missing == "unrelated" else APP_ID
                self.identity.side_effect = OSError("inaccessible") if missing == "denied" else None
                if missing == "unstable":
                    self.focus.side_effect = [Window(7, 25), Window(8, 25)] * 21
                self.assertEqual(self.launch()["status"], "app_launch_requested")
                self.assertLessEqual(self.clock.sleep.call_count, 21)
                self.clock.sleep.reset_mock()

    def test_executable_requires_full_path_match(self):
        path = r"C:\Windows\System32\notepad.exe"
        with patch("psutil.Process") as process:
            process.return_value.exe.return_value = r"C:\Temp\notepad.exe"
            self.assertEqual(evidence.launch_result("notepad", executable=path)["status"], "app_launch_requested")
            process.return_value.exe.return_value = path.upper()
            self.assertEqual(evidence.launch_result("notepad", executable=path)["status"], "app_window_observed")

    def test_stop_and_deadline_prevent_late_success(self):
        stop = Event()
        self.clock.sleep.side_effect = lambda _: stop.set()
        with command_scope(stop):
            self.assertEqual(self.launch()["status"], "cancelled")
        self.clock.monotonic.side_effect = [0, 0.1, 1.6]
        self.assertEqual(self.launch()["status"], "app_launch_requested")

    def test_unverified_launch_blocks_input_and_invalidates_previous_app(self):
        pending = evidence.launch_result("Instagram")
        steps = [AutomationStep("open_app", "Instagram"), AutomationStep("type", "private")]
        ctx = ContextState()
        ctx.update_after_action("open_app", "notepad", {}, {"success": True})
        with patch("automation.executor._execute_step", return_value=pending) as run:
            result = execute_automation_plan(AutomationPlan("post", steps), ctx)
            self.assertEqual(result["status"], "partial")
            self.assertIn("foreground", result["message"])
            self.assertFalse(ctx.has_active_context())
            run.assert_called_once()
        app = JarvisApp.__new__(JarvisApp)
        app._context, app._events = ctx, EventBus()
        with patch("core.app.execute_action", return_value=pending), patch.object(app, "_execute_tool_step") as key:
            result, _ = app._execute_multi_step([s.to_dict() for s in steps], "open instagram then type private", {})
            self.assertEqual(result["status"], "partial")
            key.assert_not_called()


class PackageApiTests(TestCase):
    def test_limited_handle_is_closed_even_when_query_fails(self):
        kernel = Mock()
        kernel.OpenProcess.return_value = 2**34
        with patch.object(evidence.ctypes, "WinDLL", return_value=kernel, create=True):
            kernel.GetApplicationUserModelId.return_value = 1
            self.assertIsNone(evidence._package_id(56))
            kernel.OpenProcess.assert_called_once_with(0x1000, False, 56)
            kernel.CloseHandle.assert_called_once_with(2**34)
            def read(handle, size, buffer):
                buffer.value = APP_ID
                return 0
            kernel.GetApplicationUserModelId.side_effect = read
            self.assertEqual(evidence._package_id(56), APP_ID)
            self.assertEqual(kernel.CloseHandle.call_count, 2)
