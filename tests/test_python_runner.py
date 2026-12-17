"""Security regression tests for opt-in Python subprocesses."""
import os
import threading
import unittest
from core.command_control import command_scope
from unittest.mock import patch

from executor.python_runner import _child_environment, run_python_code


class PythonRunnerTests(unittest.TestCase):
    def test_disabled_by_default(self):
        with patch("config.ALLOW_CODE_EXECUTION", False):
            result = run_python_code("print('do not run')")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "disabled")

    def test_secrets_not_inherited(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "fake-key", "EMAIL_PASS": "fake-password"}):
            child = _child_environment()
            self.assertNotIn("GROQ_API_KEY", child)
            self.assertNotIn("EMAIL_PASS", child)
            with patch("config.ALLOW_CODE_EXECUTION", True), patch(
                "core.action_policy.ActionApprovalManager.request", return_value=True
            ):
                result = run_python_code(
                    "import os; print(os.getenv('GROQ_API_KEY', 'MISSING'))"
                )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["output"], "MISSING")

    def test_direct_runner_refuses_without_ui_even_when_enabled(self):
        with patch("config.ALLOW_CODE_EXECUTION", True), patch("subprocess.Popen") as launch:
            self.assertEqual(run_python_code("print('test')")["status"], "approval_required")
            launch.assert_not_called()

    def test_hidden_controls_and_encoding_overrides_are_not_reviewable(self):
        with patch("config.ALLOW_CODE_EXECUTION", True), patch("core.action_policy.ActionApprovalManager.request") as ask:
            for code in ("# coding: latin-1\nprint(3)", "# line\n# coding=utf-7\n", "print(1) # \u202e", "x\x00", "   "):
                self.assertFalse(run_python_code(code)["success"])
            ask.assert_not_called()

    def test_bounded_combined_output_and_exit_status(self):
        with patch("config.ALLOW_CODE_EXECUTION", True), patch(
            "core.action_policy.ActionApprovalManager.request", return_value=True
        ):
            result = run_python_code("import sys\nprint('a' * 40000)\nprint('b' * 40000, file=sys.stderr)")
            self.assertEqual(result["status"], "output_limit")
            self.assertNotIn("output", result)
            result = run_python_code("print('हैलो')\nraise SystemExit(3)")
            self.assertFalse(result["success"])
            self.assertEqual(result["output"], "हैलो")

    def test_deadline_and_stop_terminate_interpreter(self):
        import subprocess
        stop = threading.Event()
        launch = subprocess.Popen

        def start_then_stop(*args, **kwargs):
            child = launch(*args, **kwargs)
            stop.set()
            return child

        with patch("config.ALLOW_CODE_EXECUTION", True), patch(
            "core.action_policy.ActionApprovalManager.request", return_value=True
        ):
            with patch("executor.python_runner._TIMEOUT", 0.1):
                self.assertEqual(run_python_code("import time\ntime.sleep(5)")["status"], "timeout")
            with command_scope(stop), patch("subprocess.Popen", side_effect=start_then_stop):
                self.assertEqual(run_python_code("import time\ntime.sleep(5)")["status"], "cancelled")

    def test_oversized_code_refused(self):
        with patch("config.ALLOW_CODE_EXECUTION", True):
            result = run_python_code("x" * 20001)
        self.assertFalse(result["success"])


if __name__ == "__main__":
    unittest.main()
