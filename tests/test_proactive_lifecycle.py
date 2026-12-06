"""A stopped observation cannot publish a delayed suggestion or command."""
from threading import Event
import unittest
from unittest.mock import Mock, patch

from brain import proactive_engine as module
from utils.events import EventBus


class ProactiveLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()
        self.engine = module.ProactiveEngine(self.bus)
        self.enterContext(patch.object(module, "_STARTUP_DELAY", 0))
        self.stats = self.enterContext(patch.object(module, "get_system_stats", return_value={
            "cpu_percent": 90, "memory_percent": 50,
        }))
        self.enterContext(patch.object(module, "get_visual_context", return_value=""))
        self.commands = []
        self.notices = []
        self.notified = Event()
        self.dispatched = Event()
        def on_command(record):
            self.commands.append(record)
            self.dispatched.set()

        def on_notice(record):
            self.notices.append(record)
            self.notified.set()

        self.bus.subscribe("command_received", on_command)
        self.bus.subscribe("proactive_notification", on_notice)
        self.addCleanup(self.stop_and_join)

    def stop_and_join(self):
        worker = self.engine._thread
        self.engine.stop()
        if worker is not None:
            worker.join(2)
            self.assertFalse(worker.is_alive())

    def test_stop_wakes_the_startup_delay(self):
        with patch.object(module, "_STARTUP_DELAY", 60), patch.object(module, "query_ai") as provider:
            self.engine.start()
            self.stop_and_join()
        provider.assert_not_called()
        self.assertFalse(self.bus._handlers.get("interrupt_autonomy"))

    def test_no_commands_or_notifications_after_stop_returns(self):
        started, resume = Event(), Event()
        def delayed(*_, **kwargs):
            started.set()
            resume.wait(5)
            return "AUTONOMOUS_ACTION: stale"

        with patch.object(module, "query_ai", delayed), patch.object(module.config, "ENABLE_AUTONOMY", True):
            self.engine.start()
            worker = self.engine._thread
            try:
                self.assertTrue(started.wait(2))
                self.engine.stop()
            finally:
                resume.set()
                worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.commands, [])
        self.assertEqual(self.notices, [])

    def test_restart_reuses_worker_and_only_dispatches_current_proposal(self):
        started, resume = Event(), Event()
        def delayed(*_, **kwargs):
            if not started.is_set():
                started.set()
                resume.wait(5)
                return "AUTONOMOUS_ACTION: stale"
            return "AUTONOMOUS_ACTION: fresh"

        with patch.object(module, "query_ai", delayed), patch.object(module.config, "ENABLE_AUTONOMY", True):
            self.engine.start()
            worker = self.engine._thread
            try:
                self.assertTrue(started.wait(2))
                self.engine.stop()
                self.engine.start()
                self.assertIs(self.engine._thread, worker)
            finally:
                resume.set()
            self.assertTrue(self.dispatched.wait(2))
        self.assertEqual(self.commands, [{"text": "fresh", "source": "autonomous"}])
        self.assertEqual(self.notices, [{"message": "Suggested action: fresh"}])

    def test_proactive_only_configuration_displays_the_proposal(self):
        with patch.object(module, "query_ai", return_value="AUTONOMOUS_ACTION: sample"), patch.object(
            module.config, "ENABLE_AUTONOMY", False
        ):
            self.engine.start()
            self.assertTrue(self.notified.wait(2))
            self.stop_and_join()
        self.assertEqual(self.commands, [])
        self.assertEqual(self.notices, [{"message": "Suggested action: sample"}])

    def test_stop_from_notification_prevents_following_command(self):
        self.bus.subscribe("proactive_notification", lambda _: self.bus.emit("interrupt_autonomy", {"source": "ui"}))
        with patch.object(module, "query_ai", return_value="AUTONOMOUS_ACTION: sample"), patch.object(
            module.config, "ENABLE_AUTONOMY", True
        ):
            self.engine.start()
            self.assertTrue(self.notified.wait(2))
            self.stop_and_join()
        self.assertEqual(self.commands, [])


class AppProactiveOwnershipTests(unittest.TestCase):
    def test_shutdown_only_stops_an_engine_owned_by_this_app(self):
        from core.app import JarvisApp
        app = Mock()
        app._proactive = None
        app._listener_thread = None
        with (
            patch("core.app.ProactiveEngine") as create,
            patch("skills.reminder.cancel_all_reminders", return_value=0),
            patch("core.action_policy.get_action_approvals"),
            self.assertNoLogs("core.app", level="ERROR"),
        ):
            JarvisApp._shutdown(app)
            create.assert_not_called()
            JarvisApp._start_proactive_loop(app)
            create.assert_called_once_with(app._events, context_state=app._context)
            JarvisApp._shutdown(app)
        create.return_value.stop.assert_called_once()
