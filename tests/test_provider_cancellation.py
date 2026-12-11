"""Keep transport lifetime independent from foreground dispatch and state changes."""
import threading
import unittest
from queue import Queue
from unittest.mock import Mock, patch

from brain.ai_engine import query_ai
from core.app import JarvisApp
from core.command_control import CommandGate, ProviderStopped, call_provider, command_scope
from core.context_state import ContextState
from utils.events import EventBus


class ProviderCancellationTests(unittest.TestCase):
    def test_stop_releases_command_and_followup_while_provider_is_still_waiting(self):
        provider = Mock(spec=["query", "name"])
        started, resume = threading.Event(), threading.Event()
        provider_done = threading.Event()

        def blocked(*_):
            started.set()
            try:
                resume.wait(5)
                return '{"steps":[{"action":"open_app","app":"paint"}]}'
            finally:
                provider_done.set()

        provider.query.side_effect = blocked
        app = JarvisApp.__new__(JarvisApp)
        app._events = EventBus()
        app._context = ContextState()
        app._interactions = Mock()
        app._command_gate = CommandGate()
        app._events.subscribe("interrupt_autonomy", app._interrupt_active_command)
        finished, results = Queue(), []
        app._events.subscribe("command_result", results.append)
        finish = app._command_gate.finish

        def signal_finish(token):
            finish(token)
            finished.put(True)

        with (
            patch("brain.providers.registry.get_providers", return_value=[provider]),
            patch("automation.executor._execute_step") as dispatch,
            patch("core.app.save_interaction") as save,
            patch("core.app.learn_from_interaction"),
            patch.object(app._command_gate, "finish", side_effect=signal_finish),
        ):
            try:
                app._handle_command({"text": "arrange the workspace"})
                self.assertTrue(started.wait(2))
                app._handle_command({"text": "stop"})
                self.assertTrue(finished.get(timeout=2))
                app._handle_command({"text": "open that one"})
                self.assertTrue(finished.get(timeout=2))
                self.assertFalse(provider_done.is_set())
            finally:
                resume.set()
            self.assertTrue(provider_done.wait(2))
            dispatch.assert_not_called()
            self.assertCountEqual([r["status"] for r in results], [
                "interrupt_requested", "cancelled", "clarification_required",
            ])
            self.assertEqual(save.call_count, 2)

    def test_saturated_capacity_is_interruptible_and_recovers(self):
        # Hold both transports past cancellation, then cancel a third caller
        # while it is waiting for capacity. It must never start its request.
        arrived, finished = Queue(), Queue()
        release = threading.Event()
        workers = []
        tokens = [threading.Event() for _ in range(3)]

        def request(i):
            arrived.put(i)
            release.wait(6)

        def foreground(i):
            try:
                with command_scope(tokens[i]):
                    call_provider(request, i)
            except ProviderStopped:
                finished.put(i)

        try:
            for i in range(3):
                worker = threading.Thread(target=foreground, args=(i,))
                workers.append(worker)
                worker.start()
                if i < 2:
                    self.assertEqual(arrived.get(timeout=2), i)
                tokens[i].set()
                self.assertEqual(finished.get(timeout=2), i)
            self.assertTrue(arrived.empty())
        finally:
            release.set()
            for worker in workers:
                worker.join(2)
        with command_scope(threading.Event()):
            self.assertEqual(call_provider(str.upper, "ready"), "READY")
        self.assertTrue(arrived.empty())

    def test_stopped_chat_never_retries_another_provider_or_returns_late_text(self):
        token = threading.Event()
        first, fallback = Mock(), Mock()

        def fail_after_stop(*_):
            token.set()
            raise OSError("connection closed")

        first.query.side_effect = fail_after_stop
        with command_scope(token), patch("brain.providers.registry.get_providers", return_value=[first, fallback]):
            result = JarvisApp._answer_conversation("Explain the schedule")
        self.assertEqual(result["status"], "cancelled")
        fallback.query.assert_not_called()

    def test_service_failure_still_falls_back_normally(self):
        first, fallback = Mock(), Mock()
        first.query.side_effect = TimeoutError("transport timed out")
        fallback.query.return_value = "fixture answer"
        with command_scope(threading.Event()), patch("brain.providers.registry.get_providers", return_value=[first, fallback]):
            self.assertEqual(query_ai("fixture"), "fixture answer")
        fallback.query.assert_called_once()
