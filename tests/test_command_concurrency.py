"""Only one command may mutate assistant state at a time."""
import threading
import unittest
from unittest.mock import Mock, patch

from automation.plan import AutomationPlan, AutomationStep
from core.context_state import ContextState
from core.command_control import CommandGate, command_scope, command_cancelled

from core.app import JarvisApp
from utils.events import EventBus


class CommandGateTests(unittest.TestCase):
    def test_shutdown_waits_for_cleanup_but_has_a_time_limit(self):
        gate = CommandGate()
        token = gate.begin()
        release = threading.Event()
        done = threading.Event()

        def persist():
            token.wait(2)
            release.wait(2)
            gate.finish(token)
            done.set()

        self.assertTrue(gate.start_worker(token, threading.Thread(target=persist)))
        gate.close()
        self.assertTrue(token.is_set())
        self.assertFalse(gate.wait_for_worker(0))
        release.set()
        self.assertTrue(gate.wait_for_worker(2))
        self.assertTrue(done.is_set())
        self.assertIsNone(gate.begin())

    def test_close_between_begin_and_start_prevents_late_dispatch(self):
        gate = CommandGate()
        token = gate.begin()
        gate.close()
        worker = Mock()
        self.assertFalse(gate.start_worker(token, worker))
        worker.start.assert_not_called()
        self.assertTrue(gate.wait_for_worker(0))

    def test_second_task_is_rejected_without_running(self):
        app = JarvisApp.__new__(JarvisApp)
        app._events = EventBus()
        app._command_gate = CommandGate()
        app._context = ContextState()
        app._events.subscribe("interrupt_autonomy", app._interrupt_active_command)
        results = []
        app._events.subscribe("command_result", results.append)

        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        def process(_payload):
            started.set()
            release.wait(3)
            finished.set()

        with patch.object(app, "_process_command_threaded", side_effect=process) as executor:
            app._handle_command({"text": "open notepad"})
            self.assertTrue(started.wait(2))
            app._handle_command({"text": "open chrome"})
            self.assertTrue(results)
            self.assertEqual(results[-1]["status"], "busy")
            release.set()
            self.assertTrue(finished.wait(2))
            executor.assert_called_once()

    def test_stop_while_planning_prevents_late_dispatch(self):
        app = JarvisApp.__new__(JarvisApp)
        app._events = EventBus()
        app._command_gate = CommandGate()
        app._context = ContextState()
        app._events.subscribe("interrupt_autonomy", app._interrupt_active_command)
        app._interactions = Mock()
        entered = threading.Event()
        resume = threading.Event()
        finished = threading.Event()
        results = []
        app._events.subscribe("command_result", results.append)

        def plan(*_args):
            entered.set()
            if not resume.wait(3):
                raise RuntimeError("test did not resume planner")
            return AutomationPlan("launch", [AutomationStep("open_app", app="notepad")])

        with (
            patch("core.app.build_automation_plan", side_effect=plan),
            patch("automation.executor._execute_step", return_value={"success": True}) as dispatch,
            patch("core.app.save_interaction"),
            patch("core.app.learn_from_interaction", side_effect=lambda *_: finished.set()),
        ):
            app._handle_command({"text": "open notepad"})
            try:
                self.assertTrue(entered.wait(2))
                app._handle_command({"text": "stop"})
            finally:
                resume.set()
            self.assertTrue(finished.wait(3))
            dispatch.assert_not_called()
            self.assertEqual([r["status"] for r in results], ["interrupt_requested", "cancelled"])

    def test_completed_step_is_retained_and_next_command_can_run(self):
        from automation.executor import execute_automation_plan
        gate = CommandGate()
        token = gate.begin()
        plan = AutomationPlan("two actions", [AutomationStep("open_app", app="paint"),
                                             AutomationStep("open_app", app="notepad")])
        def run_first(*_args):
            gate.interrupt()
            return {"success": True, "message": "First handler finished."}

        with command_scope(token), patch("automation.executor._execute_step", side_effect=run_first) as run:
            result = execute_automation_plan(plan)
        self.assertEqual(run.call_count, 1)
        self.assertEqual((result["status"], result["reported_successes"], result["attempted_steps"]),
                         ("cancelled", 1, 1))
        self.assertEqual(len(result["steps"]), 1)
        gate.finish(token)
        next_token = gate.begin()
        with command_scope(next_token):
            self.assertFalse(command_cancelled())
        gate.finish(next_token)

    def test_routed_sequence_preserves_first_outcome(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context = ContextState()
        app._db = Mock()
        app._events = EventBus()
        token = threading.Event()
        def finish_first(*_args, **_kwargs):
            token.set()
            return {"success": True, "message": "First action completed."}
        with (
            command_scope(token), patch("core.app.execute_action", side_effect=finish_first) as run,
            patch("core.app.session.record"),
        ):
            result, _ = app._execute_multi_step(
                [{"action": "open_app", "target": "paint"}, {"action": "open_app", "target": "notepad"}],
                "open paint and then open notepad", {"source": "text"},
            )
        self.assertEqual(run.call_count, 1)
        self.assertEqual((result["status"], result["reported_successes"]), ("cancelled", 1))

    def test_fallback_discards_plan_returned_after_stop(self):
        app = JarvisApp.__new__(JarvisApp)
        token = threading.Event()
        def late_plan(*_args, **_kwargs):
            token.set()
            return {"steps": [{"action": "open_app", "target": "paint"}]}
        with (
            command_scope(token), patch("core.app.get_recent_history", return_value=[]),
            patch("core.app.get_relevant_context", return_value=[]),
            patch("core.app.interpret_command", side_effect=late_plan),
            patch.object(app, "_execute_step") as run,
        ):
            result, steps = app._handle_unknown("fixture", {})
        self.assertEqual((result["status"], steps), ("cancelled", []))
        run.assert_not_called()

    def test_shutdown_refuses_new_work_after_current_worker_exits(self):
        gate = CommandGate()
        active = gate.begin()
        gate.close()
        self.assertTrue(active.is_set())
        gate.finish(active)
        self.assertIsNone(gate.begin())

    def test_agent_rechecks_stop_after_provider_returns(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context = ContextState()
        app._events = EventBus()
        app._interactions = Mock()
        token = threading.Event()
        def late_plan(*_args, **_kwargs):
            token.set()
            return [{"tool": "open_app", "input": "paint"}], "Ready."
        with (
            command_scope(token),
            patch("core.app.plan_steps", side_effect=late_plan),
            patch("brain.vision_provider.get_visual_context", return_value=""),
            patch.object(app, "_execute_tool_step") as run,
        ):
            result, steps = app._run_agent_loop("open something")
        self.assertEqual((result["status"], steps), ("cancelled", []))
        run.assert_not_called()

    def test_interrupt_bypasses_busy_gate(self):
        app = JarvisApp.__new__(JarvisApp)
        app._events = EventBus()
        app._command_gate = CommandGate()
        app._context = ContextState()
        app._events.subscribe("interrupt_autonomy", app._interrupt_active_command)
        active = app._command_gate.begin()
        self.assertIsNotNone(active)
        events = []
        app._events.subscribe("command_result", events.append)
        app._context.ask_for_target("close", "voice")
        with patch("core.action_policy.get_action_approvals") as get:
            app._handle_command({"text": "stop"})
        self.assertEqual(events[-1]["status"], "interrupt_requested")
        get.return_value.cancel_all.assert_called_once()
        self.assertTrue(active.is_set())
        with command_scope(active):
            app._context.ask_for_target("open", "voice")
        self.assertIsNone(app._context.voice_question_number())
        app._command_gate.finish(active)


if __name__ == "__main__":
    unittest.main()
