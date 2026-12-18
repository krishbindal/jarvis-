"""Instagram must distinguish an accepted launch from an actual loaded profile."""
import unittest
from unittest.mock import patch

from skills import instagram_skill as skill


class InstagramLaunchTests(unittest.TestCase):
    def setUp(self):
        self.ask = self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=True))

    def test_command_prefix_is_not_part_of_username(self):
        self.assertEqual(skill._parse_username("open instagram for @example.user"), "example.user")
        self.assertEqual(skill._parse_username("instagram"), "")
        self.assertIsNone(skill._parse_username("instagram for /sensitive/path"))

    def test_uppercase_dashboard_command_never_uses_store_protocol(self):
        from automation.planner import build_automation_plan
        from automation.executor import execute_automation_plan
        from core.context_state import ContextState
        context = ContextState()
        with (patch("executor.system_executor.IS_WINDOWS", False),
              patch("executor.system_executor._native_open") as native,
              patch("os.startfile", create=True) as shell,
              patch("webbrowser.open", return_value=True) as browser):
            result = execute_automation_plan(build_automation_plan("OPEN INSTAGRAM", {}), context)
        self.assertEqual(result["status"], "browser_open_requested", result)
        self.assertIn("Check the tab", result["message"])
        self.assertIsNone(context.current_app)
        self.ask.assert_called_once()
        native.assert_not_called()
        shell.assert_not_called()
        browser.assert_called_once_with("https://www.instagram.com/")

    def test_browser_error_is_a_failure(self):
        with patch("webbrowser.open", side_effect=skill.webbrowser.Error("unavailable")):
            self.assertEqual(skill.execute("instagram website")["status"], "open_failed")

    def test_browser_false_is_a_failure(self):
        with (
            patch("os.startfile", create=True, side_effect=OSError("missing app")),
            patch.object(skill.webbrowser, "open", return_value=False) as browser,
        ):
            result = skill.execute("open instagram for example")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "open_failed")
        browser.assert_called_once_with("https://www.instagram.com/example/")

    def test_browser_accepted_is_only_launch_request(self):
        with (
            patch("os.startfile", create=True, side_effect=OSError("missing app")),
            patch.object(skill.webbrowser, "open", return_value=True),
        ):
            result = skill.execute("insta @example.user")
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "browser_open_requested")
        self.assertIn("not verified", result["message"])

    def test_invalid_username_refused_before_browser_or_os(self):
        with (
            patch("os.startfile", create=True) as native,
            patch.object(skill.webbrowser, "open") as browser,
        ):
            result = skill.execute("instagram for ../../evil")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "invalid_username")
        native.assert_not_called()
        browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
