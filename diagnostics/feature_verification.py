"""Isolated feature checks. Run with python -m diagnostics.feature_verification."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class FeatureChecks(unittest.TestCase):
    def test_autostart_in_disposable_profile(self):
        from utils.startup import disable_autostart, enable_autostart
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, APPDATA=folder):
            self.assertTrue(enable_autostart())
            scripts = list(Path(folder).rglob("*JarvisCopilot.bat"))
            self.assertEqual(len(scripts), 1)
            self.assertIn("main.py", scripts[0].read_text())
            self.assertTrue(disable_autostart())
            self.assertFalse(scripts[0].exists())

    def test_only_registered_skills_are_available(self):
        import skills
        from core.skill_policy import BUNDLED
        self.assertEqual(skills.available_names(), set(BUNDLED))
        result = skills.execute_skill("unregistered_probe", "fixture")
        self.assertEqual(result["status"], "skill_blocked")

    def test_monitor_starts_and_stops(self):
        from triggers.system_monitor import SystemMonitor
        from utils.events import EventBus
        monitor = SystemMonitor(EventBus(), interval_sec=0.05)
        with patch.object(monitor, "_check_app_health"), patch.object(monitor, "_check_disk_health"), patch.object(
                monitor, "_check_ram_offender"):
            monitor.start()
            try:
                self.assertTrue(monitor._thread.is_alive())
            finally:
                monitor.stop()
            self.assertFalse(monitor._thread.is_alive())

    def test_denied_webhook_does_not_submit(self):
        from skills.automation_agent import execute
        with patch("config.N8N_WEBHOOK_URL", "https://example.org/hook"), patch(
                "core.action_policy.ActionApprovalManager.request", return_value=False), patch(
                "executor.n8n_executor.requests.post") as send:
            result = execute("test event")
            self.assertFalse(result["success"])
            self.assertIn(result["status"], {"approval_required", "skill_blocked"})
            send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
