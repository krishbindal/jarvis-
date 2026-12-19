"""Scheduler must never record a command-queued event as task completion."""
import unittest
from unittest.mock import MagicMock, patch

from brain.autonomy_engine import AutonomyEngine
from core.context_state import ContextState
from utils.events import EventBus


def scheduled_task(command="find my documents", recurring=0):
    return {
        "id": 3, "label": "Scheduled", "command": command,
        "recur_seconds": recurring, "auto_execute": True,
    }


class AutonomyOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()
        self.context = ContextState()
        self.engine = AutonomyEngine(self.bus, self.context)
        self.foreground = self.enterContext(patch("brain.autonomy_engine.get_active_process_name", return_value="Unknown"))

    def test_non_open_command_is_only_dispatched_not_completed(self):
        observed = []
        self.bus.subscribe("command_received", observed.append)
        with (
            patch("brain.autonomy_engine.due_tasks", return_value=[scheduled_task()]),
            patch("brain.autonomy_engine.mark_task_run") as mark,
        ):
            self.engine._check_schedules()
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0]["source"], "autonomy")
        mark.assert_called_once_with(3, status="dispatched_unverified")

    def test_recurring_dispatched_command_preserves_recurrence_not_success(self):
        with (
            patch("brain.autonomy_engine.due_tasks", return_value=[scheduled_task(recurring=60)]),
            patch("brain.autonomy_engine.mark_task_run") as mark,
        ):
            self.engine._check_schedules()
        mark.assert_called_once_with(3, status="recurring")

    def test_missing_success_field_does_not_count_as_success(self):
        with (
            patch("brain.autonomy_engine.execute_action",
                  side_effect=[{"status": "success"}, {"success": False, "status": "unverified"}]) as execute,
            patch.object(self.context, "update_after_action") as context,
        ):
            outcome = self.engine._execute_safe_command("open notepad")
        self.assertIs(outcome, False)
        execute.assert_called_once_with("open_app", "notepad")
        context.assert_not_called()

    def test_rejection_and_failure_never_trigger_another_handler(self):
        for status in ("approval_required", "cancelled", "target_changed", "error", "timeout"):
            with self.subTest(status=status), patch("brain.autonomy_engine.execute_action",
                    return_value={"status": status, "success": False}) as run:
                self.assertFalse(self.engine._execute_safe_command("open notepad"))
                run.assert_called_once_with("open_app", "notepad")

    def test_old_context_and_launch_receipts_cannot_prove_foreground(self):
        self.context.update_after_action("open_app", "notepad", {}, {"success": True})
        for status in ("success", "submitted", "app_launch_requested"):
            with (self.subTest(status=status),
                  patch("brain.autonomy_engine.due_tasks", return_value=[scheduled_task("open notepad")]),
                  patch("brain.autonomy_engine.mark_task_run") as mark,
                  patch("brain.autonomy_engine.execute_action", return_value={"success": True, "status": status}) as run):
                self.engine._check_schedules()
                run.assert_called_once()
                mark.assert_called_once_with(3, status="dispatched_unverified")

    def test_auto_task_defers_while_manual_command_is_active(self):
        self.context.set_task(True)
        with (patch("brain.autonomy_engine.due_tasks", return_value=[scheduled_task("open notepad")]),
              patch("brain.autonomy_engine.mark_task_run") as mark,
              patch("brain.autonomy_engine.execute_action") as run):
            self.engine._check_schedules()
            mark.assert_not_called()
            run.assert_not_called()

    def test_verified_open_result_can_complete_task(self):
        self.foreground.side_effect = ["other.exe", "Notepad.exe"]
        with (
            patch("brain.autonomy_engine.due_tasks", return_value=[scheduled_task(command="open notepad")]),
            patch("brain.autonomy_engine.mark_task_run") as mark,
            patch("brain.autonomy_engine.execute_action",
                  return_value={"success": True, "status": "success"}) as execute,
        ):
            self.engine._check_schedules()
        execute.assert_called_once_with("open_app", "notepad")
        mark.assert_called_once_with(3, status="completed")

    def test_already_active_nonrecurring_task_is_skipped_not_completed(self):
        self.foreground.return_value = "notepad.exe"
        with (
            patch("brain.autonomy_engine.due_tasks", return_value=[scheduled_task(command="open notepad")]),
            patch("brain.autonomy_engine.mark_task_run") as mark,
        ):
            self.engine._check_schedules()
        mark.assert_called_once_with(3, status="skipped_active")

    def test_compound_open_command_is_queued_not_passed_as_app_name(self):
        events = []
        self.bus.subscribe("command_received", events.append)
        with patch("brain.autonomy_engine.execute_action") as executor:
            result = self.engine._execute_safe_command("open chrome and search for laptops")
        self.assertIsNone(result)
        self.assertEqual(len(events), 1)
        executor.assert_not_called()

    def test_scheduled_browser_and_folder_requests_use_normal_routing(self):
        events = []
        self.bus.subscribe("command_received", events.append)
        commands = ["open GitHub in Chrome", "open Downloads", "open https://example.org/Doc in Firefox"]
        with patch("brain.autonomy_engine.execute_action") as executor:
            for command in commands:
                self.assertIsNone(self.engine._execute_safe_command(command))
            executor.assert_not_called()
        self.assertEqual([event["text"] for event in events], commands)

    def test_unavailable_executor_dispatches_but_never_confirms(self):
        events = []
        self.bus.subscribe("command_received", events.append)
        with patch("brain.autonomy_engine.execute_action", None):
            outcome = self.engine._execute_safe_command("open firefox")
        self.assertIsNone(outcome)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["source"], "autonomy")


if __name__ == "__main__":
    unittest.main()
