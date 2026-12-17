"""Only local mocks for SMTP, browser, and contact fixtures."""
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from core.action_policy import get_action_approvals
from core.action_registry import execute_action
from core.app import JarvisApp
from core.command_control import command_scope
from core.command_router import route_command
from core.context_state import ContextState
from skills import communication_skill as skill
from utils.events import EventBus


class MessageConsentTests(unittest.TestCase):
    body = "Dear Pat,  Please review Jarvis\nand then open Notepad."
    request = "Please email to Pat+Work@example.org saying " + body

    def setUp(self):
        self.enterContext(patch.multiple(skill.config, EMAIL_USER="me@example.org", EMAIL_PASS="test-secret",
                                         SMTP_SERVER="smtp.example.org", SMTP_PORT=587))
        self.smtp = self.enterContext(patch.object(skill.smtplib, "SMTP"))
        self.server = self.smtp.return_value.__enter__.return_value
        self.server.send_message.return_value = {}
        self.browser = self.enterContext(patch.object(skill.webbrowser, "open", return_value=True))

    def test_no_implicit_send_or_draft_via_direct_or_plugin_call(self):
        for request in (self.request, "whatsapp to +12025550101 saying Hi"):
            for result in (skill.execute(request), execute_action("skill:communication", request, {"approved": True})):
                self.assertEqual(result["status"], "approval_required")
        self.smtp.assert_not_called()
        self.browser.assert_not_called()

    def test_message_body_is_data_and_preview_matches_smtp(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context, app._interactions, app._events = ContextState(), Mock(), EventBus()
        answers = []
        app._events.subscribe("command_result", answers.append)
        with (
            patch("core.app.save_interaction") as save, patch("core.app.learn_from_interaction") as learn,
            patch.object(app, "_run_automation_flow") as planner,
            patch.object(get_action_approvals(), "request", return_value=True) as ask,
        ):
            app._process_command_threaded({"text": self.request})
        self.assertEqual(answers[-1]["status"], "smtp_accepted")
        ask.assert_called_once()
        preview = ask.call_args.args[1]
        detail = json.loads(preview.details)
        self.assertEqual(detail["Recipient"], "Pat+Work@example.org")
        self.assertEqual(detail["Message"], self.body)
        self.assertNotIn("test-secret", str(preview))
        self.server.send_message.assert_called_once()
        call = self.server.send_message.call_args
        self.assertEqual(call.kwargs["to_addrs"], [detail["Recipient"]])
        self.assertEqual(call.args[0].get_content().rstrip("\n"), self.body)
        self.assertNotIn("Dear Pat", str(app._interactions.mock_calls) + str(answers))
        save.assert_not_called()
        learn.assert_not_called()
        planner.assert_not_called()

    def test_mixed_command_does_not_reinterpret_message(self):
        steps = route_command("open calculator and then " + self.request)
        self.assertEqual([s["action"] for s in steps], ["open_app", "skill:communication"])
        self.assertEqual(steps[-1]["target"], self.request)

    def test_stop_during_login_prevents_smtp_send(self):
        stop = Event()
        self.server.login.side_effect = lambda *_: stop.set()
        with command_scope(stop), patch.object(get_action_approvals(), "request", return_value=True):
            result = skill.execute(self.request)
        self.assertEqual(result["status"], "cancelled")
        self.server.send_message.assert_not_called()

    def test_draft_binds_resolved_number_and_preserves_body(self):
        with patch.object(skill, "_resolve_contact", return_value="+12025550101") as resolve, patch.object(
            get_action_approvals(), "request", return_value=True
        ) as ask:
            result = execute_action("skill:communication", "message Pat saying A/B & C")
        resolve.assert_called_once_with("Pat")
        self.assertEqual(result["status"], "awaiting_manual_send")
        self.assertIn("+12025550101", ask.call_args.args[1].summary)
        self.browser.assert_called_once_with("https://wa.me/12025550101?text=A%2FB%20%26%20C")

    def test_ambiguous_contact_does_not_pick_first_record(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(skill, "_ROOT", Path(folder)):
            for path, value in (("data/contacts.json", "+12025550101"), ("memory/contacts_cache.json", "+12025550102")):
                entry = Path(folder) / path
                entry.parent.mkdir()
                entry.write_text(json.dumps({"Pat": value}), encoding="utf-8")
            result = skill.execute("message Pat saying Hello")
        self.assertEqual(result["status"], "recipient_unresolved")
        self.browser.assert_not_called()
